"""Nous Portal 设备码登录（client_id=hermes-cli）验收。

口径（端点/scope 均来自本机 Hermes 源码，不联网）：

- 设备码：``POST {portal}/api/oauth/device/code``，form ``client_id`` + ``scope``；
- 换 token：``POST {portal}/api/oauth/token``，form
  ``grant_type=urn:ietf:params:oauth:grant-type:device_code`` + ``client_id`` +
  ``device_code``；
- 推理：``https://inference-api.nousresearch.com/v1``。

覆盖：请求体字段、pending→authorized、token 落库 + provider 可用、风险确认、portal
环境变量覆盖、不再存在 unsupported 分支。全部走 ``httpx.MockTransport``。
"""

from __future__ import annotations

import json

import httpx
import pytest

from koven.providers.oauth import PROVIDER_SPECS, SUPPORTED_PROVIDERS, flows, registry, service
from koven.providers.store import PROVIDER_TYPES
# 把 fixture 直接导入本模块命名空间，pytest 才会发现（oauth_support 不是插件）。
from oauth_support import OAuthEnv, api_client, form_of, oauth_env  # noqa: F401

NOUS_PORTAL = "https://portal.nousresearch.com"
NOUS_DEVICE = "/api/oauth/device/code"
NOUS_TOKEN = "/api/oauth/token"
NOUS_INFERENCE = "https://inference-api.nousresearch.com/v1"

DEVICE_CODE = "nous-device-code-must-never-leak"
ACCESS_TOKEN = "nous-access-token-must-never-leak"
REFRESH_TOKEN = "nous-refresh-token-must-never-leak"


def _device_payload() -> dict[str, object]:
    return {
        "device_code": DEVICE_CODE,
        "user_code": "NOUS-1234",
        "verification_uri": f"{NOUS_PORTAL}/device",
        "verification_uri_complete": f"{NOUS_PORTAL}/device?code=NOUS-1234",
        "expires_in": 900,
        "interval": 5,
    }


def _token_payload() -> dict[str, object]:
    return {
        "access_token": ACCESS_TOKEN,
        "refresh_token": REFRESH_TOKEN,
        "token_type": "Bearer",
        "expires_in": 3600,
        "scope": "inference:invoke",
    }


def _expected_type() -> str:
    return "openai_compatible" if "openai_compatible" in PROVIDER_TYPES else "openai"


# ---------------------------------------------------------------------------
# 注册表：unsupported 分支已不存在
# ---------------------------------------------------------------------------


def test_registry_nous_is_a_real_device_code_provider() -> None:
    spec = PROVIDER_SPECS["nous"]
    assert spec.flow == "device_code"
    assert "nous" in SUPPORTED_PROVIDERS
    assert spec.client_id == "hermes-cli"
    assert spec.scope == "inference:invoke"
    assert spec.device_code_url == f"{NOUS_PORTAL}{NOUS_DEVICE}"
    assert spec.token_url == f"{NOUS_PORTAL}{NOUS_TOKEN}"
    assert spec.inference_base_url == NOUS_INFERENCE
    assert spec.credential_ref == "nous:access_token"
    assert spec.supports_refresh is True
    assert spec.unsupported_reason == ""


def test_risk_note_says_terms_and_user_bears_risk() -> None:
    note = PROVIDER_SPECS["nous"].risk_note
    assert "hermes-cli" in note
    assert "服务条款" in note
    assert "由你自行承担" in note


def test_portal_base_url_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HERMES_PORTAL_BASE_URL", "https://portal.example.test/")
    monkeypatch.delenv("NOUS_PORTAL_BASE_URL", raising=False)
    spec = registry.build_nous_spec()
    assert spec.device_code_url == "https://portal.example.test/api/oauth/device/code"
    assert spec.token_url == "https://portal.example.test/api/oauth/token"

    # HERMES_* 优先于 NOUS_*；没有 HERMES_* 时 NOUS_* 生效。
    monkeypatch.delenv("HERMES_PORTAL_BASE_URL")
    monkeypatch.setenv("NOUS_PORTAL_BASE_URL", "https://nous.example.test")
    spec = registry.build_nous_spec()
    assert spec.token_url == "https://nous.example.test/api/oauth/token"


