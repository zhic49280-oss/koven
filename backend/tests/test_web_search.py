"""P3-05 验收：搜索优先级降级、零配置 Builtin、正文提取与权限门禁。

全部用例使用 ``httpx.MockTransport``，不访问真实网络：

1. Tavily 超时 → Brave 200，返回结构化 ``SearchResult`` 且记录降级原因；
2. 全源失败 → 空列表 + 每个源的结构化失败码（不抛裸异常）；
3. 零配置（无任何 Key）→ Builtin 从 DuckDuckGo HTML 解析出 5 条结果；
4. ``fetch_url`` 清洗 ``<script>/<nav>`` 并按 ``max_chars`` 截断；
5. trafilatura 路径与 stdlib ``html.parser`` 回退路径各自覆盖；
6. ``verifier`` 未开启联网 → ``SEARCH_FORBIDDEN``，且网络调用为 0；
7. ``/search/sources`` 列出 5 个源与 Key/可用状态，``/search/test`` 返回真实延迟。

数据根只写仓库内 ``.tmp/search-home``。
"""

from __future__ import annotations

import os
import shutil
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from dev_swarm.api import search as search_api
from dev_swarm.api.app import create_app
from dev_swarm.integrations import web_search as ws
from dev_swarm.integrations.web_search import (
    SearchForbidden,
    SearchResult,
    WebSearchRouter,
    default_sources,
    has_trafilatura,
)
from dev_swarm.providers.vault import MemoryVault
from dev_swarm.roles.profiles import RoleProfileStore
from dev_swarm.runtime import handshake

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "search-home"
DDG_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "ddg_search.html"

TOKEN = "p305" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _rmtree(path: Path) -> None:
    def _onerror(func, target, _exc):  # noqa: ANN001 - shutil 3.11 回调签名
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


def _vault(**keys: str) -> MemoryVault:
    vault = MemoryVault()
    for source_id, value in keys.items():
        vault.set(f"cred:search:{source_id}", value)
    return vault


def _five(source: str) -> list[dict[str, Any]]:
    return [
        {
            "title": f"{source} result {index}",
            "url": f"https://example.com/{source}/{index}",
            "content": f"{source} snippet {index} with <b>markup</b>",
            "score": 1.0 - index / 10,
            "published_date": "2026-01-0%d" % (index + 1),
        }
        for index in range(5)
    ]


def _tavily_payload(count: int = 5) -> dict[str, Any]:
    return {"results": _five("tavily")[:count]}


def _brave_payload() -> dict[str, Any]:
    return {
        "web": {
            "results": [
                {
                    "title": f"brave result {i}",
                    "url": f"https://brave.example/{i}",
                    "description": f"brave description {i}",
                }
                for i in range(5)
            ]
        }
    }


def _callable(handler: Callable[[httpx.Request], httpx.Response]):
    return httpx.MockTransport(handler)


async def _search_with(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    vault: MemoryVault | None = None,
    **kwargs: Any,
):
    """构造带 MockTransport 的路由器；返回 (router, client, outcome)。"""

    async with httpx.AsyncClient(transport=_callable(handler)) as client:
        router = WebSearchRouter(vault=vault, client=client, **kwargs)
        outcome = await router.search_detailed("rust async runtime", 8)
        return router, outcome


ARTICLE_BODY = "\n".join(
    f"<p>Paragraph {i}: Tokio is an asynchronous runtime for Rust. It provides a scheduler, "
    f"an I/O driver, timers and synchronization primitives for building reliable services.</p>"
    for i in range(30)
)
ARTICLE_HTML = f"""<!doctype html>
<html><head><title>P3-05 Fixture Article</title>
<script>window.SCRIPT_SECRET = "leak-me";</script>
<style>.hidden {{ color: red; }}</style>
</head>
<body>
<nav>NAV_SHOULD_NOT_APPEAR</nav>
<header>HEADER_SHOULD_NOT_APPEAR</header>
<article>
<h1>Rust async runtime notes</h1>
{ARTICLE_BODY}
</article>
<footer>FOOTER_SHOULD_NOT_APPEAR</footer>
<aside>ASIDE_SHOULD_NOT_APPEAR</aside>
</body></html>"""


# ---------------------------------------------------------------------------
# 降级链
# ---------------------------------------------------------------------------


