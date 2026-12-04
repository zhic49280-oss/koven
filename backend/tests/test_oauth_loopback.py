"""回环 PKCE 引擎验收：随机端口监听、state 校验、code 换 token、超时、日志脱敏。

全部走 ``httpx.MockTransport`` 的假 token 端点；回环监听器是真的
``asyncio.start_server``，用真实 HTTP GET 打 ``127.0.0.1:<随机端口>``。
"""

from __future__ import annotations

import json
import logging
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from dev_swarm.providers.oauth import flows, service
from oauth_support import OAuthEnv, api_client, json_of, oauth_env  # noqa: F401

OPENROUTER_KEYS = "/api/v1/auth/keys"


def _query(url: str) -> dict[str, list[str]]:
    return parse_qs(urlparse(url).query)


async def _callback(redirect_uri: str, **params: str) -> httpx.Response:
    """真实打本机回环端口（trust_env=False，避免系统代理劫持）。"""
    async with httpx.AsyncClient(trust_env=False, timeout=5.0) as client:
        return await client.get(redirect_uri, params=params)


async def test_loopback_pkce_roundtrip_mock_token_endpoint(oauth_env: OAuthEnv) -> None:
    """start → 浏览器打开 → 真实 GET 回调 → 轮询完成 → 换回 API Key 落 vault。"""
    oauth_env.portal.add_json("POST", OPENROUTER_KEYS, {"key": "sk-or-v1-roundtrip"})

    start = await service.login_start(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    assert start["state"] == "pending"
    assert start["flow"] == "loopback_pkce"
    assert start["browser_opened"] is True
    assert oauth_env.opened == [start["authorization_url"]]

    redirect = urlparse(start["redirect_uri"])
    assert redirect.hostname == "127.0.0.1"
    assert redirect.port is not None
    assert redirect.port not in (0, 8765)
    assert redirect.path == "/oauth/callback"

    authorize = _query(start["authorization_url"])
    assert authorize["callback_url"] == [start["redirect_uri"]]
    assert authorize["code_challenge_method"] == ["S256"]
    assert "device_code" not in start
    assert "code_verifier" not in start
    assert "callback_state" in start and start["callback_state"]

    # 回调前：status 不推进、不请求 token。
    before = await service.login_status(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    assert before["state"] == "pending"
    assert oauth_env.portal.count("POST", OPENROUTER_KEYS) == 0

    callback = await _callback(
        start["redirect_uri"],
        code="auth-code-secret-1",
        state=start["callback_state"],
    )
    assert callback.status_code == 200
    assert "Authorization complete" in callback.text
    # 回调页面不回显 code / state（防反射）。
    assert "auth-code-secret-1" not in callback.text
    assert start["callback_state"] not in callback.text

    done = await service.login_status(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    assert done["state"] == "authorized", done
    assert done["provider_ready"] is True
    assert "auth-code-secret-1" not in json.dumps(done)
    assert oauth_env.vault.get("openrouter:api_key") == "sk-or-v1-roundtrip"

    body = json_of(oauth_env.portal.hits("POST", OPENROUTER_KEYS)[0])
    assert body["code"] == "auth-code-secret-1"
    assert body["code_verifier"]
    assert body["code_challenge_method"] == "S256"


async def test_loopback_state_mismatch_rejected(oauth_env: OAuthEnv) -> None:
    """state 不匹配：回 400、丢弃 code、状态 OAUTH_STATE_MISMATCH、不换 token。"""
    start = await service.login_start(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    response = await _callback(
        start["redirect_uri"], code="attacker-code", state="wrong-state"
    )
    assert response.status_code == 400
    assert "attacker-code" not in response.text

    status = await service.login_status(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    assert status["state"] == "error"
    assert status["error_code"] == "OAUTH_STATE_MISMATCH"
    assert oauth_env.portal.count("POST", OPENROUTER_KEYS) == 0
    assert oauth_env.vault.list_refs() == []
    assert "attacker-code" not in json.dumps(status)


async def test_loopback_code_without_state_rejected(oauth_env: OAuthEnv) -> None:
    """成功回调必须带 state；缺 state 视为 CSRF，不换 token。"""
    start = await service.login_start(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    response = await _callback(start["redirect_uri"], code="no-state-code")
    assert response.status_code == 400
    status = await service.login_status(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    assert status["state"] == "error"
    assert status["error_code"] == "OAUTH_STATE_MISMATCH"
    assert oauth_env.portal.count("POST", OPENROUTER_KEYS) == 0
    assert oauth_env.vault.list_refs() == []


async def test_loopback_callback_timeout_expires_and_closes_listener(
    oauth_env: OAuthEnv,
) -> None:
    """超过会话 TTL：状态 expired，监听器关闭，端口不再接受连接。"""
    start = await service.login_start(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    session = service._get_session("openrouter")  # noqa: SLF001 - 断言监听器已释放
    assert session is not None and session.loopback is not None
    port = urlparse(start["redirect_uri"]).port

    oauth_env.clock.advance(service.DEFAULT_SESSION_TTL_S + 1)
    status = await service.login_status(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    assert status["state"] == "expired"
    assert status["error_code"] == "OAUTH_CALLBACK_TIMEOUT"
    assert session.loopback is None
    assert oauth_env.portal.count("POST", OPENROUTER_KEYS) == 0

    # 端口已关闭：连接直接失败（不是超时）。
    with pytest.raises((httpx.ConnectError, httpx.ConnectTimeout)):
        await _callback(f"http://127.0.0.1:{port}/oauth/callback", code="late")


async def test_loopback_token_never_reaches_logs(
    oauth_env: OAuthEnv, caplog: pytest.LogCaptureFixture
) -> None:
    """token / 授权码只在 vault 与内存里，INFO 日志不得出现。"""
    caplog.set_level(logging.DEBUG, logger="dev_swarm.providers.oauth")
    oauth_env.portal.add_json("POST", OPENROUTER_KEYS, {"key": "sk-or-v1-ultra-secret"})
    start = await service.login_start(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    await _callback(
        start["redirect_uri"],
        code="auth-code-ultra-secret",
        state=start["callback_state"],
    )
    done = await service.login_status(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    assert done["state"] == "authorized"
    assert "sk-or-v1-ultra-secret" not in caplog.text
    assert "auth-code-ultra-secret" not in caplog.text
    assert "code_verifier" not in caplog.text


async def test_loopback_unknown_path_is_404(oauth_env: OAuthEnv) -> None:
    """非回调路径不投递结果，避免任意本地请求触发登录。"""
    start = await service.login_start(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    port = urlparse(start["redirect_uri"]).port
    async with httpx.AsyncClient(trust_env=False, timeout=5.0) as client:
        response = await client.get(f"http://127.0.0.1:{port}/favicon.ico")
    assert response.status_code == 404
    status = await service.login_status(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    assert status["state"] == "pending"


async def test_loopback_access_denied_marks_denied(oauth_env: OAuthEnv) -> None:
    """浏览器带 error=access_denied：状态 denied，不请求 token。"""
    start = await service.login_start(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    response = await _callback(
        start["redirect_uri"], error="access_denied"
    )
    assert response.status_code == 400
    status = await service.login_status(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    assert status["state"] == "denied"
    assert status["error_code"] == "OAUTH_ACCESS_DENIED"
    assert oauth_env.portal.count("POST", OPENROUTER_KEYS) == 0


async def test_api_start_loopback_opens_browser_and_polls(
    oauth_env: OAuthEnv, api_client: httpx.AsyncClient
) -> None:
    """HTTP 契约：start 回 authorization_url/browser_opened，轮询收结果，凭据不外泄。"""
    oauth_env.portal.add_json("POST", OPENROUTER_KEYS, {"key": "sk-or-v1-api"})
    start = await api_client.post(
        "/api/v1/oauth/openrouter/start", json={"accept_risk": True}
    )
    assert start.status_code == 200, start.text
    body = start.json()
    assert body["state"] == "pending"
    assert body["browser_opened"] is True
    assert body["authorization_url"].startswith("https://openrouter.ai/auth?")
    assert body["redirect_uri"].startswith("http://127.0.0.1:")
    assert body["callback_state"]
    assert "device_code" not in body
    assert "code_verifier" not in body
    assert oauth_env.opened == [body["authorization_url"]]

    callback = await _callback(
        body["redirect_uri"], code="api-auth-code", state=body["callback_state"]
    )
    assert callback.status_code == 200

    status = await api_client.get("/api/v1/oauth/openrouter/status")
    assert status.status_code == 200
    payload = status.json()
    assert payload["state"] == "authorized"
    assert payload["provider_ready"] is True
    assert "api-auth-code" not in status.text
    assert "sk-or-v1-api" not in status.text
    assert oauth_env.vault.get("openrouter:api_key") == "sk-or-v1-api"


def test_pkce_challenge_is_s256() -> None:
    """verifier/challenge 满足 RFC 7636：43–128 字符 + S256 摘要。"""
    import base64
    import hashlib

    verifier, challenge = flows.pkce_pair()
    assert 43 <= len(verifier) <= 128
    expected = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).decode("ascii").rstrip("=")
    assert challenge == expected