# ---------------------------------------------------------------------------
# 设备码申请 + 轮询
# ---------------------------------------------------------------------------


async def test_start_sends_client_id_and_scope(oauth_env: OAuthEnv) -> None:
    oauth_env.portal.add_json("POST", NOUS_DEVICE, _device_payload())

    start = await service.login_start("nous", paths=oauth_env.paths, vault=oauth_env.vault)

    assert start["state"] == "pending"
    assert start["flow"] == "device_code"
    assert start["supported"] is True
    assert start["user_code"] == "NOUS-1234"
    assert start["verification_uri"] == f"{NOUS_PORTAL}/device"
    assert start["verification_uri_complete"] == f"{NOUS_PORTAL}/device?code=NOUS-1234"
    assert start["expires_in"] == 900
    assert start["interval"] == 5
    assert start["client_id"] == "hermes-cli"
    assert start["client_id_source"] == "spec"
    assert start["risk_note"] == PROVIDER_SPECS["nous"].risk_note
    assert DEVICE_CODE not in json.dumps(start)
    # 没有走 OIDC discovery：只打设备码端点一次。
    assert len(oauth_env.portal.requests) == 1

    request = oauth_env.portal.hits("POST", NOUS_DEVICE)[0]
    assert request.url.host == "portal.nousresearch.com"
    assert form_of(request) == {"client_id": "hermes-cli", "scope": "inference:invoke"}
    # 尚未登录，vault 里没有任何 nous 凭据。
    assert oauth_env.vault.list_refs() == []


async def test_poll_pending_then_authorized_stores_token_and_provider(
    oauth_env: OAuthEnv,
) -> None:
    oauth_env.portal.add_json("POST", NOUS_DEVICE, _device_payload())
    oauth_env.portal.add_seq(
        "POST",
        NOUS_TOKEN,
        [
            (400, {"error": "authorization_pending"}),
            (200, _token_payload()),
        ],
    )

    await service.login_start("nous", paths=oauth_env.paths, vault=oauth_env.vault)

    oauth_env.clock.advance(5)
    pending = await service.login_status("nous", paths=oauth_env.paths, vault=oauth_env.vault)
    assert pending["state"] == "pending", pending
    assert pending["provider_ready"] is False
    assert oauth_env.vault.list_refs() == []

    first_poll = oauth_env.portal.hits("POST", NOUS_TOKEN)[0]
    assert first_poll.url.host == "portal.nousresearch.com"
    assert form_of(first_poll) == {
        "grant_type": registry.DEVICE_CODE_GRANT_TYPE,
        "client_id": "hermes-cli",
        "device_code": DEVICE_CODE,
    }

    oauth_env.clock.advance(5)
    done = await service.login_status("nous", paths=oauth_env.paths, vault=oauth_env.vault)
    assert done["state"] == "authorized", done
    assert done["provider_ready"] is True
    assert ACCESS_TOKEN not in json.dumps(done)
    assert REFRESH_TOKEN not in json.dumps(done)
    assert DEVICE_CODE not in json.dumps(done)
    assert oauth_env.portal.count("POST", NOUS_DEVICE) == 1
    assert oauth_env.portal.count("POST", NOUS_TOKEN) == 2

    # token 落库（access / refresh / expires），Provider 记录指向 Nous 推理网关。
    assert oauth_env.vault.get("nous:access_token") == ACCESS_TOKEN
    assert oauth_env.vault.get("nous:refresh_token") == REFRESH_TOKEN
    assert oauth_env.vault.has("nous:expires_at")
    record = next(p for p in oauth_env.providers_json["providers"] if p["id"] == "nous")
    assert record["type"] == _expected_type()
    assert record["base_url"] == NOUS_INFERENCE
    assert record["credential_ref"] == "nous:access_token"
    assert service.has_credentials("nous", paths=oauth_env.paths, vault=oauth_env.vault) is True


async def test_poll_access_denied(oauth_env: OAuthEnv) -> None:
    oauth_env.portal.add_json("POST", NOUS_DEVICE, _device_payload())
    oauth_env.portal.add_json("POST", NOUS_TOKEN, {"error": "access_denied"}, 400)

    await service.login_start("nous", paths=oauth_env.paths, vault=oauth_env.vault)
    oauth_env.clock.advance(5)
    denied = await service.login_status("nous", paths=oauth_env.paths, vault=oauth_env.vault)

    assert denied["state"] == "denied"
    assert denied["error_code"] == "OAUTH_ACCESS_DENIED"
    assert oauth_env.vault.list_refs() == []