async def test_primary_timeout_degrades_to_backup_with_structured_results(caplog) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "api.tavily.com":
            raise httpx.ReadTimeout("tavily timed out", request=request)
        assert request.url.host == "api.search.brave.com"
        return httpx.Response(200, json=_brave_payload())

    router, outcome = await _search_with(handler, vault=_vault(tavily="tvly-test", brave="brave-test"))

    assert isinstance(router, WebSearchRouter)
    assert calls == ["api.tavily.com", "api.search.brave.com"]
    assert outcome.source == "brave"
    assert outcome.degraded is True
    assert outcome.attempts == ["tavily", "brave"]
    assert len(outcome.results) == 5
    assert all(isinstance(item, SearchResult) for item in outcome.results)
    first = outcome.results[0]
    assert first.title == "brave result 0"
    assert first.url == "https://brave.example/0"
    assert first.snippet == "brave description 0"
    assert first.source == "brave"
    assert outcome.failures[0].source == "tavily"
    assert outcome.failures[0].code == "TIMEOUT"
    assert outcome.failures[0].latency_ms >= 0
    assert any("降级" in record.message for record in caplog.records)
    assert "brave" in outcome.to_dict()["source"]


async def test_all_sources_fail_returns_empty_list_with_reasons() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="upstream down")

    router, outcome = await _search_with(
        handler,
        vault=_vault(tavily="t", brave="b", exa="e", firecrawl="f"),
    )

    assert outcome.results == []
    assert outcome.source is None
    assert outcome.ok is False
    assert outcome.attempts == ["tavily", "brave", "exa", "firecrawl", "builtin"]
    assert [item.code for item in outcome.failures] == ["UPSTREAM_5XX"] * 5
    assert {item.source for item in outcome.failures} == {
        "tavily",
        "brave",
        "exa",
        "firecrawl",
        "builtin",
    }
    # 不抛裸异常：``search()`` 同样返回空列表。
    async with httpx.AsyncClient(transport=_callable(handler)) as client:
        again = WebSearchRouter(vault=_vault(tavily="t"), client=client)
        assert await again.search("anything") == []


async def test_rate_limited_degrades_and_empty_payload_continues_chain() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            return httpx.Response(429, text="slow down")
        if request.url.host == "api.search.brave.com":
            return httpx.Response(200, json={"web": {"results": []}})
        return httpx.Response(200, text=DDG_FIXTURE.read_text(encoding="utf-8"))

    _, outcome = await _search_with(handler, vault=_vault(tavily="t", brave="b"))

    assert [item.code for item in outcome.failures] == ["RATE_LIMITED", "EMPTY_RESULTS"]
    assert outcome.source == "builtin"
    assert len(outcome.results) == 5


# ---------------------------------------------------------------------------
# 零配置 Builtin
# ---------------------------------------------------------------------------


async def test_zero_config_builtin_parses_five_ddg_results() -> None:
    fixture = DDG_FIXTURE.read_text(encoding="utf-8")
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        assert request.url.host == "html.duckduckgo.com"
        assert "rust+async" in str(request.url) or "rust%20async" in str(request.url)
        return httpx.Response(200, text=fixture, headers={"content-type": "text/html; charset=utf-8"})

    # 空保险库 = 一个 Key 都没配置。
    router, outcome = await _search_with(handler, vault=MemoryVault())

    assert hosts == ["html.duckduckgo.com"]
    assert outcome.source == "builtin"
    assert outcome.degraded is False
    assert outcome.skipped == [
        {"source": "tavily", "reason": "MISSING_KEY"},
        {"source": "brave", "reason": "MISSING_KEY"},
        {"source": "exa", "reason": "MISSING_KEY"},
        {"source": "firecrawl", "reason": "MISSING_KEY"},
    ]
    assert [item.title for item in outcome.results] == [
        "Tokio — An asynchronous Rust runtime",
        "tokio-rs/tokio: A runtime for writing reliable asynchronous applications",
        "tokio - Rust",
        "Tokio (software) - Wikipedia",
        "Asynchronous Programming in Rust",
    ]
    assert [item.url for item in outcome.results][:2] == ["https://tokio.rs/", "https://github.com/tokio-rs/tokio"]
    assert all(item.snippet for item in outcome.results)
    assert all(item.source == "builtin" for item in outcome.results)
    assert all("ads.example.com" != httpx.URL(item.url).host for item in outcome.results)


# ---------------------------------------------------------------------------
# fetch_url：正文提取 + 截断
# ---------------------------------------------------------------------------


