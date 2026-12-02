"""联网搜索路由与正文提取抓取（05 P3-05）。

对外只有两个入口::

    results = await router.search("rust async runtime", max_results=8)
    page = await router.fetch_url("https://example.com/post", max_chars=20_000)

设计契约（05 P3-05 两条防敷衍红线 + 04 D6）：

1. **零配置可用**：没有配置任何 API Key 时，优先级链末尾的 ``builtin``
   （DuckDuckGo HTML + ``httpx``）仍然能返回结果；任何一家 429 / 5xx / 超时 /
   解析失败都只记录结构化原因并降级到下一个源，**全部失败返回空列表**而不是
   裸异常。``search_detailed`` 额外返回完整降级轨迹供 UI/日志使用。
2. **禁止把原始 2MB HTML 塞爆上下文**：``fetch_url`` 先按字节上限流式读取，
   再优先用可选依赖 ``trafilatura`` 抽正文；未安装时回退到 stdlib
   ``html.parser`` 提取器（两条路径都有测试）。输出按 ``max_chars`` 截断并标记
   ``truncated=True``，``<script>/<style>/<nav>/<header>/<footer>`` 等一律剔除。

角色权限：``verifier`` 默认禁用搜索。权限判定是**同步回调**注入（本层不能
import ``roles``），生产由 ``api/search.py`` 读 ``RoleProfile.tool_overrides``
里 ``web_search`` 开关后传入；直接调用方不传时按内置默认（verifier 拒绝）执行，
未开启一律抛 :class:`SearchForbidden`（``code='SEARCH_FORBIDDEN'``）。

分层：``integrations``（第 1 层）只 import ``storage`` / ``schemas``；凭据库通过
:class:`CredentialStore` 协议（``has`` / ``get``）注入，Key 引用固定为
``cred:search:<id>``（与 ``providers/vault.py`` 的 ref 规则一致）。
"""

from __future__ import annotations

import html as _html
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Final, Protocol, runtime_checkable
from urllib.parse import parse_qs, urlparse

import httpx

from ..storage.config_store import ConfigStore
from ..storage.paths import AppPaths

try:  # 可选依赖：``pip install -e ".[search]"`` 才安装，绝不能变成必装。
    import trafilatura as _trafilatura
except ImportError:  # pragma: no cover - 取决于本地安装的可选组
    _trafilatura = None  # type: ignore[assignment]

__all__ = [
    "BUILTIN_SOURCE_ID",
    "CredentialStore",
    "DEFAULT_MAX_CHARS",
    "DEFAULT_MAX_RESULTS",
    "FetchResult",
    "MAX_FETCH_BYTES",
    "ProbeResult",
    "SEARCH_SOURCE_IDS",
    "SearchError",
    "SearchForbidden",
    "SearchFailure",
    "SearchOutcome",
    "SearchResult",
    "SearchSource",
    "SourceError",
    "WebSearchRouter",
    "default_role_allows_search",
    "default_sources",
    "extract_text_stdlib",
    "has_trafilatura",
    "trafilatura_version",
]

_LOGGER: Final = logging.getLogger("dev_swarm.integrations.web_search")

#: 单次搜索默认返回条数（05 P3-05）。
DEFAULT_MAX_RESULTS: Final[int] = 8
#: 抓取正文默认字符预算（05 P3-05 红线：不得塞回原始 2MB HTML）。
DEFAULT_MAX_CHARS: Final[int] = 20_000
#: 字符预算上限：即使调用方传了更大的值也不允许超过 200k。
MAX_CHARS_LIMIT: Final[int] = 200_000
#: 抓取时最多读取的原始字节数（远小于 2MB 的典型“塞爆”体积，但足够覆盖文章页）。
MAX_FETCH_BYTES: Final[int] = 3 * 1024 * 1024
#: 单个源的默认超时（秒）；连接与读取分别设限，避免半开连接挂死 Sidecar。
DEFAULT_TIMEOUT_S: Final[float] = 15.0
#: 摘要字段上限，避免某家返回整页正文当 snippet。
_MAX_SNIPPET_CHARS: Final[int] = 600

BUILTIN_SOURCE_ID: Final[str] = "builtin"
SEARCH_SOURCE_IDS: Final[tuple[str, ...]] = (
    "tavily",
    "brave",
    "exa",
    "firecrawl",
    "builtin",
)

_USER_AGENT: Final[str] = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) DevSwarmDesktop/0.1 Safari/537.36"
)

#: 05 P3-05：``verifier`` 默认关闭联网搜索，可在角色档案里显式打开
#: ``tool_overrides.web_search=true``。
_SEARCH_DISABLED_BY_DEFAULT: Final[frozenset[str]] = frozenset({"verifier"})


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SearchSource:
    """一个搜索源的静态元数据（顺序由 ``priority`` 升序决定）。"""

    id: str
    name: str
    kind: str
    priority: int
    requires_key: bool
    homepage: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "priority": self.priority,
            "requires_key": self.requires_key,
            "homepage": self.homepage,
            "note": self.note,
        }


@dataclass(frozen=True)
class SearchResult:
    """归一化搜索结果：5 家适配器都收敛到这一个结构。"""

    title: str
    url: str
    snippet: str = ""
    source: str = ""
    score: float | None = None
    published: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
            "source": self.source,
            "score": self.score,
            "published": self.published,
        }


