"""内置零依赖 ``web-search`` MCP Server（P5-03 精选目录第 4 条）。

为什么内置而不是 ``npx``/``uvx`` 拉第三方包：

* 精选目录里的 ``playwright`` / ``computer-use`` 依赖 npm/uv 与网络；干净 Windows
  沙箱首次启动往往没有 Node，也没有代理，只剩「随包携带」这一条路能保证
  ``initialize + tools/list`` 100% 成功；
* 复用本仓库既有的 :class:`dev_swarm.integrations.web_search.WebSearchRouter`
  （DuckDuckGo 内置源 + 可选 Brave/Tavily/Exa/Firecrawl 凭据），**不新增依赖**，
  也不会把模型 Key 或搜索 Key 塞进 MCP 配置——凭据仍走 DPAPI 保险库。

运行：``python -m dev_swarm.integrations.builtin_mcp.web_search_server``
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any

from ..web_search import DEFAULT_MAX_RESULTS, WebSearchRouter
from ._stdio import ToolSpec, serve

__all__ = ["build_tools", "main"]

VERSION = "0.1.0"
MAX_RESULTS_LIMIT = 20


def _router() -> WebSearchRouter:
    """每次调用新建路由：避免把云端 Key 或连接状态常驻进这个短命子进程。"""
    return WebSearchRouter.from_config()


def _web_search(arguments: Mapping[str, Any]) -> tuple[str, bool]:
    query = str(arguments.get("query") or "").strip()
    if not query:
        return "query 不能为空", True
    try:
        limit = int(arguments.get("max_results") or DEFAULT_MAX_RESULTS)
    except (TypeError, ValueError):
        limit = DEFAULT_MAX_RESULTS
    limit = max(1, min(limit, MAX_RESULTS_LIMIT))
    try:
        outcome = asyncio.run(_router().search_detailed(query, limit))
    except Exception as exc:  # noqa: BLE001 - 未配置来源时也必须给出可执行指引
        return (
            "搜索源未配置。请到 设置 → 工具与密钥 填入 Firecrawl / Tavily / Brave / Exa 任一 Key 后重试。"
            f"（底层错误：{type(exc).__name__}: {exc}）"
        ), True

    payload = {
        "query": outcome.query,
        "results": [result.to_dict() for result in outcome.results],
        "failures": [
            {"source": failure.source, "code": failure.code, "message": failure.message}
            for failure in outcome.failures
        ],
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if not outcome.results and not outcome.failures:
        return "搜索源未配置。请到 设置 → 工具与密钥 填入 Firecrawl / Tavily / Brave / Exa 任一 Key 后重试。", True
    return text, not outcome.results and bool(outcome.failures)


def _fetch_url(arguments: Mapping[str, Any]) -> tuple[str, bool]:
    url = str(arguments.get("url") or "").strip()
    if not url:
        return "url 不能为空", True
    fmt = str(arguments.get("format") or "markdown")
    if fmt not in ("markdown", "text"):
        return "format 只支持 'markdown' 或 'text'", True
    result = asyncio.run(_router().fetch_url(url, format=fmt))
    payload = {
        "url": result.url,
        "ok": result.ok,
        "format": result.format,
        "truncated": result.truncated,
        "content": result.content,
        "error_code": result.error_code,
        "message": result.message,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2), not result.ok


def build_tools() -> list[ToolSpec]:
    """内置工具集：搜索 + 正文抓取（与 REST ``/api/v1/search`` 同一套实现）。"""
    return [
        ToolSpec(
            "web_search",
            "Search the web (DuckDuckGo builtin, optional Brave/Tavily/Exa/Firecrawl credentials)",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词"},
                    "max_results": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_RESULTS_LIMIT,
                        "default": DEFAULT_MAX_RESULTS,
                    },
                },
                "required": ["query"],
            },
            _web_search,
        ),
        ToolSpec(
            "fetch_url",
            "Fetch a URL and extract readable text/markdown (stdlib extractor, trafilatura when installed)",
            {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "http/https 绝对 URL"},
                    "format": {"type": "string", "enum": ["markdown", "text"]},
                },
                "required": ["url"],
            },
            _fetch_url,
        ),
    ]


def main() -> int:
    return serve("dev-swarm-web-search", VERSION, build_tools())


if __name__ == "__main__":
    raise SystemExit(main())