async def test_device_poll_timeout_is_bounded(oauth_env: OAuthEnv) -> None:
    """总超时 12s / interval 5s：只允许 2 次 token 请求，第三次前必须失败。"""
    oauth_env.portal.add_json("POST", NOUS_DEVICE, _device_payload())
    oauth_env.portal.add_json("POST", NOUS_TOKEN, {"error": "authorization_pending"}, 400)
    clock = oauth_env.clock
    client = httpx.AsyncClient(transport=httpx.MockTransport(oauth_env.portal))

    with pytest.raises(flows.OAuthFlowError) as excinfo:
        await flows.device_code_flow(
            PROVIDER_SPECS["nous"],
            device_code=DEVICE_CODE,
            client_id="hermes-cli",
            endpoints={"token_url": f"{NOUS_PORTAL}{NOUS_TOKEN}"},
            timeout=12,
            interval=5,
            http_client=client,
            sleep=clock.sleep,
            clock=clock,
        )
    assert excinfo.value.code == "OAUTH_LOGIN_TIMEOUT"
    assert oauth_env.portal.count("POST", NOUS_TOKEN) == 2
    await client.aclose()


# ---------------------------------------------------------------------------
# HTTP 路由：/api/v1/nous/login/{start,status} + logout
# ---------------------------------------------------------------------------


async def test_legacy_nous_routes_require_risk_consent(
    oauth_env: OAuthEnv, api_client: httpx.AsyncClient
) -> None:
    oauth_env.portal.add_json("POST", NOUS_DEVICE, _device_payload())

    response = await api_client.post("/api/v1/nous/login/start")

    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "OAUTH_RISK_UNCONFIRMED"
    assert oauth_env.portal.count("POST", NOUS_DEVICE) == 0
    assert oauth_env.vault.list_refs() == []


async def test_legacy_nous_routes_start_poll_and_logout(
    oauth_env: OAuthEnv, api_client: httpx.AsyncClient
) -> None:
    oauth_env.portal.add_json("POST", NOUS_DEVICE, _device_payload())
    oauth_env.portal.add_seq(
        "POST",
        NOUS_TOKEN,
        [
            (400, {"error": "authorization_pending"}),
            (200, _token_payload()),
        ],
    )

    start = await api_client.post("/api/v1/nous/login/start", json={"accept_risk": True})
    assert start.status_code == 200, start.text
    body = start.json()
    assert body["state"] == "pending"
    assert body["user_code"] == "NOUS-1234"
    assert body["flow"] == "device_code"
    assert body["supported"] is True
    assert body["risk_note"]
    assert DEVICE_CODE not in start.text

    pending = await api_client.get("/api/v1/nous/login/status")
    assert pending.status_code == 200, pending.text
    assert pending.json()["state"] in ("pending", "authorized")
    oauth_env.clock.advance(5)
    pending = await api_client.get("/api/v1/nous/login/status")
    assert pending.json()["state"] == "pending", pending.text

    oauth_env.clock.advance(5)
    done = await api_client.get("/api/v1/nous/login/status")
    assert done.status_code == 200, done.text
    payload = done.json()
    assert payload["state"] == "authorized", payload
    assert payload["provider_ready"] is True
    assert ACCESS_TOKEN not in done.text
    assert DEVICE_CODE not in done.text

    # 通用目录接口同样把 nous 标成 supported。
    catalog = await api_client.get("/api/v1/oauth/providers")
    rows = {row["provider"]: row for row in catalog.json()}
    assert rows["nous"]["supported"] is True
    assert rows["nous"]["flow"] == "device_code"
    assert "服务条款" in rows["nous"]["risk_note"]

    logout = await api_client.post("/api/v1/nous/logout")
    assert logout.status_code == 200, logout.text
    assert logout.json()["logged_out"] is True
    assert logout.json()["provider_ready"] is False
    assert oauth_env.vault.list_refs() == []
