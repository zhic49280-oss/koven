"""``web.extract.char_limit`` 接线测试（Hermes 对照判决 #1）。

覆盖四件事：

1. ``storage.runtime_settings.extract_char_limit``：默认 15000、按配置取值、
   越界夹到 2000..500000、类型非法回落 15000（不是抛异常）；
2. ``web_extract`` 没传 ``char_limit`` 时用配置值，显式入参仍然优先；
3. 工具返回的 ``meta.char_limit`` / ``meta.char_limit_source`` 是**实际生效**的
   预算与来源（改完 config.yaml 能一眼看出算没算）；
4. 路由层 ``default_extract_chars`` / ``fetch_url`` 也走同一口径（直接调用
   ``WebSearchRouter`` 的调用方不会被漏掉）。
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest

from koven.integrations.web_search import (
    DEFAULT_EXTRACT_CHARS,
    WebSearchRouter,
    default_extract_chars,
)
from koven.storage.runtime_settings import (
    DEFAULT_EXTRACT_CHAR_LIMIT,
    MAX_EXTRACT_CHAR_LIMIT,
    MIN_EXTRACT_CHAR_LIMIT,
    extract_char_limit,
)
from koven.tools import web_tools
from koven.tools.base import ToolContext


def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, config: str = "") -> Path:
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    if config:
        (home / "config.yaml").write_text(config, encoding="utf-8")
    monkeypatch.setenv("KOVEN_HOME", str(home))
    return home


def _mapping(limit: Any) -> dict[str, Any]:
    return {"web": {"extract": {"char_limit": limit}}}


class _CapturingRouter:
    """记录工具层传下来的预算，返回一条成功的提取结果。"""

    def __init__(self) -> None:
        self.limits: list[int] = []

    async def extract_urls(self, urls: list[str], char_limit: int, fmt: str) -> list[dict[str, Any]]:
        self.limits.append(int(char_limit))
        return [
            {
                "url": urls[0],
                "final_url": urls[0],
                "ok": True,
                "engine": "local",
                "chars": 11,
                "char_count": 11,
                "truncated": False,
                "full_text_path": "",
                "error_code": "",
                "message": "",
                "title": "Example",
                "content": "hello world",
                "format": fmt,
                "status_code": 200,
                "bytes_fetched": 11,
            }
        ]


def _ctx(router: Any) -> ToolContext:
    return ToolContext(
        session_id="sess-budget",
        worktree_path=".",
        role="backend",
        extras={"web_search_router": router},
    )


def _run_extract(router: Any, args: dict[str, Any]):
    return asyncio.run(web_tools.execute(_ctx(router), "web_extract", args))


# ---------------------------------------------------------------------------
# 1) 解析层：默认值 / 配置值 / 夹紧 / 非法值
# ---------------------------------------------------------------------------


def test_extract_char_limit_defaults_and_bounds(caplog: pytest.LogCaptureFixture) -> None:
    assert DEFAULT_EXTRACT_CHAR_LIMIT == DEFAULT_EXTRACT_CHARS == 15_000
    assert extract_char_limit(None) == 15_000
    assert extract_char_limit({}) == 15_000

    assert extract_char_limit(_mapping(8_000)) == 8_000
    assert extract_char_limit(_mapping(MAX_EXTRACT_CHAR_LIMIT)) == MAX_EXTRACT_CHAR_LIMIT

    with caplog.at_level(logging.WARNING, logger="koven.storage.runtime_settings"):
        assert extract_char_limit(_mapping(100)) == MIN_EXTRACT_CHAR_LIMIT
        assert extract_char_limit(_mapping(10_000_000)) == MAX_EXTRACT_CHAR_LIMIT
        assert extract_char_limit(_mapping("lots")) == 15_000
    text = caplog.text
    assert "clamped to 2000" in text
    assert "clamped to 500000" in text
    assert "is not an integer" in text


# ---------------------------------------------------------------------------
# 2) 工具层：配置做默认值，显式入参优先
# ---------------------------------------------------------------------------


def test_web_extract_uses_configured_budget_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch, "web:\n  extract:\n    char_limit: 30000\n")
    router = _CapturingRouter()

    result = _run_extract(router, {"urls": ["https://example.test/a"]})

    assert result.ok is True
    assert router.limits == [30_000]
    assert result.meta["char_limit"] == 30_000
    assert result.meta["char_limit_source"] == "config"


def test_web_extract_explicit_argument_beats_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch, "web:\n  extract:\n    char_limit: 30000\n")
    router = _CapturingRouter()

    result = _run_extract(router, {"urls": ["https://example.test/a"], "char_limit": 5000})

    assert router.limits == [5_000]
    assert result.meta["char_limit"] == 5_000
    assert result.meta["char_limit_source"] == "argument"


def test_web_extract_clamps_out_of_range_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # pydantic 允许 100（只挡 <=0），运行时夹到 2000 并 warning。
    _home(tmp_path, monkeypatch, "web:\n  extract:\n    char_limit: 100\n")
    router = _CapturingRouter()

    result = _run_extract(router, {"urls": ["https://example.test/a"]})

    assert router.limits == [MIN_EXTRACT_CHAR_LIMIT]
    assert result.meta["char_limit"] == MIN_EXTRACT_CHAR_LIMIT


def test_web_extract_without_config_uses_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)  # 没有 config.yaml
    router = _CapturingRouter()

    result = _run_extract(router, {"urls": ["https://example.test/a"]})

    assert router.limits == [DEFAULT_EXTRACT_CHARS]
    assert result.meta["char_limit"] == DEFAULT_EXTRACT_CHARS
    assert result.meta["char_limit_source"] == "config"


def test_web_extract_invalid_config_value_falls_back_to_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 非整数值在 pydantic 校验就失败 → load_runtime_config 回落整份默认配置；
    # 用户看到的是 15000 而不是崩溃（warning 由 runtime settings 打）。
    _home(tmp_path, monkeypatch, "web:\n  extract:\n    char_limit: lots\n")
    router = _CapturingRouter()

    result = _run_extract(router, {"urls": ["https://example.test/a"]})

    assert router.limits == [DEFAULT_EXTRACT_CHARS]
    assert result.meta["char_limit"] == DEFAULT_EXTRACT_CHARS


# ---------------------------------------------------------------------------
# 3) 路由层：直接调用方也读配置
# ---------------------------------------------------------------------------


def test_router_default_budget_reads_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch, "web:\n  extract:\n    char_limit: 40000\n")

    assert default_extract_chars() == 40_000

    payload = "甲" * 5_000

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=payload, headers={"content-type": "text/plain; charset=utf-8"})

    async def run() -> Any:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            router = WebSearchRouter(client=client, extract_engine="local", cache_dir=tmp_path / "cache")
            return await router.fetch_url("https://example.test/plain.txt")

    page = asyncio.run(run())
    assert page.ok is True
    assert page.truncated is False  # 5000 < 40000，配置预算大于正文长度
    assert page.chars == 5_000


def test_router_fetch_url_honours_small_config_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch, "web:\n  extract:\n    char_limit: 2000\n")
    payload = "乙" * 5_000

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=payload, headers={"content-type": "text/plain; charset=utf-8"})

    async def run() -> Any:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            router = WebSearchRouter(client=client, extract_engine="local", cache_dir=tmp_path / "cache")
            return await router.fetch_url("https://example.test/plain.txt")

    page = asyncio.run(run())
    assert page.ok is True
    assert page.truncated is True
    assert page.chars <= MIN_EXTRACT_CHAR_LIMIT
