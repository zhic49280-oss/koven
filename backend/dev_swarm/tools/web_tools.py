"""联网工具（05 P3-06 第 9 项，P3-06b）：``web_search`` / ``web_fetch``。

本模块只做「模型侧封装」，真正的网络、降级、正文提取全部复用
:class:`dev_swarm.integrations.web_search.WebSearchRouter`（P3-05 已验收），
不在这里另写一套 HTTP 逻辑：

* ``web_search`` 走 ``search_detailed``（``search`` 只是它的薄包装），因此
  ``degraded`` / ``attempts`` / ``failures`` 能原样交给模型；
* ``web_fetch`` 只返回**提取后的正文**，绝不把原始 HTML 塞回上下文；
  ``max_chars`` 之外的内容被截断并标 ``truncated=True``。

角色权限：两个工具都 ``roles=()``（全员可见）。真正的角色白名单/搜索开关
由 P3-07 ``ToolSandbox`` 与 ``RoleProfile.tool_overrides`` 裁决，本层不重复
实现，避免两处规则漂移（``verifier`` 默认关闭搜索仍由路由层兜底）。

依赖注入：``ToolContext.extras['web_search_router']``（别名 ``search_router``）
优先；未注入时才惰性构造生产路由器（DPAPI + ``config/search.json`` + 零配置
Builtin），因此测试可以塞 ``httpx.MockTransport`` 而不触网。

失败语义：所有可预期失败都返回带稳定 ``error_code`` 的
:class:`ToolExecutionResult`，不把 ``httpx`` / ``AttributeError`` 漏到循环层。
（``tools.base.ToolError.to_result`` 与 ``ToolExecutionResult`` 的字段当前不匹配，
故在模块边界自行转换，见 :func:`_from_tool_error`。）
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping
from typing import Any

from dev_swarm.integrations.web_search import (
    DEFAULT_MAX_CHARS,
    DEFAULT_MAX_RESULTS,
    MAX_CHARS_LIMIT,
    WebSearchRouter,
)
from dev_swarm.runtime.interfaces import ToolExecutionResult
from dev_swarm.tools.base import (
    ToolContext,
    ToolError,
    ToolSpec,
    activity_kind_for,
)

__all__ = ["SPECS", "execute", "get_default_router", "set_default_router"]

_LOGGER = logging.getLogger("dev_swarm.tools.web_tools")

#: 搜索条数上限（与路由层一致）；超出只夹紧不报错。
_MAX_RESULTS_LIMIT = 50
#: 正文最小预算：低于这个值基本等于没给模型任何信息。
_MIN_CHARS = 200

SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="web_search",
        description=(
            "联网搜索网页。返回 title/url/snippet/source 结构化结果，并附带 degraded/"
            "attempts 说明是否发生降级。关键词为空或全部源失败时返回结构化错误。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词（必填）"},
                "max_results": {
                    "type": "integer",
                    "description": "最多返回条数，默认 8，范围 1-50",
                    "minimum": 1,
                    "maximum": _MAX_RESULTS_LIMIT,
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        write=False,
        roles=(),
    ),
    ToolSpec(
        name="web_fetch",
        description=(
            "抓取网页并返回提取后的正文（markdown，已剔除 script/nav/footer 等噪音），"
            "按 max_chars 截断并标记 truncated。绝不返回原始 HTML。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "http/https 绝对 URL"},
                "max_chars": {
                    "type": "integer",
                    "description": f"正文字符预算，默认 {DEFAULT_MAX_CHARS}，范围 {_MIN_CHARS}-{MAX_CHARS_LIMIT}",
                    "minimum": _MIN_CHARS,
                    "maximum": MAX_CHARS_LIMIT,
                },
            },
            "required": ["url"],
            "additionalProperties": False,
        },
        write=False,
        roles=(),
    ),
)

_ROUTER_LOCK = threading.Lock()
_DEFAULT_ROUTER: WebSearchRouter | None = None


# ---------------------------------------------------------------------------
# 路由器解析
# ---------------------------------------------------------------------------


def _build_router() -> WebSearchRouter:
    """生产默认路由器：DPAPI 凭据 + ``config/search.json`` + 零配置 Builtin。"""

    from dev_swarm.providers.vault import create_default_vault
    from dev_swarm.storage.config_store import ConfigStore
    from dev_swarm.storage.paths import AppPaths

    paths = AppPaths()
    try:
        vault = create_default_vault(paths)
    except Exception:  # DPAPI 不可用时不能阻塞零配置 Builtin
        _LOGGER.warning("创建默认凭据库失败，搜索按无 Key 处理", exc_info=True)
        vault = None
    try:
        config = ConfigStore(paths).read("search.json")
    except Exception:  # 配置损坏同样只降级为默认优先级
        _LOGGER.warning("读取 search.json 失败，使用默认搜索源顺序", exc_info=True)
        config = {}
    return WebSearchRouter.from_config(config, vault=vault)


def get_default_router() -> WebSearchRouter:
    """返回进程级惰性路由器（只构造一次，避免每次调用都读 DPAPI）。"""

    global _DEFAULT_ROUTER
    with _ROUTER_LOCK:
        if _DEFAULT_ROUTER is None:
            _DEFAULT_ROUTER = _build_router()
        return _DEFAULT_ROUTER


def set_default_router(router: WebSearchRouter | None) -> None:
    """替换/清空进程级路由器（测试与组合根使用）。"""

    global _DEFAULT_ROUTER
    with _ROUTER_LOCK:
        _DEFAULT_ROUTER = router


def _resolve_router(ctx: ToolContext) -> Any:
    extras = ctx.extras or {}
    for key in ("web_search_router", "search_router"):
        candidate = extras.get(key)
        if candidate is not None:
            return candidate
    return get_default_router()


# ---------------------------------------------------------------------------
# 参数与结果助手
# ---------------------------------------------------------------------------


def _error(
    name: str,
    code: str,
    message: str,
    *,
    hint: str = "",
    meta: Mapping[str, Any] | None = None,
) -> ToolExecutionResult:
    text = f"[{code}] {message}" + (f"\n提示：{hint}" if hint else "")
    return ToolExecutionResult(
        tool_name=name,
        ok=False,
        content=text,
        error_code=code,
        activity_kind=activity_kind_for(name),
        meta=dict(meta or {}),
    )


def _from_tool_error(name: str, exc: ToolError) -> ToolExecutionResult:
    return _error(name, exc.code, exc.message, hint=exc.hint)


def _as_int(
    value: Any,
    *,
    default: int,
    minimum: int,
    maximum: int,
    field: str,
) -> int:
    """把模型给的数字夹到区间内；明显非法类型抛 ``BAD_ARGUMENT``。"""

    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ToolError("BAD_ARGUMENT", f"{field} 必须是整数，收到布尔值")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ToolError("BAD_ARGUMENT", f"{field} 必须是整数，收到 {value!r}") from exc
    return max(minimum, min(number, maximum))


def _looks_like_raw_html(text: str) -> bool:
    head = (text or "")[:4096].lower()
    return any(marker in head for marker in ("<!doctype html", "<html", "<body"))


# ---------------------------------------------------------------------------
# web_search
# ---------------------------------------------------------------------------


def _format_search_content(query: str, outcome: Any, results: list[dict[str, Any]]) -> str:
    flags = f"source={outcome.source or 'none'}；degraded={str(bool(outcome.degraded)).lower()}"
    flags += f"；attempts={'→'.join(outcome.attempts) or 'none'}"
    lines = [f'搜索 "{query}"：命中 {len(results)} 条（{flags}）']
    for index, item in enumerate(results, start=1):
        lines.append(f"{index}. {item['title']}")
        lines.append(f"   {item['url']}")
        if item["snippet"]:
            lines.append(f"   {item['snippet']}")
    return "\n".join(lines)


async def _web_search(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    name = "web_search"
    query = str(args.get("query") or "").strip()
    if not query:
        return _error(name, "BAD_QUERY", "搜索关键词不能为空", hint="传入非空的 query。")
    limit = _as_int(
        args.get("max_results"),
        default=DEFAULT_MAX_RESULTS,
        minimum=1,
        maximum=_MAX_RESULTS_LIMIT,
        field="max_results",
    )
    router = _resolve_router(ctx)
    try:
        outcome = await router.search_detailed(query, limit)
    except Exception as exc:  # 路由层约定不抛，这里是最后一道保险
        _LOGGER.warning("web_search 路由异常：%s", exc, exc_info=True)
        return _error(
            name,
            "WEB_SEARCH_FAILED",
            f"搜索失败：{type(exc).__name__}: {exc}",
            meta={"query": query, "attempts": [], "degraded": False, "failures": []},
        )

    results = [
        {
            "title": item.title,
            "url": item.url,
            "snippet": item.snippet,
            "source": item.source,
        }
        for item in outcome.results
    ]
    failures = [failure.to_dict() for failure in outcome.failures]
    meta: dict[str, Any] = {
        "query": query,
        "results": results,
        "source": outcome.source,
        "degraded": bool(outcome.degraded),
        "attempts": list(outcome.attempts),
        "failures": failures,
        "result_count": len(results),
        "max_results": limit,
    }
    if not results:
        reason = "；".join(f"{f['source']}={f['code']}" for f in failures) or "无可用搜索源"
        return _error(
            name,
            "WEB_SEARCH_FAILED",
            f'搜索 "{query}" 未得到任何结果（{reason}）',
            hint="换个关键词，或检查 /search/sources 的 Key/启用状态。",
            meta=meta,
        )
    return ToolExecutionResult(
        tool_name=name,
        ok=True,
        content=_format_search_content(query, outcome, results),
        activity_kind=activity_kind_for(name),
        meta=meta,
    )


# ---------------------------------------------------------------------------
# web_fetch
# ---------------------------------------------------------------------------


async def _web_fetch(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    name = "web_fetch"
    url = args.get("url")
    if not isinstance(url, str) or not url.strip():
        return _error(name, "BAD_URL", "url 必须是非空字符串", hint="只支持 http/https 绝对 URL。")
    target = url.strip()
    limit = _as_int(
        args.get("max_chars"),
        default=DEFAULT_MAX_CHARS,
        minimum=_MIN_CHARS,
        maximum=MAX_CHARS_LIMIT,
        field="max_chars",
    )
    router = _resolve_router(ctx)
    try:
        page = await router.fetch_url(target, format="markdown", max_chars=limit)
    except Exception as exc:  # 网络/解析异常一律结构化，不冒泡
        _LOGGER.warning("web_fetch 抓取异常：%s", exc, exc_info=True)
        return _error(
            name,
            "WEB_FETCH_FAILED",
            f"抓取失败：{type(exc).__name__}: {exc}",
            meta={"url": target, "truncated": False, "bytes_fetched": 0, "chars": 0},
        )

    if not page.ok:
        code = page.error_code or "WEB_FETCH_FAILED"
        return _error(
            name,
            code,
            page.message or f"抓取 {target} 失败",
            hint="确认 URL 可访问、返回 text/html 或 text/*，并检查网络。",
            meta={
                "url": target,
                "final_url": page.final_url or target,
                "status_code": page.status_code,
                "content_type": page.content_type,
                "bytes_fetched": page.bytes_fetched,
                "chars": 0,
                "truncated": False,
                "engine": page.engine,
            },
        )

    body = page.content or ""
    if _looks_like_raw_html(body):
        # 防御：即使上游提取器异常回退到 raw，也不能把 HTML 原样交给模型。
        return _error(
            name,
            "HTML_NOT_EXTRACTED",
            "抓取结果看起来是原始 HTML，已拒绝返回",
            hint="换一个页面，或检查 trafilatura/stdlib 提取是否失败。",
            meta={
                "url": target,
                "final_url": page.final_url or target,
                "bytes_fetched": page.bytes_fetched,
                "engine": page.engine,
            },
        )

    content = body
    if page.truncated:
        content = f"{body}\n\n[内容已截断：仅保留前 {limit} 字符，原始响应 {page.bytes_fetched} 字节]"
    return ToolExecutionResult(
        tool_name=name,
        ok=True,
        content=content,
        activity_kind=activity_kind_for(name),
        meta={
            "url": target,
            "final_url": page.final_url or target,
            "status_code": page.status_code,
            "content_type": page.content_type,
            "title": page.title,
            "truncated": bool(page.truncated),
            "bytes_fetched": page.bytes_fetched,
            "chars": page.chars,
            "max_chars": limit,
            "engine": page.engine,
        },
    )


# ---------------------------------------------------------------------------
# 模块入口
# ---------------------------------------------------------------------------


async def execute(
    ctx: ToolContext, name: str, args: Mapping[str, Any]
) -> ToolExecutionResult:
    """只处理本模块 ``SPECS`` 里的工具名；失败只返回结构化错误。"""

    try:
        if name == "web_search":
            return await _web_search(ctx, args)
        if name == "web_fetch":
            return await _web_fetch(ctx, args)
    except ToolError as exc:
        return _from_tool_error(name, exc)
    except Exception as exc:  # pragma: no cover - 兜底，正常路径不应到达
        _LOGGER.warning("web 工具 %s 未预期异常：%s", name, exc, exc_info=True)
        if name in ("web_search", "web_fetch"):
            return _error(name, "WEB_TOOL_FAILED", f"工具内部错误：{type(exc).__name__}: {exc}")
        return ToolExecutionResult(
            tool_name=name,
            ok=False,
            content=f"[TOOL_NOT_FOUND] 未注册的工具 {name!r}",
            error_code="TOOL_NOT_FOUND",
        )
    return ToolExecutionResult(
        tool_name=name,
        ok=False,
        content=f"[TOOL_NOT_FOUND] {name} 不在 web_tools 的 SPECS 中",
        error_code="TOOL_NOT_FOUND",
    )
