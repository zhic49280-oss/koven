"""Nous 订阅托管网关验收：搜索 / 提取 / 生图 + 「自带 Key 优先」路由。

约束：**全部 HTTP 走 ``httpx.MockTransport``**，不发真实请求；凭据用
``MemoryVault``（``nous:access_token`` / ``cred:search:*``），配置写在每个用例
独立的 ``KOVEN_HOME`` 里。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from koven.api import images as images_api
from koven.api import search as search_api
from koven.api.app import create_app
from koven.integrations import managed_tools, search_registry
from koven.integrations.managed_tools import ManagedToolError, NousManagedTools, decide_route
from koven.integrations.web_search import WebSearchRouter
from koven.providers.vault import MemoryVault
from koven.runtime import handshake
from koven.tools import image_tools
from koven.tools.base import ToolContext

TOKEN = "p6s1" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOUS_TOKEN = "nous-access-token"

PERPLEXITY_GATEWAY = "perplexity-gateway.nousresearch.com"
FIRECRAWL_GATEWAY = "firecrawl-gateway.nousresearch.com"
FAL_GATEWAY = "fal-gateway.nousresearch.com"


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def data_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "managed-home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(home))
    return home


@pytest.fixture()
def vault(monkeypatch: pytest.MonkeyPatch) -> MemoryVault:
    store = MemoryVault()
    monkeypatch.setattr(search_api, "_VAULT_FACTORY", lambda: store)
    return store


@pytest.fixture()
def client(data_home: Path):
    handshake.set_handshake_token(TOKEN)
    with TestClient(create_app()) as test_client:
        yield test_client
    handshake.clear_handshake_token()


def _managed(**kwargs: Any) -> NousManagedTools:
    return NousManagedTools(**kwargs)


# ---------------------------------------------------------------------------
# 客户端：搜索
# ---------------------------------------------------------------------------


async def test_managed_search_200_sends_bearer_and_fast_type() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["host"] = request.url.host
        seen["path"] = request.url.path
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "results": [
                    {"title": "Rust async", "url": "https://rust-lang.org/async", "snippet": "tokio"},
                    {"title": "noise", "url": "not-a-url"},
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        gateway = _managed(token_reader=lambda: NOUS_TOKEN)
        results = await gateway.search("rust async", 5, client=http)

    assert seen["host"] == PERPLEXITY_GATEWAY
    assert seen["path"] == "/search"
    assert seen["auth"] == f"Bearer {NOUS_TOKEN}"
    assert seen["body"]["search_type"] == "fast"
    assert seen["body"]["max_results"] == 5
    assert [item["url"] for item in results] == ["https://rust-lang.org/async"]
    assert results[0]["snippet"] == "tokio"


async def test_managed_search_without_token_is_explicit() -> None:
    gateway = _managed(token_reader=lambda: None)
    with pytest.raises(ManagedToolError) as excinfo:
        await gateway.search("rust async", 5)
    assert excinfo.value.code == "MANAGED_NO_TOKEN"
    assert excinfo.value.hint  # 必须给出下一步，不静默
    assert gateway.ready() is False


async def test_managed_search_401_refreshes_once_and_retries() -> None:
    """401 → 刷新一次 → 带新 token 重试；成功则不报错。"""

    calls: list[str] = []
    refreshed: list[int] = []
    state = {"token": "expired-token"}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.headers.get("authorization") or "")
        if len(calls) == 1:
            return httpx.Response(401, json={"error": "token expired"})
        return httpx.Response(200, json={"results": []})

    async def refresher() -> None:
        refreshed.append(1)
        state["token"] = "fresh-token"

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        gateway = _managed(token_reader=lambda: state["token"], refresher=refresher)
        results = await gateway.search("q", 3, client=http)

    assert results == []
    assert calls == ["Bearer expired-token", "Bearer fresh-token"]
    assert refreshed == [1]


async def test_managed_search_401_without_new_token_reports_auth_failed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "invalid token"})

    async def refresher() -> None:
        return None

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        gateway = _managed(token_reader=lambda: "stale", refresher=refresher)
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway.search("q", 3, client=http)
    assert excinfo.value.code == "MANAGED_AUTH_FAILED"
    assert excinfo.value.http_status == 401


async def test_managed_search_402_is_not_entitled() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"error": "billing required"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        gateway = _managed(token_reader=lambda: NOUS_TOKEN)
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway.search("q", 3, client=http)
    assert excinfo.value.code == "MANAGED_NOT_ENTITLED"
    assert excinfo.value.api_status == 403


def test_managed_status_reports_token_and_entitlement_source() -> None:
    empty = _managed(token_reader=lambda: None).status()
    assert empty["token_present"] is False
    assert empty["search"]["ready"] is False
    assert empty["reason"] == "NO_TOKEN"
    # 本地不预判权益：只能在请求时由网关裁决。
    assert empty["entitlement"]["checked"] is False

    ready = _managed(token_reader=lambda: NOUS_TOKEN).status()
    assert ready["token_present"] is True
    assert ready["search"]["ready"] is True
    assert ready["extract"]["vendor"] == "firecrawl"
    assert ready["image"]["backends"]["fal"]["supported"] is True
    assert ready["image"]["backends"]["krea"]["supported"] is True
    assert ready["image"]["backends"]["portal"]["supported"] is True
    # 三条通道各自声明协议，状态里如实报「接了哪条」。
    assert ready["image"]["backends"]["krea"]["protocol"] == "krea-jobs"
    assert ready["image"]["backends"]["portal"]["protocol"] == "chat-completions"


# ---------------------------------------------------------------------------
# 路由：用户自己的 Key 优先
# ---------------------------------------------------------------------------


def test_decide_route_prefers_user_key_over_gateway() -> None:
    direct = decide_route("firecrawl", user_key=True, managed_ready=True)
    assert (direct.channel, direct.reason) == ("direct", "user_key")

    fallback = decide_route("firecrawl", user_key=False, managed_ready=True)
    assert (fallback.channel, fallback.reason) == ("managed", "user_key_missing")

    blocked = decide_route("firecrawl", user_key=False, managed_ready=False)
    assert blocked.channel == "unavailable" and blocked.reason == "MISSING_KEY"
    assert blocked.hint

    nous = decide_route("nous", user_key=False, managed_ready=True)
    assert nous.channel == "managed" and nous.vendor == "perplexity"
    assert decide_route("nous", user_key=False, managed_ready=False).reason == "NO_TOKEN"
    # 网关不代理 tavily：没有 Key 就是不可用，不做假降级。
    assert decide_route("tavily", user_key=False, managed_ready=True).channel == "unavailable"


async def test_router_runs_nous_source_through_gateway() -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(
            200, json={"results": [{"title": "t", "url": "https://nous.example/1", "snippet": "s"}]}
        )

    vault = MemoryVault()
    vault.set("nous:access_token", NOUS_TOKEN)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        router = WebSearchRouter(
            vault=vault,
            client=http,
            priority=("nous",),
            managed=_managed(vault=vault),
        )
        outcome = await router.search_detailed("nous gateway", 3)

    assert hosts == [PERPLEXITY_GATEWAY]
    body = outcome.to_dict()
    assert body["used_source"] == "nous"
    assert body["results"][0]["url"] == "https://nous.example/1"


async def test_router_skips_nous_without_token_and_reports_reason() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - 不该发请求
        raise AssertionError(f"没有 token 不该请求 {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        router = WebSearchRouter(
            vault=MemoryVault(),
            client=http,
            priority=("nous",),
            enabled={"builtin": False, "browser": False},
            managed=_managed(vault=MemoryVault()),
        )
        status = {item["id"]: item for item in router.source_status()}
        assert status["nous"]["available"] is False
        assert status["nous"]["reason"] == "NO_TOKEN"
        outcome = await router.search_detailed("q", 3)
    assert outcome.results == []
    assert {"source": "nous", "reason": "NO_TOKEN"} in outcome.skipped


async def test_user_firecrawl_key_wins_over_managed_gateway() -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(200, json={"data": [{"title": "fc", "url": "https://fc.example/1"}]})

    vault = MemoryVault()
    vault.set("cred:search:firecrawl", "fc-user-key")
    vault.set("nous:access_token", NOUS_TOKEN)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        router = WebSearchRouter(
            vault=vault, client=http, priority=("firecrawl",), managed=_managed(vault=vault)
        )
        outcome = await router.search_detailed("q", 3)

    assert hosts == ["api.firecrawl.dev"]  # 官方接口，不是网关
    assert outcome.source == "firecrawl"
    assert outcome.results[0].url == "https://fc.example/1"


async def test_firecrawl_without_key_falls_back_to_managed_gateway() -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(200, json={"data": [{"title": "fc", "url": "https://fc.example/1"}]})

    vault = MemoryVault()
    vault.set("nous:access_token", NOUS_TOKEN)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        router = WebSearchRouter(
            vault=vault, client=http, priority=("firecrawl",), managed=_managed(vault=vault)
        )
        outcome = await router.search_detailed("q", 3)

    assert hosts == [FIRECRAWL_GATEWAY]
    assert outcome.source == "firecrawl"
    assert outcome.results[0].url == "https://fc.example/1"


async def test_extract_uses_managed_firecrawl_when_key_missing(tmp_path: Path) -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(
            200,
            json={
                "data": {
                    "markdown": "# Title\n\nbody text",
                    "metadata": {"title": "Title", "sourceURL": "https://example.com/a"},
                }
            },
        )

    vault = MemoryVault()
    vault.set("nous:access_token", NOUS_TOKEN)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        router = WebSearchRouter(
            vault=vault,
            client=http,
            managed=_managed(vault=vault),
            cache_dir=tmp_path,
        )
        items = await router.extract_urls(["https://example.com/a"], 12_000)

    assert hosts == [FIRECRAWL_GATEWAY]
    assert items[0]["ok"] is True
    assert items[0]["engine"] == "nous"
    assert "body text" in items[0]["content"]


# ---------------------------------------------------------------------------
# 生图
# ---------------------------------------------------------------------------


def _fal_handler(seen: list[str], *, status_body: dict[str, Any] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.host}{request.url.path}")
        if request.method == "POST" and request.url.host == FAL_GATEWAY:
            body = json.loads(request.content.decode("utf-8"))
            assert body["prompt"] == "a cat"
            return httpx.Response(
                200,
                json={
                    "request_id": "req-1",
                    "status_url": f"https://{FAL_GATEWAY}/status/req-1",
                    "response_url": f"https://{FAL_GATEWAY}/result/req-1",
                },
            )
        if request.url.path.startswith("/status/"):
            return httpx.Response(200, json=status_body or {"status": "COMPLETED"})
        return httpx.Response(200, json={"images": [{"url": "https://cdn.example/cat.png"}]})

    return handler


async def test_generate_image_returns_real_urls() -> None:
    seen: list[str] = []

    async def fast_sleep(_: float) -> None:
        return None

    async with httpx.AsyncClient(transport=httpx.MockTransport(_fal_handler(seen))) as http:
        gateway = _managed(token_reader=lambda: NOUS_TOKEN, sleep=fast_sleep)
        result = await gateway.generate_image(
            "a cat", model="fal-ai/flux-2/klein/9b", aspect_ratio="square", client=http
        )

    assert seen[0].startswith(f"POST {FAL_GATEWAY}/fal-ai/flux-2/klein/9b")
    assert result["images"] == ["https://cdn.example/cat.png"]
    assert result["backend"] == "fal"
    assert result["request_id"] == "req-1"


async def test_generate_image_without_token_is_not_wired() -> None:
    gateway = _managed(token_reader=lambda: None)
    with pytest.raises(ManagedToolError) as excinfo:
        await gateway.generate_image("a cat", model="fal-ai/flux-2-pro")
    assert excinfo.value.code == "MANAGED_NO_TOKEN"


async def test_generate_image_unknown_model_is_explicit_501() -> None:
    gateway = _managed(token_reader=lambda: NOUS_TOKEN)
    with pytest.raises(ManagedToolError) as excinfo:
        await gateway.generate_image("a cat", model="dall-e-3")
    assert excinfo.value.code == "IMAGE_MODEL_UNSUPPORTED"
    assert excinfo.value.api_status == 501
    assert excinfo.value.hint


async def test_generate_image_without_urls_never_fabricates() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(
                200,
                json={
                    "request_id": "req-2",
                    "status_url": f"https://{FAL_GATEWAY}/status/req-2",
                    "response_url": f"https://{FAL_GATEWAY}/result/req-2",
                },
            )
        if request.url.path.startswith("/status/"):
            return httpx.Response(200, json={"status": "COMPLETED"})
        return httpx.Response(200, json={"images": []})

    async def fast_sleep(_: float) -> None:
        return None

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        gateway = _managed(token_reader=lambda: NOUS_TOKEN, sleep=fast_sleep)
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway.generate_image("a cat", model="fal-ai/flux-2-pro", client=http)
    assert excinfo.value.code == "MANAGED_IMAGE_EMPTY"


# ---------------------------------------------------------------------------
# REST：后端选择 / 权益状态 / 生图端点
# ---------------------------------------------------------------------------


def test_backends_endpoint_reports_real_channels(client: TestClient, vault: MemoryVault) -> None:
    body = client.get("/api/v1/search/backends", headers=AUTH).json()
    channels = {item["id"]: item for item in body["search"]["options"]}
    assert channels["nous"]["available"] is False
    assert channels["nous"]["reason"] == "NO_TOKEN"
    assert channels["tavily"]["reason"] == "MISSING_KEY"
    assert body["managed"]["token_present"] is False

    vault.set("nous:access_token", NOUS_TOKEN)
    vault.set("cred:search:firecrawl", "fc-user-key")
    body = client.get("/api/v1/search/backends", headers=AUTH).json()
    channels = {item["id"]: item for item in body["search"]["options"]}
    assert channels["nous"]["available"] is True
    assert channels["nous"]["channel"] == "managed"
    # 自带 Key 优先：有 Key 的 firecrawl 走 direct，不是 managed。
    assert channels["firecrawl"]["channel"] == "direct"


def test_put_backends_rejects_unconfigured_and_does_not_persist(
    client: TestClient, vault: MemoryVault, data_home: Path
) -> None:
    response = client.put("/api/v1/search/backends", json={"search": "nous"}, headers=AUTH)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "SEARCH_SOURCE_NOT_CONFIGURED"
    saved = data_home / "config" / "search.json"
    assert not saved.exists() or "provider" not in json.loads(saved.read_text(encoding="utf-8"))


def test_put_backends_persists_selection_when_logged_in(
    client: TestClient, vault: MemoryVault, data_home: Path
) -> None:
    vault.set("nous:access_token", NOUS_TOKEN)
    response = client.put(
        "/api/v1/search/backends", json={"search": "nous", "extract": "nous"}, headers=AUTH
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["search"]["selected"] == "nous"
    assert body["extract"]["selected"] == "nous"
    saved = json.loads((data_home / "config" / "search.json").read_text(encoding="utf-8"))
    assert saved["provider"] == "nous"
    assert saved["extract"]["engine"] == "nous"


def test_managed_endpoint_reports_entitlement_source(client: TestClient) -> None:
    body = client.get("/api/v1/search/managed", headers=AUTH).json()
    assert body["provider"] == "nous"
    assert body["token_present"] is False
    assert body["entitlement"]["verdict_source"] == "gateway_response"


def test_image_generate_endpoint_without_login_is_not_wired(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        images_api, "build_managed_client", lambda vault=None: _managed(token_reader=lambda: None)
    )
    response = client.post("/api/v1/image/generate", json={"prompt": "a cat"}, headers=AUTH)
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "MANAGED_NO_TOKEN"
    assert detail["hint"]


def test_image_config_and_models_expose_real_catalog(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        images_api,
        "build_managed_client",
        lambda vault=None: _managed(token_reader=lambda: NOUS_TOKEN),
    )
    models = client.get("/api/v1/image/models", headers=AUTH).json()
    assert models["ready"] is True
    assert models["catalog_source"] == "builtin"
    assert {item["backend"] for item in models["models"]} == {"fal", "krea", "portal"}

    response = client.put("/api/v1/image/config", json={"provider": "nous"}, headers=AUTH)
    assert response.status_code == 200
    assert response.json()["provider"] == "nous"

    switched = client.put("/api/v1/image/config", json={"backend": "krea"}, headers=AUTH)
    assert switched.status_code == 200, switched.text
    assert switched.json()["backend"] == "krea"
    assert switched.json()["model"] == "krea-2-medium"
    assert switched.json()["ready"] is True

    bad = client.put("/api/v1/image/config", json={"model": "dall-e-3"}, headers=AUTH)
    assert bad.status_code == 501
    assert bad.json()["detail"]["code"] == "IMAGE_MODEL_UNSUPPORTED"


def test_image_generate_endpoint_returns_gateway_urls(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []

    async def fast_sleep(_: float) -> None:
        return None

    http = httpx.AsyncClient(transport=httpx.MockTransport(_fal_handler(seen)))
    gateway = _managed(token_reader=lambda: NOUS_TOKEN, sleep=fast_sleep, client=http)
    monkeypatch.setattr(images_api, "build_managed_client", lambda vault=None: gateway)
    try:
        response = client.post(
            "/api/v1/image/generate",
            json={"prompt": "a cat", "model": "fal-ai/flux-2/klein/9b"},
            headers=AUTH,
        )
    finally:
        asyncio.run(http.aclose())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["images"] == ["https://cdn.example/cat.png"]


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


async def test_image_generate_tool_reports_not_wired() -> None:
    ctx = ToolContext(session_id="s", worktree_path=".", extras={"managed_tools": _managed(token_reader=lambda: None)})
    result = await image_tools.execute(ctx, "image_generate", {"prompt": "a cat"})
    assert result.ok is False
    assert result.error_code == "MANAGED_NO_TOKEN"
    assert result.activity_kind == "thinking"


async def test_image_generate_tool_returns_urls_but_never_placeholders() -> None:
    class _Fake:
        def ready(self) -> bool:
            return True

        def image_model_backend(self, model: str) -> str:
            return "fal"

        async def generate_image(self, prompt: str, **kwargs: Any) -> dict[str, Any]:
            return {
                "provider": "nous",
                "backend": "fal",
                "model": kwargs.get("model") or "fal-ai/flux-2/klein/9b",
                "request_id": "req-tool",
                "images": ["https://cdn.example/out.png"],
            }

    ctx = ToolContext(session_id="s", worktree_path=".", extras={"managed_tools": _Fake()})
    result = await image_tools.execute(ctx, "image_generate", {"prompt": "a cat"})
    assert result.ok is True
    assert result.meta["images"] == ["https://cdn.example/out.png"]
    assert "https://cdn.example/out.png" in result.content

    class _Empty:
        def ready(self) -> bool:
            return True

        def image_model_backend(self, model: str) -> str:
            return "fal"

        async def generate_image(self, prompt: str, **kwargs: Any) -> dict[str, Any]:
            return {"images": [], "model": "fal-ai/flux-2/klein/9b"}

    empty = await image_tools.execute(
        ToolContext(session_id="s", worktree_path=".", extras={"managed_tools": _Empty()}),
        "image_generate",
        {"prompt": "a cat"},
    )
    assert empty.ok is False
    assert empty.error_code == "MANAGED_IMAGE_EMPTY"


def test_registry_nous_is_selectable_only_when_logged_in() -> None:
    empty = MemoryVault()
    with pytest.raises(search_registry.SearchProviderError) as excinfo:
        search_registry.ensure_selectable(empty, "nous")
    assert excinfo.value.status_code == 400
    assert "登录" in excinfo.value.hint

    logged_in = MemoryVault()
    logged_in.set("nous:access_token", NOUS_TOKEN)
    item = search_registry.ensure_selectable(logged_in, "nous")
    assert item.id == "nous"
    assert search_registry.chain(logged_in, {"provider": "nous"}) == ["nous"]


def test_search_json_provider_wins_over_config_yaml_primary(
    data_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """组合根不再让 ``config.yaml`` 的 primary 覆盖设置页选中的后端。"""

    from koven.api import swarm_service
    from koven.storage.app_config import AppConfig
    from koven.storage.config_store import ConfigStore
    from koven.storage.paths import AppPaths
    from koven.tools import web_tools

    paths = AppPaths(data_home)
    ConfigStore(paths).update("search.json", lambda data: {**data, "provider": "nous"})

    config = AppConfig()
    config.web.search.primary = "firecrawl"
    warnings = swarm_service.apply_search_priority(config, paths)
    assert warnings == []
    try:
        router = web_tools.get_default_router()
        ordered = [item.id for item in router.ordered_sources()]
        assert ordered[0] == "nous"
        # 托管客户端被注入：没有 token 时该源仍如实出现在源表里（标 NO_TOKEN）。
        assert "nous" in {item["id"] for item in router.source_status()}
    finally:
        web_tools.set_default_router(None)
