"""P3-06b 验收：联网工具 + 记忆/交卡工具（真实 DB、MockTransport，不真联网）。

覆盖：

1. ``web_search`` 主源超时 → 备用源命中，``degraded``/``attempts``/结构字段完整；
2. 全源失败 → 结构化错误（不抛异常）且失败码逐源保留；
3. 空关键词 → ``BAD_QUERY`` 且零网络调用；
4. ``max_results`` 夹紧到真实条数；
5. ``web_extract`` 截断：``bytes_fetched`` 是原始响应字节、输出 ≤ ``char_limit``、``truncated=True``，
   且 ``<script>/<nav>`` 等噪音不泄漏；历史入参 ``web_fetch`` 仍走同一实现并归一到新名；
6. 非法 URL / 连接失败 → 结构化错误码；
7. 上游误返回原始 HTML 时工具层硬拒（``HTML_NOT_EXTRACTED``）；
8. ``devswarm_pin_memory`` 写库、``mem-*`` id、``activity_kind=thinking``；
9. 同会话同标题二次调用 → 库中仍只有 1 行（幂等）；
10. 非法 category（含 ``evidence_ledger``）→ ``BAD_CATEGORY``；
11. ``devswarm_submit_card_result`` 写 ``kind='handoff'`` 看板行 + 卡片置 ``done``；
12. ``blocked`` 同步写 ``blocked_reason``；
13. 缺 ``card_id`` 且无 ``to_roles`` → ``MISSING_ROUTING``，不产生无主消息；
14. 只有 ``to_roles`` 时也能路由（``thread_id='session'``）；
15. 非法 status → ``BAD_STATUS``；缺 db → ``DB_UNAVAILABLE``。

数据根只写仓库内 ``.tmp/web-swarm-home``。
"""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from dev_swarm import schemas
from dev_swarm.core.db import SwarmDB
from dev_swarm.integrations.web_search import WebSearchRouter
from dev_swarm.providers.vault import MemoryVault
from dev_swarm.roles.registry import TOOL_TOOLSET, WEB_TOOLSET_TOOLS
from dev_swarm.storage.paths import AppPaths
from dev_swarm.tools import swarm_tools, web_tools
from dev_swarm.tools.base import (
    TOOL_ACTIVITY,
    ComposedExecutor,
    ToolContext,
    ToolError,
    activity_kind_for,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
HOME = REPO_ROOT / ".tmp" / "web-swarm-home"


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    shutil.rmtree(HOME, ignore_errors=True)
    HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(HOME))
    database = SwarmDB(AppPaths().db_path)
    try:
        yield database
    finally:
        database.close()
        shutil.rmtree(HOME, ignore_errors=True)


@pytest.fixture()
def session(db: SwarmDB) -> str:
    project = db.create_project(name="p3-06b", root_path=str(HOME / "repo"))
    created = db.create_session(project_id=project["id"], title="web/swarm tools")
    return str(created["id"])


@pytest.fixture()
def card(db: SwarmDB, session: str) -> dict[str, Any]:
    run = db.create_run(session_id=session, title="r", goal="g")
    return db.create_card(
        session_id=session,
        run_id=run["id"],
        role="backend",
        title="实现 web 工具",
        goal="web_search/web_fetch",
        status="developing",
    )


def _ctx(
    db: SwarmDB | None = None,
    session_id: str = "sess-web",
    *,
    card_id: str = "",
    role: str = "backend",
    router: Any = None,
) -> ToolContext:
    extras: dict[str, Any] = {}
    if db is not None:
        extras["db"] = db
    if router is not None:
        extras["web_search_router"] = router
    return ToolContext(
        session_id=session_id,
        worktree_path=str(HOME / "repo"),
        card_id=card_id,
        role=role,
        extras=extras,
    )


def _vault(**keys: str) -> MemoryVault:
    vault = MemoryVault()
    for source_id, value in keys.items():
        vault.set(f"cred:search:{source_id}", value)
    return vault


def _brave_payload(count: int = 5) -> dict[str, Any]:
    return {
        "web": {
            "results": [
                {
                    "title": f"brave result {i}",
                    "url": f"https://brave.example/{i}",
                    "description": f"brave description {i}",
                }
                for i in range(count)
            ]
        }
    }


