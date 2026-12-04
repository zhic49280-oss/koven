"""xAI / MiniMax / OpenRouter / 未支持 provider 的 OAuth 验收。

每家至少 3 例（成功、pending→success、失败码），全部 ``httpx.MockTransport``：

- xai：OIDC discovery → device_code → 轮询；discovery 失败；denied；refresh 走
  discovery 给出的 token 端点；
- minimax：``user_code`` + PKCE 流程（grant_type=user_code、code_verifier）；
  state 不匹配；
- openrouter：loopback PKCE（无 client_id、无 refresh），回调换普通 API Key；
  state 不匹配 / 授权码被拒；
- codex / qwen / anthropic：``state="unsupported"`` + 原因；未知 provider 404。
"""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from koven.providers.oauth import PROVIDER_SPECS, flows, service
from koven.providers.store import PROVIDER_TYPES
# 把 fixture 直接导入本模块命名空间，pytest 才会发现。
from oauth_support import (  # noqa: F401
    API_TOKEN,
    AUTH,
    OAuthEnv,
    api_client,
    form_of,
    json_of,
    json_response,
    oauth_env,
)

XAI_DISCOVERY = "/.well-known/openid-configuration"
XAI_DEVICE = "/oauth2/device/code"
XAI_TOKEN = "/oauth2/token"
MINIMAX_CODE = "/oauth/code"
MINIMAX_TOKEN = "/oauth/token"
OPENROUTER_KEYS = "/api/v1/auth/keys"

XAI_DEVICE_CODE = "xai-device-code-secret"
MINIMAX_DEVICE_CODE = "minimax-user-code-secret"


def _device(device_code: str, **extra: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "device_code": device_code,
        "user_code": "XYZW-9988",
        "verification_uri": "https://id.example/device",
        "expires_in": 900,
        "interval": 5,
    }
    payload.update(extra)
    return payload


def _expected_type() -> str:
    return "openai_compatible" if "openai_compatible" in PROVIDER_TYPES else "openai"


# ---------------------------------------------------------------------------
# xAI
# ---------------------------------------------------------------------------


async def test_xai_discovery_then_authorized(oauth_env: OAuthEnv) -> None:
    """discovery 给出 token_endpoint；设备码成功后写 vault + 建 xai provider。"""
    oauth_env.portal.add_json(
        "GET", XAI_DISCOVERY, {"token_endpoint": "https://auth.x.ai/oauth2/token"}
    )
    oauth_env.portal.add_json("POST", XAI_DEVICE, _device(XAI_DEVICE_CODE))
    oauth_env.portal.add_seq(
        "POST",
        XAI_TOKEN,
        [
            (400, {"error": "authorization_pending"}),
            (
                200,
                {
                    "access_token": "xai-access-1",
                    "refresh_token": "xai-refresh-1",
                    "expires_in": 21_600,
                },
            ),
        ],
    )

    start = await service.login_start("xai", paths=oauth_env.paths, vault=oauth_env.vault)
    assert start["state"] == "pending"
    assert start["user_code"] == "XYZW-9988"
    assert start["client_id"] == "b1a00492-073a-47ea-816f-4c329264a828"
    assert oauth_env.portal.count("GET", XAI_DISCOVERY) == 1
    assert XAI_DEVICE_CODE not in json.dumps(start)

    oauth_env.clock.advance(5)
    pending = await service.login_status("xai", paths=oauth_env.paths, vault=oauth_env.vault)
    assert pending["state"] == "pending"
    oauth_env.clock.advance(5)
    done = await service.login_status("xai", paths=oauth_env.paths, vault=oauth_env.vault)
    assert done["state"] == "authorized", done
    assert done["provider_ready"] is True
    # discovery 只在 start 调过一次，轮询复用会话里的 token_url
    assert oauth_env.portal.count("GET", XAI_DISCOVERY) == 1
    assert oauth_env.vault.get("xai:access_token") == "xai-access-1"
    record = next(p for p in oauth_env.providers_json["providers"] if p["id"] == "xai")
    assert record["type"] == _expected_type()
    assert record["base_url"] == "https://api.x.ai/v1"
    assert record["credential_ref"] == "xai:access_token"


async def test_xai_access_denied(oauth_env: OAuthEnv) -> None:
    """xAI 返回 access_denied → 状态 denied + OAUTH_ACCESS_DENIED。"""
    oauth_env.portal.add_json("GET", XAI_DISCOVERY, {"token_endpoint": "https://auth.x.ai/oauth2/token"})
    oauth_env.portal.add_json("POST", XAI_DEVICE, _device(XAI_DEVICE_CODE))
    oauth_env.portal.add_json("POST", XAI_TOKEN, {"error": "access_denied"}, 400)

    await service.login_start("xai", paths=oauth_env.paths, vault=oauth_env.vault)
    oauth_env.clock.advance(5)
    status = await service.login_status("xai", paths=oauth_env.paths, vault=oauth_env.vault)
    assert status["state"] == "denied"
    assert status["error_code"] == "OAUTH_ACCESS_DENIED"
    assert status["provider_ready"] is False
    assert not oauth_env.vault.has("xai:access_token")


