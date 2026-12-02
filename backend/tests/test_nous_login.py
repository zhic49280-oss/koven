"""Nous Portal（device_code）验收：正常路径、退避、终态、超时、刷新、vault 不泄露。

全部用 ``httpx.MockTransport`` 脚本化，不真打网络。
"""

from __future__ import annotations

import json

import httpx
import pytest

from dev_swarm.providers import nous_login
from dev_swarm.providers.oauth import flows, service
from dev_swarm.providers.store import PROVIDER_TYPES
# 把 fixture 直接导入本模块命名空间，pytest 才会发现（oauth_support 不是插件）。
from oauth_support import OAuthEnv, api_client, form_of, oauth_env  # noqa: F401

DEVICE_PATH = "/api/oauth/device/code"
TOKEN_PATH = "/api/oauth/token"
DEVICE_CODE = "nous-device-code-do-not-leak"


def _device_payload() -> dict[str, object]:
    return {
        "device_code": DEVICE_CODE,
        "user_code": "ABCD-1234",
        "verification_uri": "https://portal.nousresearch.com/device",
        "verification_uri_complete": "https://portal.nousresearch.com/device?code=ABCD-1234",
        "expires_in": 600,
        "interval": 5,
    }


def _token_payload(access: str = "nous-access-token-0001") -> dict[str, object]:
    return {
        "access_token": access,
        "refresh_token": "nous-refresh-token-0001",
        "expires_in": 3600,
        "token_type": "Bearer",
        "scope": "inference:invoke",
    }


def _expected_provider_type() -> str:
    return "openai_compatible" if "openai_compatible" in PROVIDER_TYPES else "openai"


async def test_start_pending_then_authorized(oauth_env: OAuthEnv, api_client: httpx.AsyncClient) -> None:
    """pending → authorized：start 不下发 device_code，状态推进后写 vault 并建 Provider。"""
    oauth_env.portal.add_json("POST", DEVICE_PATH, _device_payload())
    oauth_env.portal.add_seq(
        "POST",
        TOKEN_PATH,
        [
            (400, {"error": "authorization_pending"}),
            (200, _token_payload()),
        ],
    )

    start = await api_client.post("/api/v1/nous/login/start")
    assert start.status_code == 200, start.text
    body = start.json()
    assert body["state"] == "pending"
    assert body["user_code"] == "ABCD-1234"
    assert body["client_id"] == "hermes-cli"
    assert "复用 Hermes CLI 的公开 client_id" in body["risk_note"]
    assert "device_code" not in body
    assert DEVICE_CODE not in start.text

    # 未到 interval：状态不应发请求
    first = await api_client.get("/api/v1/nous/login/status")
    assert first.json()["state"] == "pending"
    assert oauth_env.portal.count("POST", TOKEN_PATH) == 0

    oauth_env.clock.advance(body["interval"])
    second = await api_client.get("/api/v1/nous/login/status")
    assert second.json()["state"] == "pending"
    oauth_env.clock.advance(5)
    third = await api_client.get("/api/v1/nous/login/status")
    payload = third.json()
    assert payload["state"] == "authorized", payload
    assert payload["provider_ready"] is True
    assert DEVICE_CODE not in third.text

    assert oauth_env.vault.get("nous:access_token") == "nous-access-token-0001"
    assert oauth_env.vault.get("nous:refresh_token") == "nous-refresh-token-0001"
    assert oauth_env.vault.has("nous:expires_at")

    providers = oauth_env.providers_json["providers"]
    record = next(item for item in providers if item["id"] == "nous-portal")
    assert record["name"] == "Nous Portal"
    assert record["type"] == _expected_provider_type()
    assert record["base_url"] == "https://inference-api.nousresearch.com/v1"
    assert record["credential_ref"] == "nous:access_token"
    # gateway 取 key 的旧 ref 也同步了
    assert oauth_env.vault.get("cred:provider:nous-portal") == "nous-access-token-0001"


async def test_slow_down_increases_interval(oauth_env: OAuthEnv) -> None:
    """slow_down 必须把 interval +5s，下一次等待用新间隔。"""
    oauth_env.portal.add_seq(
        "POST",
        TOKEN_PATH,
        [
            (400, {"error": "slow_down"}),
            (200, _token_payload()),
        ],
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(oauth_env.portal))

    first = await flows.poll_device_flow(
        nous_login.NOUS_SPEC, device_code=DEVICE_CODE, client_id="hermes-cli", interval=5, http_client=client
    )
    assert first["state"] == "pending"
    assert first["interval"] == 10.0

    second = await flows.poll_device_flow(
        nous_login.NOUS_SPEC,
        device_code=DEVICE_CODE,
        client_id="hermes-cli",
        interval=first["interval"],
        http_client=client,
    )
    assert second["state"] == "authorized"
    await client.aclose()


