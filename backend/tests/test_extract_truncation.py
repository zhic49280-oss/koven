"""web_extract 头尾截断的定向测试（09 §3 路由层收口点）。

只覆盖 ``WebSearchRouter.extract_urls`` 的 ``_finish_extract``：

1. 长页面：保留头尾各一半，中间插入「中间省略 N 字符」，长度严格 ≤ char_limit；
2. 刚好超 1 字符：判定基于裁剪前真实字数，``char_count`` 保留原长；
3. 短页面：不超预算时原样返回、不落盘、不插标记；
4. 自定义 char_limit：不同预算都严格生效；
5. 低于最小预算：夹紧到 ``MIN_EXTRACT_CHARS`` 而不是报错；
6. ``full_text_path`` 始终落盘完整正文。

全部使用 ``httpx.MockTransport``，不访问网络；落盘目录用 pytest ``tmp_path``。
"""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest

from dev_swarm.integrations.web_search import (
    MIN_EXTRACT_CHARS,
    ExtractItem,
    WebSearchRouter,
)

#: 与路由层标记文案保持一致：单独一行、全角括号。
_MARKER_RE = re.compile(r"\n\n（中间省略 (\d+) 字符）\n\n")


def _long_article() -> str:
    """构造一篇头尾都有独特标记、中间足够长的“文章”。"""

    return (
        "HEAD_MARKER：这是导航/面包屑之后的正文开头。\n"
        + "甲" * 1200
        + "MIDDLE_SHOULD_DISAPPEAR" * 40
        + "乙" * 1200
        + "\nTAIL_MARKER：这是文末的结论与引用，必须保留。"
    )


async def _extract(payload: str, char_limit: int, cache_dir: Path) -> ExtractItem:
    """让 local 档抓取固定正文，返回单个 URL 的提取项。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=payload,
            headers={"content-type": "text/plain; charset=utf-8"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        router = WebSearchRouter(client=client, extract_engine="local", cache_dir=cache_dir)
        items = await router.extract_urls(["https://example.com/article"], char_limit)
    assert len(items) == 1
    return items[0]


async def test_long_page_keeps_head_and_tail(tmp_path: Path) -> None:
    full = _long_article()
    limit = 900

    item = await _extract(full, limit, tmp_path)

    assert item.ok is True
    assert item.truncated is True
    assert item.char_count == len(full)
    assert item.chars == len(item.content)
    assert len(item.content) <= limit

    match = _MARKER_RE.search(item.content)
    assert match is not None, item.content[:80]
    omitted = int(match.group(1))
    head = item.content[: match.start()]
    tail = item.content[match.end() :]

    # 开头和结尾的证据都还在，只有中间被省略。
    assert head.startswith("HEAD_MARKER")
    assert "TAIL_MARKER" in tail
    assert full.endswith(tail)
    assert "MIDDLE_SHOULD_DISAPPEAR" not in item.content
    # 头尾各一半（奇数预算时尾部多 1 个字符）。
    assert abs(len(head) - len(tail)) <= 1
    # N 是裁剪前正文里真正没进入结果的字符数。
    assert omitted == len(full) - len(head) - len(tail)
    assert omitted > 0

    # full_text_path 行为不变：仍落盘完整原文。
    path = Path(item.full_text_path)
    assert path.is_file()
    assert path.read_text(encoding="utf-8") == full


async def test_budget_boundary_exact_and_one_over(tmp_path: Path) -> None:
    exact = "A" * 600
    kept = await _extract(exact, 600, tmp_path / "exact")
    assert kept.truncated is False
    assert kept.content == exact
    assert kept.char_count == 600
    assert kept.chars == 600
    assert kept.full_text_path == ""

    one_over = "A" * 600 + "Z"
    item = await _extract(one_over, 600, tmp_path / "one-over")
    assert item.truncated is True
    assert item.char_count == 601
    assert item.chars == len(item.content)
    assert len(item.content) <= 600
    assert item.content.startswith("A")
    assert item.content.endswith("Z")
    match = _MARKER_RE.search(item.content)
    assert match is not None
    assert int(match.group(1)) > 0


async def test_short_page_returned_verbatim(tmp_path: Path) -> None:
    full = "短页面正文：" + "内容" * 40

    item = await _extract(full, 600, tmp_path)

    assert item.truncated is False
    assert item.content == full
    assert item.char_count == len(full) == item.chars
    assert item.full_text_path == ""
    assert _MARKER_RE.search(item.content) is None


@pytest.mark.parametrize("limit", [500, 1500])
async def test_custom_limit_is_honored(tmp_path: Path, limit: int) -> None:
    full = _long_article()

    item = await _extract(full, limit, tmp_path / str(limit))

    assert item.truncated is True
    assert item.char_count == len(full)
    assert len(item.content) <= limit
    assert _MARKER_RE.search(item.content) is not None
    assert item.content.startswith("HEAD_MARKER")
    assert "TAIL_MARKER" in item.content


async def test_budget_below_minimum_is_clamped_not_raised(tmp_path: Path) -> None:
    full = _long_article()

    item = await _extract(full, 10, tmp_path)

    # 低于最小预算时夹紧到 MIN_EXTRACT_CHARS，不抛 ValueError。
    assert item.ok is True
    assert item.truncated is True
    assert item.char_count == len(full)
    assert len(item.content) <= MIN_EXTRACT_CHARS
    assert len(item.content) > 10
    assert _MARKER_RE.search(item.content) is not None