async def test_xai_discovery_failure_is_explicit(oauth_env: OAuthEnv) -> None:
    """discovery 非 200 → OAUTH_DISCOVERY_FAILED（不猜 token 端点）。"""
    oauth_env.portal.add_json("GET", XAI_DISCOVERY, {"error": "nope"}, 503)
    with pytest.raises(flows.OAuthFlowError) as excinfo:
        await service.login_start("xai", paths=oauth_env.paths, vault=oauth_env.vault)
    assert excinfo.value.code == "OAUTH_DISCOVERY_FAILED"


async def test_xai_refresh_uses_discovered_endpoint(oauth_env: OAuthEnv) -> None:
    """刷新同样要先用 discovery 解析 token 端点。"""
    oauth_env.vault.set("xai:access_token", "old-xai")
    oauth_env.vault.set("xai:refresh_token", "rt-xai")
    oauth_env.vault.set("xai:expires_at", "2020-01-01T00:00:00+00:00")
    oauth_env.portal.add_json("GET", XAI_DISCOVERY, {"token_endpoint": "https://auth.x.ai/oauth2/token"})
    oauth_env.portal.add_json("POST", XAI_TOKEN, {"access_token": "new-xai", "expires_in": 21_600})

    result = await service.refresh_credentials("xai", paths=oauth_env.paths, vault=oauth_env.vault)
    assert result["refreshed"] is True
    assert oauth_env.vault.get("xai:access_token") == "new-xai"
    assert oauth_env.vault.get("xai:refresh_token") == "rt-xai"
    form = form_of(oauth_env.portal.hits("POST", XAI_TOKEN)[0])
    assert form["grant_type"] == "refresh_token"
    assert form["refresh_token"] == "rt-xai"


# ---------------------------------------------------------------------------
# MiniMax（user_code + PKCE）
# ---------------------------------------------------------------------------


async def test_minimax_start_uses_user_code_flow(oauth_env: OAuthEnv) -> None:
    """start：POST /oauth/code，带 response_type/PKCE/state/scope；expired_in 归一成秒。"""
    oauth_env.portal.add(
        "POST",
        MINIMAX_CODE,
        lambda request: json_response(
            {
                "user_code": MINIMAX_DEVICE_CODE,
                "verification_uri": "https://platform.minimax.io/device",
                "expired_in": 900,
                "interval_ms": 2000,
                "state": form_of(request)["state"],
            }
        ),
    )
    start = await service.login_start("minimax", paths=oauth_env.paths, vault=oauth_env.vault)
    assert start["state"] == "pending"
    assert start["interval"] == 2
    assert start["expires_in"] == 900
    form = form_of(oauth_env.portal.hits("POST", MINIMAX_CODE)[0])
    assert form["response_type"] == "code"
    assert form["client_id"] == "78257093-7e40-4613-99e0-527b14b39113"
    assert form["scope"] == "group_id profile model.completion"
    assert form["code_challenge_method"] == "S256"
    assert form["state"]
    # user_code 是给用户看的（MiniMax 用它轮询），必须下发；device_code/verifier 不下发。
    assert start["user_code"] == MINIMAX_DEVICE_CODE
    assert "device_code" not in start
    assert "code_verifier" not in start


async def test_minimax_poll_authorized_with_verifier(oauth_env: OAuthEnv) -> None:
    """轮询带 grant_type=user_code / user_code / code_verifier；成功后建 anthropic 端点 provider。"""
    oauth_env.portal.add(
        "POST",
        MINIMAX_CODE,
        lambda request: json_response(
            {
                "user_code": MINIMAX_DEVICE_CODE,
                "verification_uri": "https://platform.minimax.io/device",
                "expired_in": 900,
                "interval_ms": 2000,
                "state": form_of(request)["state"],
            }
        ),
    )
    oauth_env.portal.add_seq(
        "POST",
        MINIMAX_TOKEN,
        [
            (400, {"error": "authorization_pending"}),
            (200, {"access_token": "mm-access", "refresh_token": "mm-refresh", "expired_in": 3600}),
        ],
    )
    await service.login_start("minimax", paths=oauth_env.paths, vault=oauth_env.vault)
    oauth_env.clock.advance(2)
    assert (
        await service.login_status("minimax", paths=oauth_env.paths, vault=oauth_env.vault)
    )["state"] == "pending"
    oauth_env.clock.advance(2)
    done = await service.login_status("minimax", paths=oauth_env.paths, vault=oauth_env.vault)
    assert done["state"] == "authorized", done

    form = form_of(oauth_env.portal.hits("POST", MINIMAX_TOKEN)[0])
    assert form["grant_type"] == "urn:ietf:params:oauth:grant-type:user_code"
    assert form["user_code"] == MINIMAX_DEVICE_CODE
    assert form["code_verifier"]
    record = next(p for p in oauth_env.providers_json["providers"] if p["id"] == "minimax")
    assert record["base_url"] == "https://api.minimax.io/anthropic"
    assert record["credential_ref"] == "minimax:access_token"