async def test_device_code_flow_records_slow_down_sleep(oauth_env: OAuthEnv) -> None:
    """完整轮询的 sleep 序列应为 [5, 5, 10]（第三次是 slow_down 后的新间隔）。"""
    oauth_env.portal.add_seq(
        "POST",
        TOKEN_PATH,
        [
            (400, {"error": "authorization_pending"}),
            (400, {"error": "slow_down"}),
            (200, _token_payload()),
        ],
    )
    clock = oauth_env.clock
    client = httpx.AsyncClient(transport=httpx.MockTransport(oauth_env.portal))
    result = await flows.device_code_flow(
        nous_login.NOUS_SPEC,
        device_code=DEVICE_CODE,
        client_id="hermes-cli",
        expires_in=600,
        interval=5,
        http_client=client,
        sleep=clock.sleep,
        clock=clock,
    )
    assert result["attempts"] == 3
    assert clock.sleeps == [5.0, 5.0, 10.0]
    await client.aclose()


async def test_expired_token_maps_to_stable_code(oauth_env: OAuthEnv) -> None:
    """expired_token → OAUTH_DEVICE_EXPIRED（不再轮询）。"""
    oauth_env.portal.add_json("POST", TOKEN_PATH, {"error": "expired_token"})
    client = httpx.AsyncClient(transport=httpx.MockTransport(oauth_env.portal))

    single = await flows.poll_device_flow(
        nous_login.NOUS_SPEC, device_code=DEVICE_CODE, client_id="hermes-cli", http_client=client
    )
    assert single["state"] == "expired"
    assert single["code"] == "OAUTH_DEVICE_EXPIRED"

    with pytest.raises(flows.OAuthFlowError) as excinfo:
        await flows.device_code_flow(
            nous_login.NOUS_SPEC,
            device_code=DEVICE_CODE,
            client_id="hermes-cli",
            expires_in=60,
            interval=1,
            http_client=client,
            sleep=oauth_env.clock.sleep,
            clock=oauth_env.clock,
        )
    assert excinfo.value.code == "OAUTH_DEVICE_EXPIRED"
    await client.aclose()


async def test_access_denied_maps_to_stable_code(oauth_env: OAuthEnv) -> None:
    """access_denied → OAUTH_ACCESS_DENIED。"""
    oauth_env.portal.add_json("POST", TOKEN_PATH, {"error": "access_denied"})
    client = httpx.AsyncClient(transport=httpx.MockTransport(oauth_env.portal))
    result = await flows.poll_device_flow(
        nous_login.NOUS_SPEC, device_code=DEVICE_CODE, client_id="hermes-cli", http_client=client
    )
    assert result["state"] == "denied"
    assert result["code"] == "OAUTH_ACCESS_DENIED"
    await client.aclose()


async def test_poll_timeout_is_bounded(oauth_env: OAuthEnv) -> None:
    """总超时 12s / interval 5s：只允许 2 次 token 请求，第三次前必须失败。"""
    oauth_env.portal.add_json("POST", TOKEN_PATH, {"error": "authorization_pending"})
    clock = oauth_env.clock
    client = httpx.AsyncClient(transport=httpx.MockTransport(oauth_env.portal))

    with pytest.raises(flows.OAuthFlowError) as excinfo:
        await flows.device_code_flow(
            nous_login.NOUS_SPEC,
            device_code=DEVICE_CODE,
            client_id="hermes-cli",
            timeout=12,
            interval=5,
            http_client=client,
            sleep=clock.sleep,
            clock=clock,
        )
    assert excinfo.value.code == "OAUTH_LOGIN_TIMEOUT"
    assert oauth_env.portal.count("POST", TOKEN_PATH) == 2
    assert "已轮询 2 次" in excinfo.value.message
    await client.aclose()


async def test_refresh_success_updates_vault(oauth_env: OAuthEnv) -> None:
    """到期前刷新成功：新 access_token 落 vault，旧 refresh_token 保留。"""
    oauth_env.vault.set("nous:access_token", "old-access")
    oauth_env.vault.set("nous:refresh_token", "old-refresh")
    oauth_env.vault.set("nous:expires_at", "2020-01-01T00:00:00+00:00")
    oauth_env.portal.add_json("POST", TOKEN_PATH, {"access_token": "new-access", "expires_in": 3600})

    result = await nous_login.refresh_if_needed(vault=oauth_env.vault, paths=oauth_env.paths)
    assert result["refreshed"] is True
    assert result["code"] == ""
    assert oauth_env.vault.get("nous:access_token") == "new-access"
    assert oauth_env.vault.get("nous:refresh_token") == "old-refresh"
    form = form_of(oauth_env.portal.hits("POST", TOKEN_PATH)[0])
    assert form["grant_type"] == "refresh_token"
    assert form["refresh_token"] == "old-refresh"


