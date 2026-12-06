"""联网工具（05 P3-06 第 9 项，P3-06b / 09 §2–§3）：``web_search`` / ``web_extract``。

本模块只做「模型侧封装」，真正的网络、降级、正文提取全部复用
:class:`koven.integrations.web_search.WebSearchRouter`（P3-05 已验收），
不在这里另写一套 HTTP 逻辑：

* ``web_search`` 走 ``search_detailed``（``search`` 只是它的薄包装），因此
  ``used_source`` / ``degraded`` / ``attempts`` / ``attempt_details`` / ``failures``
  能原样交给模型；
* ``web_extract`` 支持一次 1..5 个 URL（``char_limit`` / ``format``），内部走
  ``extract_urls`` 的「官方接口 → local → browser」降级链，单个 URL 失败不影响
  其他 URL；正文超限时全文已由路由层落盘，``meta.results[].full_text_path`` 可读。
* ``web_fetch`` 不再出现在 ``SPECS`` 或任何注册表；``execute`` 仍接受它作为
  历史入参别名（旧调用方与既有测试），结果统一标成 ``web_extract``。

角色权限：两个工具都 ``roles=()``（全员可见）。真正的角色白名单/搜索开关
由 P3-07 ``ToolSandbox`` 与 ``RoleProfile.tool_overrides`` 裁决，本层不重复
实现，避免两处规则漂移（``verifier`` 默认关闭搜索仍由路由层兜底）。

依赖注入：``ToolContext.extras['web_search_router']``（别名 ``search_router``）
优先；未注入时才惰性构造生产路由器（DPAPI + ``config/search.json`` + 零配置
Builtin），因此测试可以塞 ``httpx.MockTransport`` / 假路由器而不触网。

失败语义：所有可预期失败都返回带稳定 ``error_code`` 的
:class:`ToolExecutionResult`，不把 ``httpx`` / ``AttributeError`` 漏到循环层。
（``tools.base.ToolError.to_result`` 与 ``ToolExecutionResult`` 的字段当前不匹配，
故在模块边界自行转换，见 :func:`_from_tool_error`。）
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping, Sequence
from typing import Any

from koven.integrations.web_search import (
    DEFAULT_EXTRACT_CHARS,
    DEFAULT_MAX_RESULTS,
    MAX_CHARS_LIMIT,
    MAX_EXTRACT_URLS,
    WebSearchRouter,
)
from koven.runtime.interfaces import ToolExecutionResult
from koven.storage.runtime_settings import extract_char_limit, load_runtime_config
from koven.tools.base import (
    ToolContext,
    ToolError,
    ToolSpec,
    activity_kind_for,
)

__all__ = ["SPECS", "execute", "get_default_router", "set_default_router"]

_LOGGER = logging.getLogger("koven.tools.web_tools")

#: 搜索条数上限（与路由层一致）；超出只夹紧不报错。
_MAX_RESULTS_LIMIT = 50
#: 正文最小预算（web_extract；09 §3.1 schema 的 minimum）。
_MIN_CHARS = 500
#: 历史 ``web_fetch`` 入参别名保留更宽松的下限，避免旧调用被夹到 500。
_MIN_CHARS_LEGACY = 200
#: web_extract 的 char_limit 上限（09 §3.1 schema 的 maximum）。
_MAX_EXTRACT_CHARS = 50_000
#: 正文提取参数缺省值。
_DEFAULT_EXTRACT_FORMAT = "markdown"


def _configured_char_limit() -> int:
    """``web.extract.char_limit`` 的生效值（读配置失败 → 15000，不抛）。

    ``web_extract`` 没传 ``char_limit`` / ``max_chars`` 时用它；显式入参永远优先。
    """

    try:
        return extract_char_limit(load_runtime_config())
    except Exception as exc:  # noqa: BLE001 - 配置读不了不能阻断联网工具
        _LOGGER.warning("读取 web.extract.char_limit 失败，使用 %s：%s", DEFAULT_EXTRACT_CHARS, exc)
        return DEFAULT_EXTRACT_CHARS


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
        name="web_extract",
        description=(
            "抓取网页并提取正文（markdown/text，已剔除 script/nav/footer 等噪音），"
            "支持一次 1-5 个 URL。遇到反爬/JS 页面会自动降级到浏览器渲染；"
            "正文超过 char_limit 时截断，全文路径见 meta.results[].full_text_path。"
            "绝不返回原始 HTML。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "urls": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": MAX_EXTRACT_URLS,
                    "description": f"http/https 绝对 URL 列表（1-{MAX_EXTRACT_URLS} 个）",
                },
                "char_limit": {
                    "type": "integer",
                    "description": (
                        "每个 URL 的正文字符预算；不传时取 config.yaml 的 "
                        f"web.extract.char_limit（默认 {DEFAULT_EXTRACT_CHARS}），"
                        f"范围 {_MIN_CHARS}-{_MAX_EXTRACT_CHARS}"
                    ),
                    "minimum": _MIN_CHARS,
                    "maximum": _MAX_EXTRACT_CHARS,
                },
                "format": {
                    "type": "string",
                    "enum": ["markdown", "text"],
                    "description": "输出格式，默认 markdown",
                },
            },
            "required": ["urls"],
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
    """生产默认路由器：DPAPI 凭据 + ``config/search.json`` + 零配置 Builtin + 订阅网关。

    同时注入 Playwright 浏览器档（``web_search`` 的 browser 兜底与 ``web_extract``
    的浏览器渲染共用同一实现）；playwright 未装时注入 ``(None, None)`` 并记
    warning，工具链其余降级档照常可用。Nous 托管客户端总是注入：没有 token 时
    该源在 ``source_status`` 里如实标 ``NO_TOKEN``，不会假装可用。
    """

    from koven.integrations.browser_runtime import get_browser_adapters
    from koven.integrations.managed_tools import NousManagedTools
    from koven.providers.vault import create_default_vault
    from koven.storage.config_store import ConfigStore
    from koven.storage.paths import AppPaths

    async def _refresh_nous_token() -> Any:
        from koven.providers.oauth import service  # noqa: PLC0415 - 只在 401 时才需要

        return await service.refresh_credentials("nous")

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
    browser_search, browser_fetch = get_browser_adapters()
    return WebSearchRouter.from_config(
        config,
        vault=vault,
        browser_search=browser_search,
        browser_fetch=browser_fetch,
        managed=NousManagedTools(vault=vault, refresher=_refresh_nous_token),
    )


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


def _activity(name: str) -> str:
    """取已注册工具名的活动语义；别名在分派层先归一成 ``web_extract``。"""

    return activity_kind_for(name)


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
        activity_kind=_activity(name),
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


def _truncate_middle(text: str, limit: int) -> tuple[str, bool]:
    """超预算时保留**头尾各一半**，返回 ``(正文, 是否截断)``。

    只保留前缀会让长文章的导航/目录占满预算，模型会以为页面没有正文；
    头尾各半能同时给出「页面是什么」和「结论在哪」。中间插入一行标记说明
    省略了多少字符，且标记计入 ``limit``，确保返回体不超预算。
    """

    if len(text) <= limit:
        return text, False
    body_budget = max(limit - _MARKER_RESERVE, 2)
    head_len = body_budget // 2
    tail_len = body_budget - head_len
    head = text[:head_len].rstrip()
    tail = text[-tail_len:].lstrip() if tail_len else ""
    omitted = len(text) - len(head) - len(tail)
    marker = f"\n\n…[已截断：原文 {len(text)} 字符，仅保留头尾各半，中间省略 {omitted} 字符]…\n\n"
    return f"{head}{marker}{tail}", True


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
    attempt_details = [
        dict(item) for item in getattr(outcome, "attempt_details", []) or []
    ]
    meta: dict[str, Any] = {
        "query": query,
        "results": results,
        "source": outcome.source,
        # 09 §2.2：真正命中的源与是否降级必须一眼可见。
        "used_source": outcome.source or "",
        "degraded": bool(outcome.degraded),
        "attempts": list(outcome.attempts),
        "attempt_details": attempt_details,
        "failures": failures,
        "skipped": list(getattr(outcome, "skipped", []) or []),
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
        activity_kind=_activity(name),
        meta=meta,
    )


# ---------------------------------------------------------------------------
# web_extract（web_fetch 为单 URL 别名）
# ---------------------------------------------------------------------------

#: ``meta.results[]`` 暴露给模型的字段（不含正文，避免 meta 体积翻倍）。
_EXTRACT_META_KEYS = (
    "url",
    "final_url",
    "ok",
    "engine",
    "chars",
    #: 裁剪前的真实字数（``chars`` 是实际交付长度，二者不等即发生了头尾截断）。
    "char_count",
    "truncated",
    "full_text_path",
    "error_code",
    "title",
    "status_code",
)


def _item_from_fetch(page: Any, url: str, fmt: str) -> dict[str, Any]:
    """把旧 ``fetch_url`` 的 :class:`FetchResult` 适配成 ``extract_urls`` 的项。

    仅用于注入的路由器没有 ``extract_urls`` 时（例如既有测试的 StubRouter）；
    生产路由器一律走 ``extract_urls``。
    """

    ok = bool(getattr(page, "ok", False))
    content = str(getattr(page, "content", "") or "")
    final_url = str(getattr(page, "final_url", "") or url)
    engine = str(getattr(page, "engine", "") or "local")
    item: dict[str, Any] = {
        "url": url,
        "final_url": final_url,
        "ok": ok,
        "engine": engine,
        "chars": int(getattr(page, "chars", len(content)) or 0),
        "truncated": bool(getattr(page, "truncated", False)),
        "full_text_path": "",
        "error_code": "",
        "message": str(getattr(page, "message", "") or ""),
        "title": str(getattr(page, "title", "") or ""),
        "content": content,
        "format": fmt,
        "status_code": getattr(page, "status_code", None),
        "bytes_fetched": int(getattr(page, "bytes_fetched", 0) or 0),
    }
    if not ok:
        item.update(
            {
                "chars": 0,
                "truncated": False,
                "content": "",
                "error_code": str(getattr(page, "error_code", "") or "WEB_EXTRACT_FAILED"),
            }
        )
        return item
    if _looks_like_raw_html(content):
        # 防御：即使上游提取器异常回退到 raw，也不能把 HTML 原样交给模型。
        item.update(
            {
                "ok": False,
                "content": "",
                "chars": 0,
                "error_code": "HTML_NOT_EXTRACTED",
                "message": "抓取结果看起来是原始 HTML，已拒绝返回",
            }
        )
    return item


async def _collect_extract_items(
    router: Any, urls: Sequence[str], limit: int, fmt: str
) -> list[dict[str, Any]]:
    """优先走 ``router.extract_urls``；旧/假路由器退回逐个 ``fetch_url``。"""

    extract = getattr(router, "extract_urls", None)
    if callable(extract):
        raw_items = await extract(list(urls), limit, fmt)
        return [dict(item) if isinstance(item, Mapping) else dict(item) for item in raw_items]
    items: list[dict[str, Any]] = []
    for url in urls:
        page = await router.fetch_url(url, format=fmt, max_chars=limit)
        items.append(_item_from_fetch(page, url, fmt))
    return items


def _format_extract_content(items: Sequence[Mapping[str, Any]], *, plain_single: bool) -> str:
    """09 §3.2：每个 URL 一段；成功的给正文，失败的给 ``[FAILED: code]``。"""

    if plain_single and len(items) == 1:
        item = items[0]
        body = str(item.get("content") or "")
        if not item.get("ok"):
            code = item.get("error_code") or "WEB_EXTRACT_FAILED"
            message = str(item.get("message") or "")
            return f"[{code}] {message}".rstrip()
        if item.get("truncated"):
            path = str(item.get("full_text_path") or "")
            suffix = f"，全文见 {path}" if path else ""
            body = f"{body}\n\n[内容已截断：仅保留前 {item.get('chars')} 字符{suffix}]"
        return body

    blocks: list[str] = []
    for item in items:
        url = str(item.get("url") or "")
        if item.get("ok"):
            body = str(item.get("content") or "")
            title = str(item.get("title") or "")
            if title:
                body = f"标题：{title}\n\n{body}"
            if item.get("truncated"):
                path = str(item.get("full_text_path") or "")
                suffix = f"，全文见 {path}" if path else ""
                body = f"{body}\n\n[内容已截断：仅保留前 {item.get('chars')} 字符{suffix}]"
            blocks.append(f"## {url}\n{body}")
        else:
            code = item.get("error_code") or "WEB_EXTRACT_FAILED"
            message = str(item.get("message") or "")
            blocks.append(f"## {url}\n[FAILED: {code}] {message}".rstrip())
    return "\n\n".join(blocks)


async def _web_extract(
    ctx: ToolContext, args: Mapping[str, Any], *, legacy: bool = False
) -> ToolExecutionResult:
    """``web_extract`` 主体；历史 ``web_fetch`` 入参走同一实现（单 URL、参数名兼容）。"""

    name = "web_extract"
    raw_urls: Any = args.get("urls")
    if raw_urls is None and args.get("url") is not None:
        raw_urls = [args.get("url")]
    if isinstance(raw_urls, str):
        raw_urls = [raw_urls]
    if not isinstance(raw_urls, (list, tuple)):
        return _error(
            name,
            "BAD_URL",
            "urls 必须是字符串数组（也接受单个 url）",
            hint="传入 1-5 个 http/https 绝对 URL。",
        )
    urls = [str(item).strip() for item in raw_urls if isinstance(item, str) and item.strip()]
    if not urls:
        return _error(name, "BAD_URL", "urls 不能为空", hint="只支持 http/https 绝对 URL。")
    if len(urls) > MAX_EXTRACT_URLS:
        return _error(
            name,
            "BAD_ARGUMENT",
            f"一次最多提取 {MAX_EXTRACT_URLS} 个 URL，收到 {len(urls)} 个",
            hint="分批调用。",
        )

    # web_fetch 旧参数名是 max_chars，web_extract 用 char_limit；两者都接受。
    # 都没传时读 ``web.extract.char_limit``（默认 15000），显式入参永远优先。
    raw_limit = args.get("char_limit")
    if raw_limit is None:
        raw_limit = args.get("max_chars")
    budget_source = "argument" if raw_limit is not None else "config"
    limit = _as_int(
        raw_limit,
        # 只有「没传」时才读配置；显式入参不该因为 config 读失败而变化。
        default=_configured_char_limit() if raw_limit is None else DEFAULT_EXTRACT_CHARS,
        minimum=_MIN_CHARS_LEGACY if legacy else _MIN_CHARS,
        maximum=MAX_CHARS_LIMIT if legacy else _MAX_EXTRACT_CHARS,
        field="char_limit",
    )
    fmt = str(args.get("format") or _DEFAULT_EXTRACT_FORMAT).strip().lower()
    if fmt not in ("markdown", "text"):
        return _error(
            name,
            "BAD_ARGUMENT",
            f"format 只支持 markdown/text，收到 {fmt!r}",
            hint='传 "markdown" 或 "text"。',
        )

    router = _resolve_router(ctx)
    try:
        items = await _collect_extract_items(router, urls, limit, fmt)
    except Exception as exc:  # 网络/解析异常一律结构化，不冒泡
        _LOGGER.warning("%s 提取异常：%s", name, exc, exc_info=True)
        return _error(
            name,
            "WEB_EXTRACT_FAILED" if not legacy else "WEB_FETCH_FAILED",
            f"抓取失败：{type(exc).__name__}: {exc}",
            meta={"urls": urls, "results": [], "truncated": False, "chars": 0, "bytes_fetched": 0},
        )

    if not items:
        return _error(name, "WEB_EXTRACT_FAILED", "没有任何提取结果", meta={"urls": urls, "results": []})

    ok_items = [item for item in items if item.get("ok")]
    first = items[0]
    meta: dict[str, Any] = {
        "results": [
            {key: item.get(key) for key in _EXTRACT_META_KEYS} for item in items
        ],
        # 09 §3.2：真正生效的提取档（全部失败时为 none）。
        "used_extractor": str(ok_items[0].get("engine") or "none") if ok_items else "none",
        "result_count": len(ok_items),
        "failed_count": len(items) - len(ok_items),
        "char_limit": limit,
        # 实际预算从哪来：显式入参或 config.yaml（便于排查「改了没生效」）。
        "char_limit_source": budget_source,
        "max_chars": limit,  # 旧 web_fetch 调用方的字段名
        "format": fmt,
        "urls": urls,
        # 单 URL 时保留旧 web_fetch 的平铺字段，双份但便宜。
        "url": first.get("url") or urls[0],
        "final_url": first.get("final_url") or first.get("url") or urls[0],
        "status_code": first.get("status_code"),
        "content_type": first.get("content_type", ""),
        "title": first.get("title") or "",
        "truncated": bool(first.get("truncated")),
        "bytes_fetched": int(first.get("bytes_fetched") or 0),
        "chars": int(first.get("chars") or 0),
        "engine": first.get("engine") or "none",
    }

    content = _format_extract_content(items, plain_single=legacy)
    if not ok_items:
        return _error(
            name,
            str(first.get("error_code") or "WEB_EXTRACT_FAILED"),
            str(first.get("message") or f"提取 {first.get('url')} 失败"),
            hint="确认 URL 可访问、站点未反爬；必要时配置 Firecrawl/Tavily/Exa 的 Key。",
            meta=meta,
        )
    return ToolExecutionResult(
        tool_name=name,
        ok=True,
        content=content,
        activity_kind=_activity(name),
        meta=meta,
    )


async def _web_fetch(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    """历史 ``web_fetch`` 入参别名：单 URL 语义与旧 ``max_chars`` 参数保留。

    只由 :func:`execute` 分派进来；对外不再作为注册工具名，返回结果统一标
    ``web_extract``，避免新日志里继续出现旧名。
    """

    return await _web_extract(ctx, args, legacy=True)


# ---------------------------------------------------------------------------
# 模块入口
# ---------------------------------------------------------------------------


async def execute(
    ctx: ToolContext, name: str, args: Mapping[str, Any]
) -> ToolExecutionResult:
    """只处理本模块 ``SPECS`` 里的工具名；失败只返回结构化错误。"""

    # web_fetch 是历史入参别名；错误分支也要按注册名标记，否则 _activity 查不到。
    result_name = "web_extract" if name == "web_fetch" else name
    try:
        if name == "web_search":
            return await _web_search(ctx, args)
        if name == "web_extract":
            return await _web_extract(ctx, args)
        if name == "web_fetch":  # 历史入参别名：仅在分派层接受，SPECS 不暴露
            return await _web_fetch(ctx, args)
    except ToolError as exc:
        return _from_tool_error(result_name, exc)
    except Exception as exc:  # pragma: no cover - 兜底，正常路径不应到达
        _LOGGER.warning("web 工具 %s 未预期异常：%s", name, exc, exc_info=True)
        if name in ("web_search", "web_extract", "web_fetch"):
            return _error(
                result_name, "WEB_TOOL_FAILED", f"工具内部错误：{type(exc).__name__}: {exc}"
            )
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