async def test_fetch_url_extracts_article_and_truncates() -> None:
    if not has_trafilatura():
        pytest.skip("trafilatura 未安装；stdlib 路径由下一个用例覆盖")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=ARTICLE_HTML,
            headers={"content-type": "text/html; charset=utf-8"},
        )

    async with httpx.AsyncClient(transport=_callable(handler)) as client:
        router = WebSearchRouter(client=client)
        page = await router.fetch_url("https://example.com/article", max_chars=700)

    assert page.ok is True
    assert page.engine == "trafilatura"
    assert page.title == "P3-05 Fixture Article"
    assert page.bytes_fetched == len(ARTICLE_HTML.encode("utf-8"))
    assert page.bytes_fetched > 4_000
    assert page.chars <= 700
    assert page.truncated is True
    assert "Tokio is an asynchronous runtime for Rust" in page.content
    assert "SCRIPT_SECRET" not in page.content
    assert "NAV_SHOULD_NOT_APPEAR" not in page.content
    assert "FOOTER_SHOULD_NOT_APPEAR" not in page.content
    assert len(page.content) < page.bytes_fetched


async def test_fetch_url_stdlib_fallback_when_trafilatura_missing(monkeypatch) -> None:
    monkeypatch.setattr(ws, "_trafilatura", None)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=ARTICLE_HTML, headers={"content-type": "text/html"})

    async with httpx.AsyncClient(transport=_callable(handler)) as client:
        router = WebSearchRouter(client=client)
        page = await router.fetch_url("https://example.com/article", max_chars=900)

    assert page.ok is True
    assert page.engine == "stdlib"
    assert page.truncated is True
    assert page.chars <= 900
    assert "Rust async runtime notes" in page.content
    assert "# Rust async runtime notes" in page.content  # markdown 标题层级保留
    for forbidden in (
        "SCRIPT_SECRET",
        "NAV_SHOULD_NOT_APPEAR",
        "HEADER_SHOULD_NOT_APPEAR",
        "FOOTER_SHOULD_NOT_APPEAR",
        "ASIDE_SHOULD_NOT_APPEAR",
    ):
        assert forbidden not in page.content
    assert ws.extract_text_stdlib(ARTICLE_HTML)[0] == "P3-05 Fixture Article"


async def test_fetch_url_plain_text_and_structured_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/missing":
            return httpx.Response(404, text="not found")
        return httpx.Response(200, text="x" * 5_000, headers={"content-type": "text/plain"})

    async with httpx.AsyncClient(transport=_callable(handler)) as client:
        router = WebSearchRouter(client=client)
        page = await router.fetch_url("https://example.com/plain.txt", max_chars=500)
        missing = await router.fetch_url("https://example.com/missing")

    assert page.ok is True and page.engine == "raw"
    assert page.bytes_fetched == 5_000
    assert page.chars == 500
    assert page.truncated is True
    assert missing.ok is False
    assert missing.error_code == "HTTP_404"
    assert missing.status_code == 404
    assert missing.content == ""


# ---------------------------------------------------------------------------
# 角色权限
# ---------------------------------------------------------------------------


async def test_verifier_search_forbidden_before_any_network_call() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - 不应被调用
        calls.append(str(request.url))
        return httpx.Response(200, text="should not happen")

    async with httpx.AsyncClient(transport=_callable(handler)) as client:
        router = WebSearchRouter(vault=MemoryVault(), client=client)
        with pytest.raises(SearchForbidden) as caught:
            await router.search("secret query", role="verifier")
        with pytest.raises(SearchForbidden):
            await router.fetch_url("https://example.com", role="verifier")
        with pytest.raises(SearchForbidden):
            await router.search("x", permission=False)

    assert caught.value.code == "SEARCH_FORBIDDEN"
    assert caught.value.status_code == 403
    assert calls == []


async def test_verifier_can_be_enabled_explicitly() -> None:
    fixture = DDG_FIXTURE.read_text(encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=fixture, headers={"content-type": "text/html"})

    async with httpx.AsyncClient(transport=_callable(handler)) as client:
        router = WebSearchRouter(client=client, role_overrides={"verifier": True})
        results = await router.search("rust", max_results=3, role="verifier")
        assert len(results) == 3

    # 权限回调（生产由 RoleProfile 注入）优先于内置默认。
    async with httpx.AsyncClient(transport=_callable(handler)) as client:
        allowed = WebSearchRouter(client=client, permission=lambda role: True)
        assert len(await allowed.search("rust", role="verifier")) == 5