async def test_refresh_failure_returns_code_without_raising(oauth_env: OAuthEnv) -> None:
    """刷新被拒 → NOUS_REFRESH_FAILED，旧 token 保留，不抛异常、不写坏值。"""
    oauth_env.vault.set("nous:access_token", "old-access")
    oauth_env.vault.set("nous:refresh_token", "old-refresh")
    oauth_env.vault.set("nous:expires_at", "2020-01-01T00:00:00+00:00")
    oauth_env.portal.add_json("POST", TOKEN_PATH, {"error": "invalid_grant"}, 400)

    result = await nous_login.refresh_if_needed(vault=oauth_env.vault, paths=oauth_env.paths)
    assert result["refreshed"] is False
    assert result["code"] == "NOUS_REFRESH_FAILED"
    assert result["provider_ready"] is True
    assert oauth_env.vault.get("nous:access_token") == "old-access"


async def test_refresh_skipped_when_far_from_expiry(oauth_env: OAuthEnv) -> None:
    """离到期 > 120s 不发请求（提前量 120s）。"""
    oauth_env.vault.set("nous:access_token", "old-access")
    oauth_env.vault.set("nous:refresh_token", "old-refresh")
    oauth_env.vault.set("nous:expires_at", "2999-01-01T00:00:00+00:00")
    result = await nous_login.refresh_if_needed(vault=oauth_env.vault, paths=oauth_env.paths)
    assert result["code"] == ""
    assert result["refreshed"] is False
    assert oauth_env.portal.count("POST", TOKEN_PATH) == 0


async def test_client_id_override_from_providers_json(oauth_env: OAuthEnv) -> None:
    """``nous_oauth.client_id`` 覆盖默认 hermes-cli 并回显在 start 响应；建记录后仍保留该配置。"""
    target = oauth_env.paths.config_dir / "providers.json"
    target.write_text(json.dumps({"nous_oauth": {"client_id": "my-own-client"}}), encoding="utf-8")
    oauth_env.portal.add_json("POST", DEVICE_PATH, _device_payload())
    oauth_env.portal.add_json("POST", TOKEN_PATH, _token_payload())
    start = await service.login_start("nous", paths=oauth_env.paths, vault=oauth_env.vault)
    assert start["client_id"] == "my-own-client"
    assert start["client_id_source"] == "section"
    form = form_of(oauth_env.portal.hits("POST", DEVICE_PATH)[0])
    assert form["client_id"] == "my-own-client"
    assert form["scope"] == "inference:invoke"

    oauth_env.clock.advance(start["interval"])
    done = await service.login_status("nous", paths=oauth_env.paths, vault=oauth_env.vault)
    assert done["state"] == "authorized", done
    document = oauth_env.providers_json
    assert document["nous_oauth"] == {"client_id": "my-own-client"}
    assert any(item["id"] == "nous-portal" for item in document["providers"])


async def test_vault_tokens_not_exposed_by_rest(
    oauth_env: OAuthEnv, api_client: httpx.AsyncClient
) -> None:
    """token 只进 vault：Providers REST 不回明文；``GET /secrets``（若已合并）也只回掩码。"""
    from dev_swarm.api.app import create_app

    oauth_env.vault.set("nous:access_token", "nous-access-token-very-secret")
    oauth_env.vault.set("nous:refresh_token", "nous-refresh-token-very-secret")

    providers = await api_client.get("/api/v1/providers")
    assert providers.status_code == 200
    assert "nous-access-token-very-secret" not in providers.text

    routes = {getattr(route, "path", "") for route in create_app().routes}
    if "/api/v1/secrets" not in routes:
        pytest.skip("GET /secrets 由 P6-01 密钥中心卡提供，本分支尚未合入")
    response = await api_client.get("/api/v1/secrets")
    assert response.status_code == 200, response.text
    assert "nous-access-token-very-secret" not in response.text
    assert "nous-refresh-token-very-secret" not in response.text


async def test_logout_clears_nous_refs(oauth_env: OAuthEnv, api_client: httpx.AsyncClient) -> None:
    """logout 删除三个 nous ref 与同步的 provider ref。"""
    for ref, value in (
        ("nous:access_token", "a"),
        ("nous:refresh_token", "b"),
        ("nous:expires_at", "2030-01-01T00:00:00+00:00"),
        ("cred:provider:nous-portal", "a"),
    ):
        oauth_env.vault.set(ref, value)

    response = await api_client.post("/api/v1/nous/logout")
    assert response.status_code == 200, response.text
    assert response.json()["logged_out"] is True
    assert response.json()["provider_ready"] is False
    for ref in ("nous:access_token", "nous:refresh_token", "nous:expires_at", "cred:provider:nous-portal"):
        assert not oauth_env.vault.has(ref)


def test_nous_spec_carries_verified_endpoints() -> None:
    """registry 的 Nous 参数与实测一致（防手滑改端点）。"""
    spec = nous_login.NOUS_SPEC
    assert spec.client_id == "hermes-cli"
    assert spec.scope == "inference:invoke"
    assert spec.device_code_url == "https://portal.nousresearch.com/api/oauth/device/code"
    assert spec.token_url == "https://portal.nousresearch.com/api/oauth/token"
    assert spec.inference_base_url == "https://inference-api.nousresearch.com/v1"
    assert spec.refresh_skew_s == 120