@dataclass(frozen=True)
class SearchFailure:
    """一次源调用失败的结构化原因（不抛裸异常，供 API/UI 展示）。"""

    source: str
    code: str
    message: str
    status_code: int | None = None
    latency_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "code": self.code,
            "message": self.message,
            "status_code": self.status_code,
            "latency_ms": self.latency_ms,
        }


@dataclass(frozen=True)
class SearchOutcome:
    """``search_detailed`` 的完整结果：命中结果 + 降级轨迹 + 跳过原因。"""

    query: str
    results: list[SearchResult] = field(default_factory=list)
    source: str | None = None
    degraded: bool = False
    attempts: list[str] = field(default_factory=list)
    failures: list[SearchFailure] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.results)

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "results": [item.to_dict() for item in self.results],
            "source": self.source,
            # 08 §2.4：回退后必须能看出真正命中是哪一家。
            "used_source": self.source or "",
            "degraded": self.degraded,
            "attempts": list(self.attempts),
            "failures": [item.to_dict() for item in self.failures],
            "skipped": list(self.skipped),
        }


@dataclass(frozen=True)
class FetchResult:
    """``fetch_url`` 结果：正文 + 截断标记 + 体积证据 + 结构化错误。"""

    url: str
    final_url: str = ""
    status_code: int | None = None
    content_type: str = ""
    title: str = ""
    content: str = ""
    format: str = "markdown"
    truncated: bool = False
    bytes_fetched: int = 0
    chars: int = 0
    engine: str = "none"
    ok: bool = False
    error_code: str = ""
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "final_url": self.final_url or self.url,
            "status_code": self.status_code,
            "content_type": self.content_type,
            "title": self.title,
            "content": self.content,
            "format": self.format,
            "truncated": self.truncated,
            "bytes_fetched": self.bytes_fetched,
            "chars": self.chars,
            "engine": self.engine,
            "ok": self.ok,
            "error_code": self.error_code,
            "message": self.message,
        }


@dataclass(frozen=True)
class ProbeResult:
    """``/search/test`` 的真实探测结果：延迟 + HTTP 状态 + 错误码。"""

    source_id: str
    ok: bool
    latency_ms: int
    status_code: int | None = None
    error_code: str = ""
    message: str = ""
    result_count: int = 0
    had_key: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "ok": self.ok,
            "latency_ms": self.latency_ms,
            "status_code": self.status_code,
            "error_code": self.error_code,
            "message": self.message,
            "result_count": self.result_count,
            "had_key": self.had_key,
        }


# ---------------------------------------------------------------------------
# 错误
# ---------------------------------------------------------------------------