ARTICLE_BODY = "\n".join(
    f"<p>Paragraph {i}: Tokio is an asynchronous runtime for Rust. It provides a scheduler, "
    "an I/O driver, timers and synchronization primitives for building reliable services.</p>"
    for i in range(30)
)
ARTICLE_HTML = f"""<!doctype html>
<html><head><title>P3-06b Fixture Article</title>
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


class StubRouter:
    """只用于验证工具层包装逻辑的假路由（不触网）。"""

    def __init__(self, *, page: Any = None, search_error: Exception | None = None) -> None:
        self.page = page
        self.search_error = search_error
        self.search_calls: list[tuple[str, int]] = []
        self.fetch_calls: list[tuple[str, int]] = []

    async def search_detailed(self, query: str, max_results: int = 8):
        self.search_calls.append((query, max_results))
        if self.search_error is not None:
            raise self.search_error
        raise AssertionError("这个用例不应执行搜索")

    async def fetch_url(self, url: str, *, format: str = "markdown", max_chars: int = 20_000):
        self.fetch_calls.append((url, max_chars))
        return self.page


# ---------------------------------------------------------------------------
# web_search
# ---------------------------------------------------------------------------


async def test_web_search_wraps_degraded_chain_with_structured_fields() -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "api.tavily.com":
            raise httpx.ReadTimeout("tavily timed out", request=request)
        assert request.url.host == "api.search.brave.com"
        return httpx.Response(200, json=_brave_payload())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        router = WebSearchRouter(
            vault=_vault(tavily="tvly-test", brave="brave-test"), client=client
        )
        result = await web_tools.execute(
            _ctx(router=router),
            "web_search",
            {"query": "rust async runtime", "max_results": 3},
        )

    assert result.ok is True, result.content
    assert result.error_code == ""
    assert result.activity_kind == "searching"
    assert hosts == ["api.tavily.com", "api.search.brave.com"]
    meta = result.meta
    assert meta["degraded"] is True
    assert meta["attempts"] == ["tavily", "brave"]
    assert meta["source"] == "brave"
    assert meta["result_count"] == 3
    assert [item["title"] for item in meta["results"]] == [
        "brave result 0",
        "brave result 1",
        "brave result 2",
    ]
    first = meta["results"][0]
    assert set(first) == {"title", "url", "snippet", "source"}
    assert first["url"] == "https://brave.example/0"
    assert first["snippet"] == "brave description 0"
    assert first["source"] == "brave"
    assert [item["code"] for item in meta["failures"]] == ["TIMEOUT"]
    assert "degraded=true" in result.content
    assert "attempts=tavily→brave" in result.content


async def test_web_search_all_sources_fail_is_structured_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="upstream down")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        router = WebSearchRouter(
            vault=_vault(tavily="t", brave="b", exa="e", firecrawl="f"), client=client
        )
        result = await web_tools.execute(
            _ctx(router=router), "web_search", {"query": "anything"}
        )

    assert result.ok is False
    assert result.error_code == "WEB_SEARCH_FAILED"
    assert result.content.startswith("[WEB_SEARCH_FAILED]")
    assert "tavily=UPSTREAM_5XX" in result.content
    meta = result.meta
    assert meta["result_count"] == 0
    assert meta["results"] == []
    assert meta["attempts"] == ["tavily", "brave", "exa", "firecrawl", "builtin"]
    assert {item["code"] for item in meta["failures"]} == {"UPSTREAM_5XX"}
    assert result.activity_kind == "searching"


async def test_web_search_empty_query_never_calls_network() -> None:
    stub = StubRouter()
    result = await web_tools.execute(_ctx(router=stub), "web_search", {"query": "   "})

    assert result.ok is False
    assert result.error_code == "BAD_QUERY"
    assert stub.search_calls == []


async def test_web_search_respects_max_results() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_brave_payload())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        router = WebSearchRouter(vault=_vault(brave="b"), client=client)
        result = await web_tools.execute(
            _ctx(router=router), "web_search", {"query": "tokio", "max_results": 2}
        )

    assert result.ok is True
    assert result.meta["max_results"] == 2
    assert len(result.meta["results"]) == 2


# ---------------------------------------------------------------------------
# web_extract（web_fetch 仅为历史入参别名）
# ---------------------------------------------------------------------------


def test_web_fetch_is_only_an_input_alias() -> None:
    """web_fetch 不再属于任何注册表；只有 execute 的分派层接受这个入参。"""

    assert "web_fetch" not in TOOL_ACTIVITY
    assert "web_fetch" not in schemas.ACTIVITY_KIND_BY_TOOL
    assert "web_fetch" not in schemas.ATOMIC_TOOL_NAMES
    assert "web_fetch" not in WEB_TOOLSET_TOOLS
    assert "web_fetch" not in TOOL_TOOLSET
    assert all(spec.name != "web_fetch" for spec in web_tools.SPECS)

    with pytest.raises(ToolError) as excinfo:
        activity_kind_for("web_fetch")
    assert excinfo.value.code == "TOOL_ACTIVITY_UNKNOWN"


async def test_composed_executor_does_not_expose_web_fetch_alias() -> None:
    """模型侧经 ComposedExecutor 调用旧名必须 TOOL_NOT_FOUND（不是新工具）。"""

    executor = ComposedExecutor([web_tools])
    result = await executor.execute(_ctx(), "web_fetch", {"url": "https://example.com"})

    assert result.ok is False
    assert result.error_code == "TOOL_NOT_FOUND"


async def test_web_fetch_alias_truncates_and_never_leaks_html() -> None:
    seen: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = ARTICLE_HTML.encode("utf-8")
        seen.append(len(payload))
        return httpx.Response(
            200,
            content=payload,
            headers={"content-type": "text/html; charset=utf-8"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        router = WebSearchRouter(client=client)
        result = await web_tools.execute(
            _ctx(router=router),
            "web_fetch",
            {"url": "https://example.com/article", "max_chars": 700},
        )

    assert result.ok is True, result.content
    assert result.tool_name == "web_extract"  # 历史入参别名也归一到注册名
    assert result.activity_kind == "searching"
    assert seen == [len(ARTICLE_HTML.encode("utf-8"))]
    meta = result.meta
    assert meta["bytes_fetched"] == len(ARTICLE_HTML.encode("utf-8"))
    assert meta["bytes_fetched"] > 4_000
    assert meta["truncated"] is True
    assert meta["chars"] <= 700
    assert meta["max_chars"] == 700
    assert "Tokio is an asynchronous runtime for Rust" in result.content
    for marker in ("<!doctype", "<html", "<script", "SCRIPT_SECRET", "NAV_SHOULD_NOT_APPEAR"):
        assert marker not in result.content.lower()
    assert len(result.content) < meta["bytes_fetched"]


async def test_web_fetch_alias_invalid_url_is_structured_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("非法 URL 不应发起网络请求")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        router = WebSearchRouter(client=client)
        result = await web_tools.execute(
            _ctx(router=router), "web_fetch", {"url": "file:///C:/Windows/win.ini"}
        )

    assert result.ok is False
    assert result.tool_name == "web_extract"
    assert result.error_code == "INVALID_URL"
    assert result.meta["truncated"] is False


async def test_web_fetch_alias_network_failure_is_structured_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        router = WebSearchRouter(client=client)
        result = await web_tools.execute(
            _ctx(router=router), "web_fetch", {"url": "https://example.com/down"}
        )

    assert result.ok is False
    assert result.error_code == "NETWORK_ERROR"
    assert "ConnectError" in result.content
    assert result.meta["bytes_fetched"] == 0


async def test_web_fetch_alias_rejects_raw_html_payload() -> None:
    page = SimpleNamespace(
        ok=True,
        content="<html><body>RAW_SECRET</body></html>",
        error_code="",
        message="",
        final_url="https://example.com/raw",
        status_code=200,
        content_type="text/html",
        bytes_fetched=41,
        chars=41,
        truncated=False,
        engine="raw",
        title="",
    )
    result = await web_tools.execute(
        _ctx(router=StubRouter(page=page)),
        "web_fetch",
        {"url": "https://example.com/raw"},
    )

    assert result.ok is False
    assert result.error_code == "HTML_NOT_EXTRACTED"
    assert "RAW_SECRET" not in result.content


# ---------------------------------------------------------------------------
# devswarm_pin_memory
# ---------------------------------------------------------------------------


async def test_pin_memory_writes_row_with_mem_id(db: SwarmDB, session: str) -> None:
    result = await swarm_tools.execute(
        _ctx(db, session),
        "devswarm_pin_memory",
        {
            "category": "decision",
            "title": "SQLite 使用 WAL",
            "content": "所有会话写库走单写者队列，WAL 模式已在 P2-01 验收。",
        },
    )

    assert result.ok is True, result.content
    assert result.activity_kind == "thinking"
    memory_id = result.meta["id"]
    assert memory_id.startswith("mem-")
    assert result.meta["created"] is True
    assert memory_id in result.content
    rows = db.list_memory(session, category="decision")
    assert len(rows) == 1
    assert rows[0]["id"] == memory_id
    assert rows[0]["title"] == "SQLite 使用 WAL"
    assert rows[0]["source_role"] == "backend"


async def test_pin_memory_same_title_is_idempotent(db: SwarmDB, session: str) -> None:
    ctx = _ctx(db, session)
    args = {
        "category": "pinned_fact",
        "title": "tools/base.py 提供 ComposedExecutor",
        "content": "组合执行器按 SPECS 分发，工具名重复会 ValueError。",
    }
    first = await swarm_tools.execute(ctx, "devswarm_pin_memory", args)
    second = await swarm_tools.execute(ctx, "devswarm_pin_memory", args)

    assert first.ok and second.ok
    assert first.meta["id"] == second.meta["id"]
    assert first.meta["created"] is True
    assert second.meta["created"] is False
    assert second.meta["deduped"] is True
    assert "未重复写入" in second.content
    assert len(db.list_memory(session)) == 1


async def test_pin_memory_rejects_system_only_category(db: SwarmDB, session: str) -> None:
    result = await swarm_tools.execute(
        _ctx(db, session),
        "devswarm_pin_memory",
        {"category": "evidence_ledger", "title": "伪造台账", "content": "不应写入"},
    )

    assert result.ok is False
    assert result.error_code == "BAD_CATEGORY"
    assert result.activity_kind == "thinking"
    assert db.list_memory(session) == []


# ---------------------------------------------------------------------------
# devswarm_submit_card_result
# ---------------------------------------------------------------------------


async def test_submit_card_result_posts_handoff_and_marks_done(
    db: SwarmDB, session: str, card: dict[str, Any]
) -> None:
    summary = "实现 4 个工具 + 16 条测试；pytest tests/test_web_swarm_tools.py 全绿。"
    result = await swarm_tools.execute(
        _ctx(db, session, card_id=card["id"]),
        "devswarm_submit_card_result",
        {
            "summary": summary,
            "status": "done",
            "evidence_ids": ["ev-aaa111", "ev-bbb222"],
        },
    )

    assert result.ok is True, result.content
    assert result.activity_kind == "thinking"
    assert result.meta["card_id"] == card["id"]
    assert result.meta["thread_id"] == card["id"]
    assert result.meta["status"] == "done"
    assert result.meta["previous_status"] == "developing"
    assert result.meta["card_status"] == "done"
    assert result.meta["evidence_ids"] == ["ev-aaa111", "ev-bbb222"]

    messages = db.list_messages(session, thread_id=card["id"])
    assert len(messages) == 1
    message = messages[0]
    assert message["seq"] == result.meta["board_seq"]
    assert message["kind"] == "handoff"
    assert message["author"] == "backend"
    assert message["card_id"] == card["id"]
    assert message["thread_id"] == card["id"]
    assert message["to_roles"] == []
    assert message["evidence_refs"] == ["ev-aaa111", "ev-bbb222"]
    assert message["meta"]["mode"] == "card_result"
    assert message["meta"]["result_status"] == "done"
    assert summary in message["body"]

    stored = db.get_card(session, card["id"])
    assert stored is not None
    assert stored["status"] == "done"
    assert stored["summary"] == summary
    assert stored["blocked_reason"] == ""


async def test_submit_card_result_blocked_records_reason(
    db: SwarmDB, session: str, card: dict[str, Any]
) -> None:
    summary = "缺少 DPAPI 权限，无法读取搜索 Key；已保底用 builtin 但无法验收付费源。"
    result = await swarm_tools.execute(
        _ctx(db, session, card_id=card["id"]),
        "devswarm_submit_card_result",
        {"summary": summary, "status": "blocked"},
    )

    assert result.ok is True
    assert result.meta["card_status"] == "blocked"
    stored = db.get_card(session, card["id"])
    assert stored is not None
    assert stored["status"] == "blocked"
    assert stored["blocked_reason"] == summary
    messages = db.list_messages(session, thread_id=card["id"])
    assert len(messages) == 1
    assert messages[0]["kind"] == "handoff"
    assert messages[0]["evidence_refs"] == []
    assert summary in messages[0]["body"]


async def test_submit_card_result_without_routing_is_rejected(
    db: SwarmDB, session: str, card: dict[str, Any]
) -> None:
    result = await swarm_tools.execute(
        _ctx(db, session, card_id=""),
        "devswarm_submit_card_result",
        {"summary": "没有卡片的调用", "status": "done"},
    )

    assert result.ok is False
    assert result.error_code == "MISSING_ROUTING"
    assert db.list_messages(session) == []
    assert db.get_card(session, card["id"])["status"] == "developing"


async def test_submit_card_result_can_route_by_to_roles(db: SwarmDB, session: str) -> None:
    result = await swarm_tools.execute(
        _ctx(db, session, card_id=""),
        "devswarm_submit_card_result",
        {"summary": "会话级汇报", "status": "done", "to_roles": ["architect"]},
    )

    assert result.ok is True
    assert result.meta["thread_id"] == ""
    messages = db.list_messages(session, thread_id="session")
    assert len(messages) == 1
    assert messages[0]["to_roles"] == ["architect"]
    assert messages[0]["card_id"] == ""


async def test_submit_card_result_rejects_bad_status(
    db: SwarmDB, session: str, card: dict[str, Any]
) -> None:
    result = await swarm_tools.execute(
        _ctx(db, session, card_id=card["id"]),
        "devswarm_submit_card_result",
        {"summary": "想直接进 review", "status": "review"},
    )

    assert result.ok is False
    assert result.error_code == "BAD_STATUS"
    assert db.list_messages(session) == []
    assert db.get_card(session, card["id"])["status"] == "developing"


async def test_pin_memory_without_db_is_structured_error(session: str) -> None:
    result = await swarm_tools.execute(
        _ctx(None, session),
        "devswarm_pin_memory",
        {"category": "decision", "title": "x", "content": "y"},
    )

    assert result.ok is False
    assert result.error_code == "DB_UNAVAILABLE"


# ---------------------------------------------------------------------------
# 组合执行器（P3-07 之前的接缝自检）
# ---------------------------------------------------------------------------


async def test_composed_executor_routes_both_modules(db: SwarmDB, session: str) -> None:
    executor = ComposedExecutor([web_tools, swarm_tools])
    names = [spec.name for spec in executor.specs]
    assert names == [
        "web_search",
        "web_extract",
        "devswarm_pin_memory",
        "devswarm_submit_card_result",
        "devswarm_delegate",
        # P3-06c：7 个总控编排工具
        "devswarm_init_run",
        "devswarm_lock_contract",
        "devswarm_dispatch_wave",
        "devswarm_advance",
        "devswarm_card_update",
        "devswarm_post_message",
        "devswarm_status",
    ]
    assert all(spec.roles == () for spec in executor.specs)
    assert {spec.activity_kind for spec in executor.specs} == {"searching", "thinking"}

    result = await executor.execute(
        _ctx(db, session, router=StubRouter(search_error=RuntimeError("boom"))),
        "web_search",
        {"query": "x"},
    )
    assert result.ok is False
    assert result.error_code == "WEB_SEARCH_FAILED"
    assert executor.allowed_for("verifier")  # roles=() 表示全员可用