async def test_minimax_state_mismatch_rejected(oauth_env: OAuthEnv) -> None:
    """服务端回显的 state 与本地不一致 → OAUTH_STATE_MISMATCH（CSRF 防护）。"""
    oauth_env.portal.add_json(
        "POST",
        MINIMAX_CODE,
        {
            "user_code": MINIMAX_DEVICE_CODE,
            "verification_uri": "https://platform.minimax.io/device",
            "expired_in": 900,
            "state": "attacker-state",
        },
    )
    with pytest.raises(flows.OAuthFlowError) as excinfo:
        await service.login_start("minimax", paths=oauth_env.paths, vault=oauth_env.vault)
    assert excinfo.value.code == "OAUTH_STATE_MISMATCH"


# ---------------------------------------------------------------------------
# OpenRouter（loopback PKCE → 普通 API Key）
# ---------------------------------------------------------------------------


async def test_openrouter_start_builds_pkce_url(oauth_env: OAuthEnv) -> None:
    """授权 URL 带 callback_url + S256 challenge，且**不带 client_id**。"""
    start = await service.login_start(
        "openrouter",
        paths=oauth_env.paths,
        vault=oauth_env.vault,
        redirect_uri="http://127.0.0.1:9123/cb",
    )
    assert start["state"] == "pending"
    assert start["flow"] == "loopback_pkce"
    assert start["callback_state"]
    url = urlparse(start["authorization_url"])
    query = parse_qs(url.query)
    assert url.netloc == "openrouter.ai"
    assert query["callback_url"] == ["http://127.0.0.1:9123/cb"]
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["code_challenge"][0]) >= 43
    assert "client_id" not in query
    assert "device_code" not in start
    # 纯本地构造，不应发任何 HTTP 请求
    assert oauth_env.portal.requests == []


async def test_openrouter_callback_exchanges_api_key(oauth_env: OAuthEnv) -> None:
    """回调 → POST /auth/keys（JSON code+verifier）→ 以 openrouter:api_key 存 vault。"""
    start = await service.login_start(
        "openrouter", paths=oauth_env.paths, vault=oauth_env.vault
    )
    oauth_env.portal.add(
        "POST",
        OPENROUTER_KEYS,
        lambda _r: httpx.Response(200, json={"key": "sk-or-v1-test-key"}),
    )
    done = await service.complete_callback(
        "openrouter",
        code="auth-code-1",
        state=start["callback_state"],
        paths=oauth_env.paths,
        vault=oauth_env.vault,
    )
    assert done["state"] == "authorized"
    assert done["provider_ready"] is True

    body = json_of(oauth_env.portal.hits("POST", OPENROUTER_KEYS)[0])
    assert body["code"] == "auth-code-1"
    assert body["code_verifier"]
    assert body["code_challenge_method"] == "S256"

    assert oauth_env.vault.get("openrouter:api_key") == "sk-or-v1-test-key"
    assert not oauth_env.vault.has("openrouter:refresh_token")
    record = next(p for p in oauth_env.providers_json["providers"] if p["id"] == "openrouter")
    assert record["base_url"] == "https://openrouter.ai/api/v1"
    assert record["credential_ref"] == "openrouter:api_key"
    assert record["credential_kind"] == "api_key"
    assert record["type"] == _expected_type()


async def test_openrouter_callback_state_mismatch(oauth_env: OAuthEnv) -> None:
    """回调 state 不匹配 → OAUTH_STATE_MISMATCH，且不写任何凭据。"""
    await service.login_start("openrouter", paths=oauth_env.paths, vault=oauth_env.vault)
    with pytest.raises(flows.OAuthFlowError) as excinfo:
        await service.complete_callback(
            "openrouter",
            code="auth-code-1",
            state="wrong-state",
            paths=oauth_env.paths,
            vault=oauth_env.vault,
        )
    assert excinfo.value.code == "OAUTH_STATE_MISMATCH"
    assert not oauth_env.vault.has("openrouter:api_key")
    assert oauth_env.portal.count("POST", OPENROUTER_KEYS) == 0