class SearchError(Exception):
    """搜索层错误基类：带稳定 ``code`` / ``status_code``，供 API 原样映射。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        status_code: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = int(status_code)

    def to_detail(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "hint": self.hint}


class SearchForbidden(SearchError):
    """角色未开启联网搜索（05 P3-05：verifier 默认关闭）。"""

    def __init__(self, role: str, message: str = "") -> None:
        super().__init__(
            "SEARCH_FORBIDDEN",
            message or f"角色 {role} 未开启联网搜索",
            hint='请在角色档案 tool_overrides 中设置 {"web_search": true} 后再试。',
            status_code=403,
        )
        self.role = role


class SourceError(Exception):
    """单个搜索源失败：``code`` 取 TIMEOUT/RATE_LIMITED/...，只用于降级判定。"""

    def __init__(self, code: str, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@runtime_checkable
class CredentialStore(Protocol):
    """凭据库最小协议（与 ``providers.vault.SecretVault`` 结构兼容）。"""

    def has(self, ref: str) -> bool: ...

    def get(self, ref: str) -> str: ...


# ---------------------------------------------------------------------------
# 源注册表
# ---------------------------------------------------------------------------


def default_sources() -> tuple[SearchSource, ...]:
    """05 P3-05 / 04 D6 的默认优先级：高质量 API 源在前，零配置兜底在最后。"""

    return (
        SearchSource(
            "tavily",
            "Tavily",
            "api",
            priority=10,
            requires_key=True,
            homepage="https://tavily.com",
            note="AI 原生搜索，结果带相关性分数。",
        ),
        SearchSource(
            "brave",
            "Brave Search",
            "api",
            priority=20,
            requires_key=True,
            homepage="https://brave.com/search/api/",
            note="独立索引，适合通用网页检索。",
        ),
        SearchSource(
            "exa",
            "Exa",
            "api",
            priority=30,
            requires_key=True,
            homepage="https://exa.ai",
            note="语义检索，返回正文片段。",
        ),
        SearchSource(
            "firecrawl",
            "Firecrawl",
            "api",
            priority=40,
            requires_key=True,
            homepage="https://firecrawl.dev",
            note="搜索 + 抓取一体，返回 markdown 摘要。",
        ),
        SearchSource(
            BUILTIN_SOURCE_ID,
            "Builtin (DuckDuckGo)",
            "builtin",
            priority=50,
            requires_key=False,
            homepage="https://duckduckgo.com",
            note="零配置兜底：DuckDuckGo HTML 端点，无需任何 Key。",
        ),
    )


def default_role_allows_search(role: str) -> bool:
    """内置权限默认值：只有 ``verifier`` 默认关闭搜索。"""

    return str(role or "").strip().lower() not in _SEARCH_DISABLED_BY_DEFAULT


def has_trafilatura() -> bool:
    return _trafilatura is not None


def trafilatura_version() -> str:
    if _trafilatura is None:
        return ""
    return str(getattr(_trafilatura, "__version__", "") or "")


def _cred_ref(source_id: str) -> str:
    return f"cred:search:{source_id}"


def _strip_tags(text: str) -> str:
    """把供应商摘要里的 ``<b>`` 等内联标签压成纯文本（不做完整 HTML 解析）。"""

    if not text:
        return ""
    plain = re.sub(r"<[^>]+>", " ", str(text))
    plain = _html.unescape(plain)
    return re.sub(r"\s+", " ", plain).strip()


def _clip(text: str, limit: int) -> str:
    value = str(text or "").strip()
    if limit <= 0 or len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def _clean_url(url: object) -> str:
    return str(url or "").strip()


# ---------------------------------------------------------------------------
# DuckDuckGo HTML 解析（零配置 Builtin）
# ---------------------------------------------------------------------------


class _DuckDuckGoParser(HTMLParser):
    """解析 ``html.duckduckgo.com/html/`` 的结果块。

    结构（稳定多年）：每个结果一个 ``a.result__a``（标题 + 跳转链接）与
    紧随其后的 ``a.result__snippet``。链接可能被包装成
    ``//duckduckgo.com/l/?uddg=<encoded>``，这里统一解包。
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._current: dict[str, str] | None = None
        self._capture: str = ""
        self._buffer: list[str] = []
        self._ad_level = 0

    # -- HTMLParser hooks --------------------------------------------------
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {key: (value or "") for key, value in attrs}
        classes = attr.get("class", "").split()
        if self._ad_level:
            if tag == "div":
                self._ad_level += 1
            return
        if tag == "div" and "result--ad" in classes:
            # 广告块整体丢弃（含其内部 result__a），不能污染零配置结果。
            self._ad_level = 1
            self._current = None
            self._capture = ""
            return
        if tag != "a":
            return
        if "result--ad" in classes:
            return
        if "result__a" in classes:
            self._current = {"title": "", "url": _unwrap_ddg_url(attr.get("href", "")), "snippet": ""}
            self.results.append(self._current)
            self._capture = "title"
            self._buffer = []
        elif "result__snippet" in classes and self._current is not None:
            # 只把 snippet 绑到“还没有摘要”的最近结果，防止 summary 抢走。
            if not self._current.get("snippet"):
                self._capture = "snippet"
                self._buffer = []

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._ad_level:
            if tag == "div":
                self._ad_level -= 1
            return
        if tag != "a" or not self._capture or self._current is None:
            return
        text = _strip_tags("".join(self._buffer))
        if self._capture == "title":
            self._current["title"] = text
        else:
            self._current["snippet"] = text
        self._capture = ""
        self._buffer = []

    # -- 输出 --------------------------------------------------------------
    def parsed(self) -> list[SearchResult]:
        out: list[SearchResult] = []
        seen: set[str] = set()
        for item in self.results:
            url = _clean_url(item.get("url"))
            title = str(item.get("title") or "").strip()
            if not title or not url.startswith(("http://", "https://")):
                continue
            if url in seen:
                continue
            seen.add(url)
            out.append(
                SearchResult(
                    title=title,
                    url=url,
                    snippet=_clip(item.get("snippet", ""), _MAX_SNIPPET_CHARS),
                    source=BUILTIN_SOURCE_ID,
                )
            )
        return out


def _unwrap_ddg_url(href: str) -> str:
    value = (href or "").strip()
    if not value:
        return ""
    if value.startswith("//"):
        value = "https:" + value
    parsed = urlparse(value)
    if parsed.netloc.endswith("duckduckgo.com") and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg")
        if target:
            return _clean_url(target[0])
    return value


def parse_duckduckgo_html(html_text: str) -> list[SearchResult]:
    """公开给测试/工具复用：从 DDG HTML 中提取结果列表。"""

    parser = _DuckDuckGoParser()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:  # 解析器对坏 HTML 极度宽容，这里只是最后一道保险
        return []
    return parser.parsed()


# ---------------------------------------------------------------------------
# stdlib 正文提取（trafilatura 未安装时的回退路径）
# ---------------------------------------------------------------------------

_SKIP_TAGS: Final[frozenset[str]] = frozenset(
    {"script", "style", "nav", "header", "footer", "aside", "form", "noscript", "svg", "iframe", "template"}
)
_BLOCK_TAGS: Final[frozenset[str]] = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "main",
        "ul",
        "ol",
        "li",
        "table",
        "tr",
        "blockquote",
        "pre",
        "br",
        "hr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "figure",
        "figcaption",
        "dl",
        "dt",
        "dd",
    }
)
_HEADING_TAGS: Final[dict[str, int]] = {f"h{i}": i for i in range(1, 7)}