# ---------------------------------------------------------------------------
# 适配器解析
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source_id", "host", "payload", "expected_url", "expected_snippet"),
    [
        (
            "tavily",
            "api.tavily.com",
            _tavily_payload(2),
            "https://example.com/tavily/0",
            "tavily snippet 0 with markup",
        ),
        (
            "brave",
            "api.search.brave.com",
            {"web": {"results": [{"title": "B", "url": "https://b.example/1", "description": "<b>B</b> desc"}]}},
            "https://b.example/1",
            "B desc",
        ),
        (
            "exa",
            "api.exa.ai",
            {"results": [{"title": "E", "url": "https://e.example/1", "text": "Exa body"}]},
            "https://e.example/1",
            "Exa body",
        ),
        (
            "firecrawl",
            "api.firecrawl.dev",
            {"success": True, "data": [{"title": "F", "url": "https://f.example/1", "markdown": "# Firecrawl body"}]},
            "https://f.example/1",
            "# Firecrawl body",
        ),
    ],
)
async def test_api_adapters_normalize_results(
    source_id: str,
    host: str,
    payload: dict[str, Any],
    expected_url: str,
    expected_snippet: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == host
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=_callable(handler)) as client:
        router = WebSearchRouter(
            vault=_vault(**{source_id: "key-123"}),
            client=client,
            priority=[source_id],
        )
        results = await router.search("query", max_results=2)

    assert results, f"{source_id} 应至少返回一条结果"
    assert results[0].source == source_id
    assert results[0].url == expected_url
    assert results[0].snippet == expected_snippet
    assert "<b>" not in results[0].snippet


# ---------------------------------------------------------------------------
# API：sources / search / test / 权限
# ---------------------------------------------------------------------------


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    _rmtree(FIXTURE_HOME)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    _rmtree(FIXTURE_HOME)


@pytest.fixture()
async def api_client(home: Path) -> AsyncIterator[httpx.AsyncClient]:
    handshake.set_handshake_token(TOKEN)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://sidecar.test",
        headers=AUTH,
        timeout=30.0,
    ) as client:
        yield client
    handshake.clear_handshake_token()


@pytest.fixture()
async def inject_router(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Callable[..., WebSearchRouter]]:
    created: list[httpx.AsyncClient] = []

    def install(handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any) -> WebSearchRouter:
        client = httpx.AsyncClient(transport=_callable(handler))
        created.append(client)
        router = WebSearchRouter(client=client, **kwargs)
        search_api.set_search_router_factory(lambda: router)
        return router

    yield install
    search_api.set_search_router_factory(None)
    for client in created:
        await client.aclose()


async def test_sources_endpoint_lists_five_sources_with_key_state(
    api_client: httpx.AsyncClient, inject_router
) -> None:
    inject_router(
        lambda request: httpx.Response(200, json={"web": {"results": []}}),
        vault=_vault(tavily="tvly-1", brave="brave-1"),
    )

    response = await api_client.get("/api/v1/search/sources")
    assert response.status_code == 200, response.text
    payload = response.json()
    by_id = {item["id"]: item for item in payload["sources"]}

    assert payload["order"] == ["tavily", "brave", "exa", "firecrawl", "builtin"]
    assert len(payload["sources"]) == 5
    assert by_id["tavily"]["has_key"] is True and by_id["tavily"]["available"] is True
    assert by_id["brave"]["has_key"] is True
    assert by_id["exa"]["available"] is False and by_id["exa"]["reason"] == "MISSING_KEY"
    assert by_id["builtin"]["has_key"] is False
    assert by_id["builtin"]["available"] is True
    assert by_id["builtin"]["requires_key"] is False
    assert payload["default_source"] == "tavily"
    assert isinstance(payload["trafilatura"], bool)
    assert [item["priority"] for item in payload["sources"]] == [10, 20, 30, 40, 50]