async def test_openrouter_callback_rejected_code(oauth_env: OAuthEnv) -> None:
    """授权码无效/已用（403）→ OAUTH_CODE_REJECTED，不落库。"""
    start = await service.login_start("openrouter", paths=oauth_env.paths, vault=oauth_env.vault)
    oauth_env.portal.add_json("POST", OPENROUTER_KEYS, {"error": "invalid code"}, 403)
    with pytest.raises(flows.OAuthFlowError) as excinfo:
        await service.complete_callback(
            "openrouter",
            code="bad-code",
            state=start["callback_state"],
            paths=oauth_env.paths,
            vault=oauth_env.vault,
        )
    assert excinfo.value.code == "OAUTH_CODE_REJECTED"
    assert not oauth_env.vault.has("openrouter:api_key")


# ---------------------------------------------------------------------------
# 未支持 / 未知 provider
# ---------------------------------------------------------------------------


async def test_codex_start_reports_unsupported(api_client: httpx.AsyncClient) -> None:
    """Codex 没有公开 device_code 端点 → 200 + state=unsupported + 原因。"""
    response = await api_client.post("/api/v1/oauth/codex/start")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["state"] == "unsupported"
    assert payload["supported"] is False
    assert "deviceauth" in payload["reason"]
    assert payload["provider_ready"] is False


async def test_qwen_status_reports_unsupported(api_client: httpx.AsyncClient) -> None:
    """Qwen 只复用 qwen-cli 凭据 → status=unsupported。"""
    response = await api_client.get("/api/v1/oauth/qwen/status")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["state"] == "unsupported"
    assert "oauth_creds.json" in payload["reason"]


async def test_unknown_provider_returns_404(api_client: httpx.AsyncClient) -> None:
    """注册表里没有的名字 → 404 OAUTH_PROVIDER_NOT_FOUND。"""
    response = await api_client.post("/api/v1/oauth/not-a-provider/start")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "OAUTH_PROVIDER_NOT_FOUND"


async def test_catalog_marks_unsupported_with_reason(api_client: httpx.AsyncClient) -> None:
    """``/oauth/providers`` 列出全部 7 家，unsupported 自带原因。"""
    response = await api_client.get("/api/v1/oauth/providers")
    assert response.status_code == 200
    rows = {row["provider"]: row for row in response.json()}
    assert set(rows) == set(PROVIDER_SPECS)
    assert rows["openrouter"]["supported"] is True
    assert rows["nous"]["supported"] is True
    for name in ("codex", "qwen", "anthropic"):
        assert rows[name]["supported"] is False
        assert rows[name]["reason"]


# ---------------------------------------------------------------------------
# device_code 永不下发
# ---------------------------------------------------------------------------


def _contains_key(payload: object, needle: str) -> bool:
    if isinstance(payload, dict):
        return any(key == needle or _contains_key(value, needle) for key, value in payload.items())
    if isinstance(payload, list):
        return any(_contains_key(item, needle) for item in payload)
    return False


async def test_device_code_never_appears_in_api_responses(
    oauth_env: OAuthEnv, api_client: httpx.AsyncClient
) -> None:
    """设备码流程全链路（start/status/logout）里不出现 device_code 键或值。"""
    oauth_env.portal.add_json(
        "GET", XAI_DISCOVERY, {"token_endpoint": "https://auth.x.ai/oauth2/token"}
    )
    oauth_env.portal.add_json(
        "POST",
        XAI_DEVICE,
        {
            "device_code": "ultra-secret-device-code",
            "user_code": "AAAA-1111",
            "verification_uri": "https://auth.x.ai/device",
            "expires_in": 600,
            "interval": 5,
        },
    )
    oauth_env.portal.add_json(
        "POST",
        XAI_TOKEN,
        {"access_token": "xai-access-x", "refresh_token": "xai-refresh-x", "expires_in": 3600},
    )

    start = await api_client.post("/api/v1/oauth/xai/start", json={"accept_risk": True})
    assert start.status_code == 200
    oauth_env.clock.advance(5)
    status = await api_client.get("/api/v1/oauth/xai/status")
    logout = await api_client.post("/api/v1/oauth/xai/logout")

    for response in (start, status, logout):
        assert "ultra-secret-device-code" not in response.text
        assert not _contains_key(response.json(), "device_code")
        assert not _contains_key(response.json(), "code_verifier")
    assert status.json()["state"] == "authorized"


async def test_api_token_still_required(oauth_env: OAuthEnv) -> None:
    """OAuth 路由同样受 Bearer 中间件保护（无 token 401/403）。"""
    transport = httpx.ASGITransport(app=__import__("koven.api.app", fromlist=["create_app"]).create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://sidecar.test") as client:
        response = await client.post("/api/v1/oauth/nous/start")
    assert response.status_code in (401, 403)