class _ArticleParser(HTMLParser):
    """极简正文提取器：跳过高噪音容器，保留标题层级与段落边界。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title: str = ""
        self._skip_level = 0
        self._in_title = False
        self._in_pre = False
        self._title_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if self._skip_level:
            if tag in _SKIP_TAGS:
                self._skip_level += 1
            return
        if tag in _SKIP_TAGS:
            self._skip_level = 1
            return
        if tag == "title":
            self._in_title = True
            return
        if tag == "pre":
            self._in_pre = True
        if tag == "br":
            self.parts.append("\n")
        elif tag in _HEADING_TAGS:
            self.parts.append("\n\n" + "#" * _HEADING_TAGS[tag] + " ")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in ("td", "th"):
            self.parts.append(" | ")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._skip_level:
            if tag in _SKIP_TAGS:
                self._skip_level -= 1
            return
        if tag == "title":
            self._in_title = False
            self.title = _strip_tags("".join(self._title_buf))
            return
        if tag == "pre":
            self._in_pre = False
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_level:
            return
        if self._in_title:
            self._title_buf.append(data)
            return
        if self._in_pre:
            self.parts.append(data)
        else:
            self.parts.append(re.sub(r"\s+", " ", data))

    def text(self) -> str:
        raw = "".join(self.parts).replace("\r\n", "\n").replace("\r", "\n")
        lines: list[str] = []
        blank = 0
        for line in raw.split("\n"):
            cleaned = re.sub(r"[ \t\f\v]+", " ", line).strip()
            if not cleaned:
                blank += 1
                if blank <= 1 and lines:
                    lines.append("")
                continue
            blank = 0
            lines.append(cleaned)
        return "\n".join(lines).strip()


def extract_text_stdlib(html_text: str, *, format: str = "markdown") -> tuple[str, str]:
    """stdlib 回退提取：返回 ``(title, 正文)``，无第三方依赖。"""

    parser = _ArticleParser()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:
        return "", ""
    text = parser.text()
    if format == "text":
        text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
        text = re.sub(r"^- ", "", text, flags=re.MULTILINE)
        text = re.sub(r"\s*\|\s*", " ", text)
    return parser.title, text


def _extract_with_trafilatura(html_text: str, url: str, format: str) -> str:
    if _trafilatura is None:
        return ""
    output_format = "markdown" if format == "markdown" else "txt"
    try:
        extracted = _trafilatura.extract(
            html_text,
            url=url or None,
            output_format=output_format,
            include_links=True,
            include_comments=False,
            include_tables=True,
            favor_recall=True,
        )
    except Exception as exc:  # 第三方解析器可能对坏 HTML 抛错，必须降级
        _LOGGER.debug("trafilatura 提取失败，回退 stdlib: %s", exc)
        return ""
    return str(extracted or "").strip()


# ---------------------------------------------------------------------------
# 适配器：统一返回 list[SearchResult]，失败抛 SourceError
# ---------------------------------------------------------------------------


def _status_error(response: httpx.Response) -> SourceError:
    status = int(response.status_code)
    if status == 429:
        return SourceError("RATE_LIMITED", "HTTP 429 限流", status_code=status)
    if status in (401, 403):
        return SourceError("AUTH_FAILED", f"HTTP {status} 鉴权失败", status_code=status)
    if status >= 500:
        return SourceError("UPSTREAM_5XX", f"HTTP {status} 上游错误", status_code=status)
    return SourceError("HTTP_ERROR", f"HTTP {status}", status_code=status)


def _json_body(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except (json.JSONDecodeError, ValueError) as exc:
        raise SourceError("PARSE_ERROR", "响应不是合法 JSON") from exc
    if not isinstance(payload, dict):
        raise SourceError("PARSE_ERROR", "响应 JSON 根节点不是对象")
    return payload


def _result_from_mapping(source: str, item: Mapping[str, Any]) -> SearchResult | None:
    url = _clean_url(item.get("url") or item.get("link") or item.get("href"))
    title = _strip_tags(str(item.get("title") or item.get("name") or ""))
    if not url.startswith(("http://", "https://")):
        return None
    snippet = (
        item.get("snippet")
        or item.get("description")
        or item.get("text")
        or item.get("content")
        or item.get("markdown")
    )
    if not title:
        title = url
    score_raw = item.get("score")
    try:
        score = float(score_raw) if score_raw is not None else None
    except (TypeError, ValueError):
        score = None
    published = item.get("published_date") or item.get("publishedDate") or item.get("published")
    return SearchResult(
        title=title,
        url=url,
        snippet=_clip(_strip_tags(str(snippet or "")), _MAX_SNIPPET_CHARS),
        source=source,
        score=score,
        published=str(published) if published else None,
    )


async def _search_tavily(
    client: httpx.AsyncClient, api_key: str, query: str, max_results: int, timeout: float
) -> list[SearchResult]:
    response = await client.post(
        "https://api.tavily.com/search",
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
        json={
            "query": query,
            "max_results": max_results,
            "search_depth": "basic",
            "include_answer": False,
            "include_raw_content": False,
        },
        timeout=timeout,
    )
    if response.status_code >= 400:
        raise _status_error(response)
    payload = _json_body(response)
    raw = payload.get("results")
    if not isinstance(raw, list):
        raise SourceError("PARSE_ERROR", "Tavily 响应缺少 results 数组")
    return _collect("tavily", raw, max_results)


async def _search_brave(
    client: httpx.AsyncClient, api_key: str, query: str, max_results: int, timeout: float
) -> list[SearchResult]:
    response = await client.get(
        "https://api.search.brave.com/res/v1/web/search",
        headers={
            "X-Subscription-Token": api_key,
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        },
        params={"q": query, "count": min(max_results, 20), "text_decorations": "false"},
        timeout=timeout,
    )
    if response.status_code >= 400:
        raise _status_error(response)
    payload = _json_body(response)
    web = payload.get("web")
    raw = web.get("results") if isinstance(web, Mapping) else None
    if not isinstance(raw, list):
        raise SourceError("PARSE_ERROR", "Brave 响应缺少 web.results 数组")
    return _collect("brave", raw, max_results)


async def _search_exa(
    client: httpx.AsyncClient, api_key: str, query: str, max_results: int, timeout: float
) -> list[SearchResult]:
    response = await client.post(
        "https://api.exa.ai/search",
        headers={"x-api-key": api_key, "Content-Type": "application/json"},
        json={
            "query": query,
            "numResults": max_results,
            "type": "auto",
            "contents": {"text": {"maxCharacters": 500}},
        },
        timeout=timeout,
    )
    if response.status_code >= 400:
        raise _status_error(response)
    payload = _json_body(response)
    raw = payload.get("results")
    if not isinstance(raw, list):
        raise SourceError("PARSE_ERROR", "Exa 响应缺少 results 数组")
    return _collect("exa", raw, max_results)


async def _search_firecrawl(
    client: httpx.AsyncClient, api_key: str, query: str, max_results: int, timeout: float
) -> list[SearchResult]:
    response = await client.post(
        "https://api.firecrawl.dev/v1/search",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"query": query, "limit": max_results},
        timeout=timeout,
    )
    if response.status_code >= 400:
        raise _status_error(response)
    payload = _json_body(response)
    raw = payload.get("data")
    if not isinstance(raw, list):
        raise SourceError("PARSE_ERROR", "Firecrawl 响应缺少 data 数组")
    return _collect("firecrawl", raw, max_results)


async def _search_builtin(
    client: httpx.AsyncClient, query: str, max_results: int, timeout: float
) -> list[SearchResult]:
    response = await client.get(
        "https://html.duckduckgo.com/html/",
        headers={
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
        params={"q": query, "kl": "wt-wt"},
        timeout=timeout,
    )
    if response.status_code >= 400:
        raise _status_error(response)
    results = parse_duckduckgo_html(response.text)
    if not results:
        # DDG 偶尔返回 “无结果” 空页或验证码页，都视为解析失败让上层继续降级。
        raise SourceError("PARSE_ERROR", "DuckDuckGo 页面未解析出任何结果")
    return results[:max_results]


def _collect(source: str, raw: Sequence[Any], max_results: int) -> list[SearchResult]:
    out: list[SearchResult] = []
    for item in raw:
        if isinstance(item, Mapping):
            parsed = _result_from_mapping(source, item)
            if parsed is not None:
                out.append(parsed)
        if len(out) >= max_results:
            break
    return out


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


class WebSearchRouter:
    """按优先级调用搜索源，失败自动降级；同时提供正文提取抓取。"""

    def __init__(
        self,
        *,
        vault: CredentialStore | None = None,
        client: httpx.AsyncClient | None = None,
        sources: Sequence[SearchSource] | None = None,
        priority: Sequence[str] | None = None,
        enabled: Mapping[str, bool] | None = None,
        permission: Callable[[str], bool] | None = None,
        role_overrides: Mapping[str, bool] | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        logger: logging.Logger | None = None,
    ) -> None:
        self._vault = vault
        self._client = client
        self._sources: dict[str, SearchSource] = {s.id: s for s in (sources or default_sources())}
        self._priority = tuple(priority) if priority else ()
        self._enabled = dict(enabled or {})
        self._permission = permission
        self._role_overrides = {str(k).lower(): bool(v) for k, v in (role_overrides or {}).items()}
        self._timeout_s = max(1.0, float(timeout_s))
        self._log = logger or _LOGGER

    # ---- 构造 ---------------------------------------------------------
    @classmethod
    def from_config(
        cls,
        config: Mapping[str, Any] | None = None,
        *,
        paths: AppPaths | str | None = None,
        **kwargs: Any,
    ) -> "WebSearchRouter":
        """从 ``config/search.json`` 读取 ``priority`` / ``enabled``。

        ``paths`` 非空且未显式给 ``config`` 时自行读 ``search.json``；格式::

            {"priority": ["brave", "tavily", "builtin"],
             "enabled": {"exa": false}}
        """
        data: Mapping[str, Any] = config or {}
        if config is None and paths is not None:
            data = ConfigStore(paths).read("search.json")
        priority = data.get("priority")
        enabled = data.get("enabled")
        return cls(
            priority=tuple(str(x) for x in priority) if isinstance(priority, Sequence) and not isinstance(priority, str) else None,
            enabled={str(k): bool(v) for k, v in enabled.items()} if isinstance(enabled, Mapping) else None,
            **kwargs,
        )

    # ---- 元数据 -------------------------------------------------------
    def ordered_sources(self) -> list[SearchSource]:
        """按 ``priority`` 配置排序；未列出的源保持默认相对顺序排在后面。"""

        if not self._priority:
            return sorted(self._sources.values(), key=lambda s: (s.priority, s.id))
        ranked = [self._sources[sid] for sid in self._priority if sid in self._sources]
        seen = {item.id for item in ranked}
        rest = sorted(
            (s for s in self._sources.values() if s.id not in seen),
            key=lambda s: (s.priority, s.id),
        )
        return ranked + rest

    def _has_key(self, source: SearchSource) -> bool:
        if self._vault is None:
            return False
        try:
            return bool(self._vault.has(_cred_ref(source.id)))
        except Exception:  # 保险库不可用（DPAPI 解密失败等）按“未配置”处理
            return False

    def _api_key(self, source: SearchSource) -> str | None:
        if self._vault is None:
            return None
        try:
            value = self._vault.get(_cred_ref(source.id))
        except Exception:
            return None
        return value or None

    def source_status(self) -> list[dict[str, Any]]:
        """``GET /search/sources`` 的数据源：配置状态 + 是否参与优先级链。"""

        out: list[dict[str, Any]] = []
        for source in self.ordered_sources():
            has_key = self._has_key(source)
            enabled = self._enabled.get(source.id, True)
            if not enabled:
                available, reason = False, "DISABLED"
            elif source.requires_key and not has_key:
                available, reason = False, "MISSING_KEY"
            else:
                available, reason = True, ""
            item = source.to_dict()
            item.update(
                {
                    "enabled": enabled,
                    "has_key": has_key,
                    "available": available,
                    "reason": reason,
                }
            )
            out.append(item)
        return out

    # ---- 权限 ---------------------------------------------------------
    def role_allows_search(self, role: str) -> bool:
        key = str(role or "").strip().lower()
        if key in self._role_overrides:
            return self._role_overrides[key]
        if self._permission is not None:
            return bool(self._permission(key))
        return default_role_allows_search(key)

    def _check_permission(self, role: str | None, permission: bool | None) -> None:
        if permission is not None:
            if not permission:
                raise SearchForbidden(str(role or "unknown"))
            return
        if not role:
            return
        if not self.role_allows_search(role):
            raise SearchForbidden(str(role))

    # ---- HTTP 客户端 ---------------------------------------------------
    @asynccontextmanager
    async def _http(self) -> AsyncIterator[httpx.AsyncClient]:
        """复用注入的客户端（测试 MockTransport）；否则按调用创建并关闭。"""

        if self._client is not None:
            yield self._client
            return
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout_s, connect=min(5.0, self._timeout_s)),
            follow_redirects=True,
            headers={"User-Agent": _USER_AGENT},
        ) as client:
            yield client

    # ---- 搜索 ---------------------------------------------------------
    async def search(
        self,
        query: str,
        max_results: int = DEFAULT_MAX_RESULTS,
        *,
        role: str | None = None,
        permission: bool | None = None,
    ) -> list[SearchResult]:
        """只返回结果列表；全部失败时为空列表（原因见 ``search_detailed``）。"""

        outcome = await self.search_detailed(
            query, max_results, role=role, permission=permission
        )
        return outcome.results

    async def search_detailed(
        self,
        query: str,
        max_results: int = DEFAULT_MAX_RESULTS,
        *,
        role: str | None = None,
        permission: bool | None = None,
    ) -> SearchOutcome:
        """执行优先级链，返回结果 + 每一跳的结构化失败/跳过原因。"""

        self._check_permission(role, permission)
        text = str(query or "").strip()
        limit = max(1, min(int(max_results), 50))
        if not text:
            return SearchOutcome(
                query=text,
                failures=[
                    SearchFailure(
                        source="router",
                        code="INVALID_QUERY",
                        message="搜索关键词不能为空",
                    )
                ],
            )

        attempted: list[str] = []
        failures: list[SearchFailure] = []
        skipped: list[dict[str, str]] = []
        async with self._http() as client:
            for source in self.ordered_sources():
                if not self._enabled.get(source.id, True):
                    skipped.append({"source": source.id, "reason": "DISABLED"})
                    continue
                api_key: str | None = None
                if source.requires_key:
                    api_key = self._api_key(source)
                    if not api_key:
                        skipped.append({"source": source.id, "reason": "MISSING_KEY"})
                        continue

                attempted.append(source.id)
                started = time.perf_counter()
                try:
                    results = await self._run_source(client, source, text, limit, api_key)
                except SourceError as exc:
                    elapsed = int((time.perf_counter() - started) * 1000)
                    failures.append(
                        SearchFailure(
                            source=source.id,
                            code=exc.code,
                            message=exc.message,
                            status_code=exc.status_code,
                            latency_ms=elapsed,
                        )
                    )
                    self._log.warning(
                        "search source %s failed (%s, %sms): %s; 降级到下一个源",
                        source.id,
                        exc.code,
                        elapsed,
                        exc.message,
                    )
                    continue
                except (httpx.TimeoutException, TimeoutError) as exc:
                    elapsed = int((time.perf_counter() - started) * 1000)
                    failures.append(
                        SearchFailure(
                            source=source.id,
                            code="TIMEOUT",
                            message=f"请求超时：{type(exc).__name__}",
                            latency_ms=elapsed,
                        )
                    )
                    self._log.warning(
                        "search source %s failed (TIMEOUT, %sms); 降级到下一个源",
                        source.id,
                        elapsed,
                    )
                    continue
                except httpx.HTTPError as exc:
                    elapsed = int((time.perf_counter() - started) * 1000)
                    failures.append(
                        SearchFailure(
                            source=source.id,
                            code="NETWORK_ERROR",
                            message=f"{type(exc).__name__}: {exc}",
                            latency_ms=elapsed,
                        )
                    )
                    self._log.warning(
                        "search source %s failed (NETWORK_ERROR, %sms); 降级到下一个源",
                        source.id,
                        elapsed,
                    )
                    continue
                except Exception as exc:  # 适配器解析意外：同样降级，不抛裸异常
                    elapsed = int((time.perf_counter() - started) * 1000)
                    failures.append(
                        SearchFailure(
                            source=source.id,
                            code="PARSE_ERROR",
                            message=f"{type(exc).__name__}: {exc}",
                            latency_ms=elapsed,
                        )
                    )
                    self._log.warning(
                        "search source %s failed (PARSE_ERROR, %sms); 降级到下一个源",
                        source.id,
                        elapsed,
                    )
                    continue

                if not results:
                    failures.append(
                        SearchFailure(
                            source=source.id,
                            code="EMPTY_RESULTS",
                            message="该源返回 200 但没有任何结果",
                            latency_ms=int((time.perf_counter() - started) * 1000),
                        )
                    )
                    self._log.warning("search source %s returned 0 results; 降级到下一个源", source.id)
                    continue

                if failures:
                    self._log.info(
                        "search degraded: %s 失败后由 %s 命中 %s 条结果",
                        ",".join(item.source for item in failures),
                        source.id,
                        len(results),
                    )
                return SearchOutcome(
                    query=text,
                    results=list(results[:limit]),
                    source=source.id,
                    degraded=bool(failures),
                    attempts=attempted,
                    failures=failures,
                    skipped=skipped,
                )

        return SearchOutcome(
            query=text,
            results=[],
            source=None,
            degraded=bool(failures),
            attempts=attempted,
            failures=failures,
            skipped=skipped,
        )

    async def _run_source(
        self,
        client: httpx.AsyncClient,
        source: SearchSource,
        query: str,
        max_results: int,
        api_key: str | None,
    ) -> list[SearchResult]:
        timeout = self._timeout_s
        if source.id == "tavily":
            return await _search_tavily(client, api_key or "", query, max_results, timeout)
        if source.id == "brave":
            return await _search_brave(client, api_key or "", query, max_results, timeout)
        if source.id == "exa":
            return await _search_exa(client, api_key or "", query, max_results, timeout)
        if source.id == "firecrawl":
            return await _search_firecrawl(client, api_key or "", query, max_results, timeout)
        if source.id == BUILTIN_SOURCE_ID:
            return await _search_builtin(client, query, max_results, timeout)
        raise SourceError("UNKNOWN_SOURCE", f"未知搜索源 {source.id}")

    # ---- 探测 ---------------------------------------------------------
    async def probe(self, source_id: str, query: str = "dev swarm desktop") -> ProbeResult:
        """对指定源发一次真实请求，返回延迟 + HTTP 状态 + 错误码。"""

        source = self._sources.get(str(source_id))
        if source is None:
            return ProbeResult(
                source_id=str(source_id),
                ok=False,
                latency_ms=0,
                error_code="UNKNOWN_SOURCE",
                message=f"未知搜索源 {source_id}",
            )
        if not self._enabled.get(source.id, True):
            return ProbeResult(
                source_id=source.id,
                ok=False,
                latency_ms=0,
                error_code="DISABLED",
                message="该搜索源已在设置中停用",
            )
        api_key: str | None = None
        if source.requires_key:
            api_key = self._api_key(source)
            if not api_key:
                return ProbeResult(
                    source_id=source.id,
                    ok=False,
                    latency_ms=0,
                    error_code="MISSING_KEY",
                    message="未配置 API Key（cred:search:%s）" % source.id,
                    had_key=False,
                )
        started = time.perf_counter()
        async with self._http() as client:
            try:
                results = await self._run_source(client, source, query, 3, api_key)
            except SourceError as exc:
                return ProbeResult(
                    source_id=source.id,
                    ok=False,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    status_code=exc.status_code,
                    error_code=exc.code,
                    message=exc.message,
                    had_key=bool(api_key),
                )
            except httpx.TimeoutException as exc:
                return ProbeResult(
                    source_id=source.id,
                    ok=False,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    error_code="TIMEOUT",
                    message=f"请求超时：{type(exc).__name__}",
                    had_key=bool(api_key),
                )
            except httpx.HTTPError as exc:
                return ProbeResult(
                    source_id=source.id,
                    ok=False,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    error_code="NETWORK_ERROR",
                    message=f"{type(exc).__name__}: {exc}",
                    had_key=bool(api_key),
                )
            except Exception as exc:
                return ProbeResult(
                    source_id=source.id,
                    ok=False,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    error_code="PARSE_ERROR",
                    message=f"{type(exc).__name__}: {exc}",
                    had_key=bool(api_key),
                )
        return ProbeResult(
            source_id=source.id,
            ok=bool(results),
            latency_ms=int((time.perf_counter() - started) * 1000),
            status_code=200,
            error_code="" if results else "EMPTY_RESULTS",
            message="" if results else "请求成功但未返回结果",
            result_count=len(results),
            had_key=bool(api_key),
        )

    # ---- 抓取 ---------------------------------------------------------
    async def fetch_url(
        self,
        url: str,
        format: str = "markdown",
        max_chars: int = DEFAULT_MAX_CHARS,
        *,
        role: str | None = None,
        permission: bool | None = None,
    ) -> FetchResult:
        """抓取网页并提取正文，按 ``max_chars`` 截断（绝不返回原始大 HTML）。"""

        self._check_permission(role, permission)
        if format not in ("markdown", "text"):
            raise ValueError("format 只支持 'markdown' 或 'text'")
        target = str(url or "").strip()
        parsed = urlparse(target)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return FetchResult(
                url=target,
                format=format,
                ok=False,
                error_code="INVALID_URL",
                message="只支持 http/https 绝对 URL",
            )
        limit = max(1, min(int(max_chars), MAX_CHARS_LIMIT))

        async with self._http() as client:
            try:
                async with client.stream(
                    "GET",
                    target,
                    timeout=self._timeout_s,
                    follow_redirects=True,
                    headers={"User-Agent": _USER_AGENT, "Accept": "text/html,application/xhtml+xml,text/plain,*/*;q=0.8"},
                ) as response:
                    final_url = str(response.url)
                    content_type = response.headers.get("content-type", "")
                    if response.status_code >= 400:
                        return FetchResult(
                            url=target,
                            final_url=final_url,
                            status_code=response.status_code,
                            content_type=content_type,
                            format=format,
                            ok=False,
                            error_code=f"HTTP_{response.status_code}",
                            message=f"目标站点返回 HTTP {response.status_code}",
                        )
                    body, capped = await _read_capped(response)
            except (httpx.TimeoutException, TimeoutError) as exc:
                return FetchResult(
                    url=target,
                    format=format,
                    ok=False,
                    error_code="TIMEOUT",
                    message=f"抓取超时：{type(exc).__name__}",
                )
            except httpx.HTTPError as exc:
                return FetchResult(
                    url=target,
                    format=format,
                    ok=False,
                    error_code="NETWORK_ERROR",
                    message=f"{type(exc).__name__}: {exc}",
                )

        return self._extract_page(
            target,
            final_url,
            content_type,
            body,
            capped=capped,
            format=format,
            max_chars=limit,
        )

    def _extract_page(
        self,
        url: str,
        final_url: str,
        content_type: str,
        body: bytes,
        *,
        capped: bool,
        format: str,
        max_chars: int,
    ) -> FetchResult:
        mime = (content_type or "").split(";")[0].strip().lower()
        is_html = "html" in mime or (not mime and body[:512].lstrip().lower().startswith((b"<!doctype", b"<html")))
        if mime and not is_html and not mime.startswith("text/") and mime not in (
            "application/json",
            "application/xml",
            "application/xhtml+xml",
        ):
            return FetchResult(
                url=url,
                final_url=final_url,
                status_code=200,
                content_type=content_type,
                format=format,
                bytes_fetched=len(body),
                ok=False,
                error_code="UNSUPPORTED_CONTENT_TYPE",
                message=f"不支持的内容类型：{mime or 'unknown'}",
            )

        text = _decode_body(body, content_type)
        title = ""
        engine = "raw"
        content = text
        if is_html:
            title, _ = extract_text_stdlib(text, format=format)
            extracted = _extract_with_trafilatura(text, final_url or url, format)
            if extracted:
                content, engine = extracted, "trafilatura"
            else:
                fallback_title, fallback = extract_text_stdlib(text, format=format)
                title = title or fallback_title
                content, engine = fallback, "stdlib"
        else:
            content = re.sub(r"\r\n?", "\n", text)

        if not str(content).strip():
            return FetchResult(
                url=url,
                final_url=final_url,
                status_code=200,
                content_type=content_type,
                title=title,
                format=format,
                bytes_fetched=len(body),
                engine=engine,
                ok=False,
                error_code="EXTRACT_EMPTY",
                message="正文提取为空（页面可能是脚本渲染或纯框架页）",
            )

        clipped = str(content).strip()
        truncated = len(clipped) > max_chars
        if truncated:
            clipped = clipped[:max_chars].rstrip()
        return FetchResult(
            url=url,
            final_url=final_url,
            status_code=200,
            content_type=content_type,
            title=title,
            content=clipped,
            format=format,
            truncated=truncated,
            bytes_fetched=len(body),
            chars=len(clipped),
            engine=engine,
            ok=True,
            error_code="",
            message="响应体超过字节上限，已截断读取" if capped else "",
        )


async def _read_capped(response: httpx.Response) -> tuple[bytes, bool]:
    """流式读取并在 ``MAX_FETCH_BYTES`` 处硬停，避免把整站资源读进内存。"""

    buffer = bytearray()
    capped = False
    async for chunk in response.aiter_bytes():
        if not chunk:
            continue
        remaining = MAX_FETCH_BYTES - len(buffer)
        if remaining <= 0:
            capped = True
            break
        if len(chunk) > remaining:
            buffer.extend(chunk[:remaining])
            capped = True
            break
        buffer.extend(chunk)
    return bytes(buffer), capped


def _decode_body(body: bytes, content_type: str) -> str:
    match = re.search(r"charset=([A-Za-z0-9._\-]+)", content_type or "", re.IGNORECASE)
    encodings = [match.group(1)] if match else []
    encodings.extend(["utf-8", "gb18030"])
    for encoding in encodings:
        try:
            return body.decode(encoding, errors="replace")
        except LookupError:
            continue
    return body.decode("utf-8", errors="replace")
