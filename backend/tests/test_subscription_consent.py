"""B-D7：订阅模型复用（OAuth / CLI 登录态）的合规确认与凭据边界。

覆盖卡片验收：

1. 未确认 ``risk_note`` 的订阅启用请求被后端直接拒绝（默认关闭）；
2. 显式 ``accept_risk=true`` 后才真正发起登录，且响应带 risk_note；
3. 目录接口提前给出 risk_note，供界面在启用前展示；
4. 诊断包导出不含订阅 token（日志脱敏断言，见 ``test_diagnostics.py``）。

全部使用 ``oauth_support`` 的脚本化 Portal，不真打网络。
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from koven.providers.vault import MemoryVault
from koven.secrets import cli_import
from oauth_support import OAuthEnv, api_client, oauth_env  # noqa: F401

DEVICE_PATH = "/oauth2/device/code"
DEVICE_CODE = "b-d7-device-code-never-leaks"
NOUS_DEVICE_PATH = "/api/oauth/device/code"


def _device_payload() -> dict[str, object]:
    return {
        "device_code": DEVICE_CODE,
        "user_code": "RISK-0001",
        "verification_uri": "https://auth.x.ai/device",
        "verification_uri_complete": "https://auth.x.ai/device?code=RISK-0001",
        "expires_in": 600,
        "interval": 5,
    }


def _nous_device_payload() -> dict[str, object]:
    return {
        "device_code": DEVICE_CODE,
        "user_code": "NOUS-0001",
        "verification_uri": "https://portal.nousresearch.com/device",
        "verification_uri_complete": "https://portal.nousresearch.com/device?code=NOUS-0001",
        "expires_in": 600,
        "interval": 5,
    }


def _discovery_payload() -> dict[str, object]:
    """xAI 走 OIDC discovery（device_code 流），先要拿到 device/token 端点。"""

    return {
        "issuer": "https://auth.x.ai",
        "device_authorization_endpoint": "https://auth.x.ai/oauth2/device/code",
        "token_endpoint": "https://auth.x.ai/oauth2/token",
    }


async def test_oauth_start_without_risk_consent_is_rejected(
    oauth_env: OAuthEnv, api_client: httpx.AsyncClient
) -> None:
    """默认关闭：不带 accept_risk 的 start 直接 400，且不访问厂商端点。"""

    oauth_env.portal.add_json("POST", DEVICE_PATH, _device_payload())

    response = await api_client.post("/api/v1/oauth/xai/start")

    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "OAUTH_RISK_UNCONFIRMED"
    assert "风险" in detail["message"]
    # 没有发起任何登录请求，也没有写 vault。
    assert oauth_env.portal.count("POST", DEVICE_PATH) == 0
    assert oauth_env.vault.list_refs() == []
    assert DEVICE_CODE not in response.text


async def test_oauth_start_with_risk_consent_starts_login(
    oauth_env: OAuthEnv, api_client: httpx.AsyncClient
) -> None:
    """显式勾选后可用：返回 user_code + risk_note，且不下发 device_code。"""

    oauth_env.portal.add_json("POST", DEVICE_PATH, _device_payload())
    oauth_env.portal.add_json("GET", "/.well-known/openid-configuration", _discovery_payload())

    response = await api_client.post(
        "/api/v1/oauth/xai/start", json={"accept_risk": True}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "pending"
    assert body["user_code"] == "RISK-0001"
    assert body["risk_note"]
    assert "服务条款" in body["risk_note"]
    assert DEVICE_CODE not in response.text
    assert oauth_env.portal.count("POST", DEVICE_PATH) == 1


async def test_legacy_nous_route_requires_risk_consent(
    oauth_env: OAuthEnv, api_client: httpx.AsyncClient
) -> None:
    """兼容路由 ``/nous/login/start`` 现在是真实设备码：未勾选风险确认直接 400。"""

    oauth_env.portal.add_json("POST", NOUS_DEVICE_PATH, _nous_device_payload())

    response = await api_client.post("/api/v1/nous/login/start")
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "OAUTH_RISK_UNCONFIRMED"
    assert oauth_env.portal.count("POST", NOUS_DEVICE_PATH) == 0


async def test_unsupported_provider_still_reports_reason_without_consent(
    api_client: httpx.AsyncClient,
) -> None:
    """unsupported 不发起网络请求，因此不需要风险确认，但仍返回原因与 risk_note。"""

    response = await api_client.post("/api/v1/oauth/codex/start")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "unsupported"
    assert body["reason"]
    assert body["risk_note"]


async def test_catalog_exposes_risk_note_before_enabling(
    api_client: httpx.AsyncClient,
) -> None:
    """``/oauth/providers`` 提前给出 risk_note；界面无需先发起登录即可展示。"""

    response = await api_client.get("/api/v1/oauth/providers")

    assert response.status_code == 200
    rows = {row["provider"]: row for row in response.json()}
    for name in ("xai", "minimax", "openrouter", "nous"):
        assert rows[name]["supported"] is True
        assert rows[name]["risk_note"], f"{name} 缺少 risk_note"
        assert "条款" in rows[name]["risk_note"]
    # Nous 走真实设备码（复用 Hermes 公开 client），界面仍必须先拿到 risk_note。
    assert "hermes-cli" in rows["nous"]["risk_note"]


def test_cli_import_requires_confirm_and_returns_risk_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """官方 CLI 登录同样默认关闭：confirm=false 拒绝，confirm=true 才写入。"""

    monkeypatch.delenv("CODEX_HOME", raising=False)
    token = "sk-bd7-cli-token-1234567890"
    auth_path = tmp_path / "home" / ".codex" / "auth.json"
    auth_path.parent.mkdir(parents=True)
    auth_path.write_text(json.dumps({"OPENAI_API_KEY": token}), encoding="utf-8")
    vault = MemoryVault()

    with pytest.raises(cli_import.CliImportError) as excinfo:
        cli_import.import_source("codex", confirm=False, vault=vault, home=tmp_path / "home")
    assert excinfo.value.code == "CONFIRM_REQUIRED"
    assert vault.list_refs() == []

    result = cli_import.import_source(
        "codex", confirm=True, vault=vault, home=tmp_path / "home"
    )
    assert result["risk_note"]
    assert token not in json.dumps(result)
    assert vault.get("cred:provider:openai") == token