async def test_search_endpoint_returns_degraded_results(
    api_client: httpx.AsyncClient, inject_router
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            raise httpx.ConnectTimeout("timeout", request=request)
        return httpx.Response(200, json=_brave_payload())

    inject_router(handler, vault=_vault(tavily="t", brave="b"))

    response = await api_client.post("/api/v1/search", json={"query": "tokio", "max_results": 5})
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["source"] == "brave"
    assert body["degraded"] is True
    assert len(body["results"]) == 5
    assert body["results"][0]["title"] == "brave result 0"
    assert body["results"][0]["source"] == "brave"
    assert body["failures"][0]["code"] == "TIMEOUT"
    # snippet 里的 <b> 已被清洗，前端不会收到 HTML。
    assert "<b>" not in body["results"][0]["snippet"]


async def test_search_endpoint_verifier_forbidden_then_enabled(
    api_client: httpx.AsyncClient, inject_router
) -> None:
    fixture = DDG_FIXTURE.read_text(encoding="utf-8")
    inject_router(lambda request: httpx.Response(200, text=fixture, headers={"content-type": "text/html"}))

    denied = await api_client.post("/api/v1/search", json={"query": "rust", "role": "verifier"})
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "SEARCH_FORBIDDEN"

    # 用户显式在角色档案里打开 web_search 后放行（真读 RoleProfileStore）。
    with RoleProfileStore() as store:
        store.update("verifier", {"tool_overrides": {"web_search": True}})

    allowed = await api_client.post("/api/v1/search", json={"query": "rust", "role": "verifier"})
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["source"] == "builtin"
    assert len(allowed.json()["results"]) == 5


async def test_search_test_endpoint_reports_latency_and_missing_key(
    api_client: httpx.AsyncClient, inject_router
) -> None:
    inject_router(
        lambda request: httpx.Response(200, json=_tavily_payload(4)),
        vault=_vault(tavily="tvly-key"),
    )

    ok = await api_client.post("/api/v1/search/test", json={"source_id": "tavily"})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["source_id"] == "tavily"
    assert body["ok"] is True
    assert body["status_code"] == 200
    assert body["result_count"] == 3
    assert body["latency_ms"] >= 0
    assert body["had_key"] is True

    missing = await api_client.post("/api/v1/search/test", json={"source_id": "exa"})
    assert missing.status_code == 200
    assert missing.json()["ok"] is False
    assert missing.json()["error_code"] == "MISSING_KEY"
    assert missing.json()["had_key"] is False

    unknown = await api_client.post("/api/v1/search/test", json={"source_id": "nope"})
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "SEARCH_SOURCE_NOT_FOUND"


async def test_priority_config_reorders_chain_and_disables_source(
    api_client: httpx.AsyncClient, inject_router
) -> None:
    fixture = DDG_FIXTURE.read_text(encoding="utf-8")
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "api.tavily.com":
            return httpx.Response(200, json=_tavily_payload(1))
        return httpx.Response(200, text=fixture, headers={"content-type": "text/html"})

    inject_router(
        handler,
        vault=_vault(tavily="t"),
        priority=["builtin", "tavily"],
        enabled={"tavily": False},
    )

    sources = (await api_client.get("/api/v1/search/sources")).json()
    assert [item["id"] for item in sources["sources"]][:2] == ["builtin", "tavily"]
    assert next(item for item in sources["sources"] if item["id"] == "tavily")["reason"] == "DISABLED"

    response = await api_client.post("/api/v1/search", json={"query": "rust"})
    assert response.status_code == 200
    assert response.json()["source"] == "builtin"
    assert hosts == ["html.duckduckgo.com"]


def test_default_source_order_matches_decision_d6() -> None:
    assert [source.id for source in default_sources()] == [
        "tavily",
        "brave",
        "exa",
        "firecrawl",
        "builtin",
    ]
    # 只有 Builtin 不需要 Key（零配置兜底的硬约束）。
    assert [source.id for source in default_sources() if not source.requires_key] == ["builtin"]


async def test_fetch_endpoint_returns_clean_truncated_markdown(
    api_client: httpx.AsyncClient, inject_router
) -> None:
    inject_router(
        lambda request: httpx.Response(200, text=ARTICLE_HTML, headers={"content-type": "text/html"})
    )

    response = await api_client.post(
        "/api/v1/search/fetch",
        json={"url": "https://example.com/a", "max_chars": 600},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["truncated"] is True
    assert body["chars"] <= 600
    assert body["bytes_fetched"] == len(ARTICLE_HTML.encode("utf-8"))
    assert "SCRIPT_SECRET" not in body["content"]
    assert "NAV_SHOULD_NOT_APPEAR" not in body["content"]
