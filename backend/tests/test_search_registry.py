"""P6-01 验收：搜索源注册表、主源切换门禁与回退链的 ``used_source``。

全部网络调用走 ``httpx.MockTransport``；配置写到每个用例独立的临时数据根。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from koven.api import search as search_api
from koven.api.app import create_app
from koven.integrations import search_registry
from koven.integrations.web_search import WebSearchRouter
from koven.providers.vault import MemoryVault
from koven.runtime import handshake

TOKEN = "p6s1" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _vault(**keys: str) -> MemoryVault:
    vault = MemoryVault()
    for source_id, value in keys.items():
        vault.set(f"cred:search:{source_id}", value)
    return vault


@pytest.fixture()
def data_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """每个用例独立的 ``KOVEN_HOME``（search.json 不串）。"""

    home = tmp_path / "search-home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(home))
    return home


@pytest.fixture()
def vault(monkeypatch: pytest.MonkeyPatch) -> MemoryVault:
    """共享的内存保险库：``get_search_vault()`` 每次调用都返回同一实例。"""

    store = MemoryVault()
    monkeypatch.setattr(search_api, "_VAULT_FACTORY", lambda: store)
    return store


@pytest.fixture()
def client(data_home: Path):
    handshake.set_handshake_token(TOKEN)
    with TestClient(create_app()) as test_client:
        yield test_client
    handshake.clear_handshake_token()


def _search_payload(host: str) -> dict[str, Any]:
    if host == "api.tavily.com":
        return {"results": [{"title": "t", "url": "https://tavily.example/1", "content": "c"}]}
    if host == "api.search.brave.com":
        return {"web": {"results": [{"title": "b", "url": "https://brave.example/1", "description": "d"}]}}
    return {"results": []}


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def test_registry_lists_providers_with_key_state() -> None:
    empty = search_registry.registry_status(MemoryVault(), selected="")
    assert [item["id"] for item in empty] == ["tavily", "brave", "exa", "firecrawl", "nous"]
    assert all(item["configured"] is False and item["available"] is False for item in empty)
    keyed = [item for item in empty if item["credential_kind"] == "api_key"]
    assert all(item["secret_ref"] == f"cred:search:{item['id']}" for item in keyed)
    # Nous 走 OAuth 登录态，ref 必须是 providers/oauth 的同一份（没有 Key 输入框）。
    nous = next(item for item in empty if item["id"] == "nous")
    assert nous["credential_kind"] == "oauth"
    assert nous["requires_key"] is False
    assert nous["secret_ref"] == "nous:access_token"

    configured = search_registry.registry_status(
        _vault(tavily="tvly-x", brave="b"), selected="tavily"
    )
    states = {item["id"]: item for item in configured}
    assert states["tavily"]["configured"] is True
    assert states["tavily"]["selected"] is True
    assert states["exa"]["available"] is False


def test_get_providers_endpoint_defaults_to_empty_selection(client: TestClient) -> None:
    response = client.get("/api/v1/search/providers", headers=AUTH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["providers"]) == 5
    assert {item["id"] for item in body["providers"]} == {
        "tavily",
        "brave",
        "exa",
        "firecrawl",
        "nous",
    }
    assert body["selected"] == ""
    assert body["chain"] == []


def test_provider_capabilities_follow_extract_engine_order(client: TestClient) -> None:
    """能力来自真实执行器清单：三家有抓取，Brave 只有搜索。"""

    body = client.get("/api/v1/search/providers", headers=AUTH).json()
    capabilities = {item["id"]: item["capabilities"] for item in body["providers"]}
    assert capabilities["firecrawl"] == ["search", "extract"]
    assert capabilities["tavily"] == ["search", "extract"]
    assert capabilities["exa"] == ["search", "extract"]
    assert capabilities["brave"] == ["search"]
    # 注册表之外的零 Key 兜底源同样不能自称能抓取。
    assert search_api.search_provider_capabilities("builtin") == ["search"]
    assert search_api.search_provider_capabilities("browser") == ["search"]


def test_selecting_unconfigured_source_is_rejected_with_400(
    client: TestClient, data_home: Path
) -> None:
    response = client.put("/api/v1/search/provider", json={"id": "tavily"}, headers=AUTH)
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "SEARCH_SOURCE_NOT_CONFIGURED"
    assert detail["hint"]
    # 被拒绝的源绝不能写进配置
    config_path = data_home / "config" / "search.json"
    assert not config_path.exists() or "provider" not in json.loads(
        config_path.read_text(encoding="utf-8")
    )


def test_unknown_provider_is_404(client: TestClient) -> None:
    response = client.put("/api/v1/search/provider", json={"id": "bing"}, headers=AUTH)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "SEARCH_SOURCE_NOT_FOUND"


def test_selecting_configured_source_persists_and_reorders_chain(
    client: TestClient, vault: MemoryVault, data_home: Path
) -> None:
    vault.set("cred:search:tavily", "tvly-x")
    vault.set("cred:search:firecrawl", "fc-x")

    response = client.put("/api/v1/search/provider", json={"id": "firecrawl"}, headers=AUTH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["selected"] == "firecrawl"
    assert body["chain"][0] == "firecrawl"
    assert body["chain"] == ["firecrawl", "tavily"]

    saved = json.loads((data_home / "config" / "search.json").read_text(encoding="utf-8"))
    assert saved["provider"] == "firecrawl"
    assert client.get("/api/v1/search/providers", headers=AUTH).json()["selected"] == "firecrawl"


def test_chain_skips_sources_without_key() -> None:
    chain = search_registry.chain(_vault(brave="b"), {"priority": ["tavily", "brave", "exa"]})
    assert chain == ["brave"]
    assert search_registry.chain(MemoryVault(), {}) == []


# ---------------------------------------------------------------------------
# 回退与 used_source
# ---------------------------------------------------------------------------


async def test_primary_500_falls_back_and_reports_used_source() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "api.tavily.com":
            return httpx.Response(500, json={"message": "upstream exploded"})
        return httpx.Response(200, json=_search_payload(request.url.host))

    vault = _vault(tavily="tvly-x", brave="b-x")
    chain = search_registry.chain(vault, {"provider": "tavily"})
    assert chain == ["tavily", "brave"]

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        router = WebSearchRouter(vault=vault, client=http, priority=tuple(chain))
        outcome = await router.search_detailed("dev swarm desktop", 5)

    assert calls == ["api.tavily.com", "api.search.brave.com"]
    body = outcome.to_dict()
    assert body["used_source"] == "brave"
    assert body["source"] == "brave"
    assert body["degraded"] is True
    assert body["attempts"] == ["tavily", "brave"]
    assert body["failures"][0]["source"] == "tavily"
    assert body["failures"][0]["status_code"] == 500


def test_search_endpoint_returns_used_source_after_fallback(
    client: TestClient, vault: MemoryVault
) -> None:
    vault.set("cred:search:tavily", "tvly-x")
    vault.set("cred:search:brave", "b-x")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(503, text="down")
        return httpx.Response(200, json=_search_payload(request.url.host))

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    chain = search_registry.chain(vault, {"provider": "tavily"})
    search_api.set_search_router_factory(
        lambda: WebSearchRouter(vault=vault, client=http, priority=tuple(chain))
    )
    try:
        response = client.post("/api/v1/search", json={"query": "dev swarm desktop"}, headers=AUTH)
    finally:
        search_api.set_search_router_factory(None)
        asyncio.run(http.aclose())

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["used_source"] == "brave"
    assert body["results"][0]["url"] == "https://brave.example/1"


def test_builtin_is_last_resort_when_no_api_source_configured() -> None:
    """零 Key 时链为空，WebSearchRouter 仍会走到 Builtin（08 §2.4 的兜底语义）。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "html.duckduckgo.com":
            return httpx.Response(
                200,
                text=(
                    '<div class="result"><a class="result__a" href="https://example.com/a">A</a>'
                    '<a class="result__snippet">alpha</a></div>'
                ),
            )
        raise AssertionError(f"不该请求 {request.url.host}")

    async def run() -> dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            router = WebSearchRouter(vault=MemoryVault(), client=http)
            outcome = await router.search_detailed("dev swarm desktop", 3)
            return outcome.to_dict()

    body = asyncio.run(run())
    assert body["used_source"] == "builtin"
    assert body["results"][0]["title"] == "A"
