"""B-D9：Nous Portal 不再做原生 OAuth，也不得冒用 hermes-cli。

历史上 ``nous`` 走设备码并默认 ``hermes-cli``；B-D9 明确这属于冒用他人
client_id，因此注册表改为 ``unsupported``，本文件同时守住两件事：

1. 任何 spec 的 ``client_id`` 都不是 ``hermes-cli``；
2. 设备码引擎的总超时仍然有界（用 xAI spec 验证，与厂商无关）。
"""

from __future__ import annotations

import httpx
import pytest

from dev_swarm.providers.oauth import (
    PROVIDER_SPECS,
    SUPPORTED_PROVIDERS,
    flows,
    service,
)
# 把 fixture 直接导入本模块命名空间，pytest 才会发现（oauth_support 不是插件）。
from oauth_support import OAuthEnv, api_client, oauth_env  # noqa: F401

XAI_TOKEN = "/oauth2/token"
DEVICE_CODE = "xai-device-code-do-not-leak"


async def test_nous_start_reports_unsupported(api_client: httpx.AsyncClient) -> None:
    """旧路径 ``/api/v1/nous/login/start`` 也必须明确返回 unsupported + 原因。"""
    response = await api_client.post(
        "/api/v1/nous/login/start", json={"accept_risk": True}
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["state"] == "unsupported"
    assert payload["supported"] is False
    assert payload["provider_ready"] is False
    assert "B-D9" in payload["reason"]
    assert "hermes-cli" in payload["reason"]


async def test_nous_generic_start_reports_unsupported(api_client: httpx.AsyncClient) -> None:
    response = await api_client.post("/api/v1/oauth/nous/start", json={"accept_risk": True})
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "unsupported"


def test_registry_does_not_borrow_foreign_client_id() -> None:
    """注册表里任何 provider 都不得带 ``hermes-cli``；nous 必须 unsupported。"""
    assert PROVIDER_SPECS["nous"].flow == "unsupported"
    assert "nous" not in SUPPORTED_PROVIDERS
    for spec in PROVIDER_SPECS.values():
        assert spec.client_id != "hermes-cli", spec.name
        assert spec.name not in ("nous",) or spec.flow == "unsupported"


async def test_catalog_marks_nous_unsupported(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/api/v1/oauth/providers")
    assert response.status_code == 200
    rows = {row["provider"]: row for row in response.json()}
    assert rows["nous"]["supported"] is False
    assert rows["nous"]["flow"] == "unsupported"
    assert "B-D9" in rows["nous"]["reason"]


async def test_device_poll_timeout_is_bounded(oauth_env: OAuthEnv) -> None:
    """总超时 12s / interval 5s：只允许 2 次 token 请求，第三次前必须失败。"""
    oauth_env.portal.add_json("POST", XAI_TOKEN, {"error": "authorization_pending"})
    clock = oauth_env.clock
    client = httpx.AsyncClient(transport=httpx.MockTransport(oauth_env.portal))

    with pytest.raises(flows.OAuthFlowError) as excinfo:
        await flows.device_code_flow(
            PROVIDER_SPECS["xai"],
            device_code=DEVICE_CODE,
            client_id="public-client",
            endpoints={"token_url": "https://auth.x.ai/oauth2/token"},
            timeout=12,
            interval=5,
            http_client=client,
            sleep=clock.sleep,
            clock=clock,
        )
    assert excinfo.value.code == "OAUTH_LOGIN_TIMEOUT"
    assert oauth_env.portal.count("POST", XAI_TOKEN) == 2
    assert "已轮询 2 次" in excinfo.value.message
    await client.aclose()


async def test_nous_never_writes_credentials(oauth_env: OAuthEnv) -> None:
    """unsupported 分支不发起网络请求，也不写 vault。"""
    result = await service.login_start("nous", paths=oauth_env.paths, vault=oauth_env.vault)
    assert result["state"] == "unsupported"
    assert oauth_env.portal.requests == []
    assert oauth_env.vault.list_refs() == []
