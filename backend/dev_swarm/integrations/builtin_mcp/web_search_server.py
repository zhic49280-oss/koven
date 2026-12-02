"""内置 Web 搜索 MCP Server（纯标准库，免 Key）。

对应精选目录条目 ``web-search``：不依赖任何账号或第三方包，干净 Windows 沙箱也能
一键安装（安装探测只做 ``initialize`` + ``tools/list``，不需要联网）。

``web_search`` 工具真实请求 DuckDuckGo HTML 端点并解析结果；网络不可达时返回
``isError=true`` 与真实错误，不伪造搜索结果。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from html import unescape
from typing import Any
from urllib.parse import parse_qs, quote_plus, urlparse
from urllib.request import Request, urlopen

from ._stdio import ToolSpec, serve

__all__ = ["build_tools", "main", "search_duckduckgo"]

VERSION = "0.1.0"
_MAX_RESULTS = 10

_RESULT_RE = re.compile(
    r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_SNIPPET_RE = re.compile(
    r'<a[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", unescape(_TAG_RE.sub(" ", text))).strip()


def _target_url(href: str) -> str:
    value = unescape(href)
    if value.startswith("//"):
        value = "https:" + value
    parsed = urlparse(value)
    if parsed.netloc.endswith("duckduckgo.com"):
        query = parse_qs(parsed.query)
        target = query.get("uddg")
        if target:
            return target[0]
    return value


def search_duckduckgo(query: str, max_results: int = 5, timeout_s: float = 10.0) -> list[dict[str, str]]:
    """真实抓取 DuckDuckGo HTML 结果；失败抛异常由调用方转成工具错误。"""
    limit = max(1, min(int(max_results or 5), _MAX_RESULTS))
    request = Request(
        f"https://html.duckduckgo.com/html/?q={quote_plus(query)}",
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) DevSwarmDesktop/0.1",
            "Accept-Language": "zh-CN,zh;q=0.8,en;q=0.6",
        },
    )
    with urlopen(request, timeout=timeout_s) as response:  # noqa: S310 - https 常量地址
        html = response.read().decode("utf-8", "replace")
    snippets = [_plain(item) for item in _SNIPPET_RE.findall(html)]
    results: list[dict[str, str]] = []
    for index, (href, title) in enumerate(_RESULT_RE.findall(html)):
        url = _target_url(href)
        if not url.startswith(("http://", "https://")):
            continue
        results.append(
            {
                "title": _plain(title),
                "url": url,
                "snippet": snippets[index] if index < len(snippets) else "",
            }
        )
        if len(results) >= limit:
            break
    return results


def _web_search(arguments: Mapping[str, Any]) -> tuple[str, bool]:
    query = str(arguments.get("query") or "").strip()
    if not query:
        return "query is required", True
    try:
        results = search_duckduckgo(query, int(arguments.get("max_results") or 5))
    except Exception as exc:  # noqa: BLE001 - 网络失败必须如实回给模型
        return f"{type(exc).__name__}: {exc}", True
    if not results:
        return "No results parsed from the search page.", False
    return json.dumps({"query": query, "results": results}, ensure_ascii=False), False


def _server_info(_arguments: Mapping[str, Any]) -> tuple[str, bool]:
    return "dev-swarm builtin web-search (DuckDuckGo HTML, zero-dependency)", False


def build_tools() -> list[ToolSpec]:
    return [
        ToolSpec(
            "web_search",
            "Search the web via DuckDuckGo and return titles, URLs and snippets",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": _MAX_RESULTS},
                },
                "required": ["query"],
            },
            _web_search,
        ),
        ToolSpec(
            "server_info",
            "Describe this builtin web search MCP server",
            {"type": "object", "properties": {}},
            _server_info,
        ),
    ]


def main() -> int:
    return serve("dev-swarm-web-search", VERSION, build_tools())


if __name__ == "__main__":
    raise SystemExit(main())
