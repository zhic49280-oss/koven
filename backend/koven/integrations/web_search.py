"""联网搜索路由与正文提取抓取（05 P3-05 / 09 §2–§3）。

对外入口::

    results = await router.search("rust async runtime", max_results=8)
    page = await router.fetch_url("https://example.com/post", max_chars=20_000)
    items = await router.extract_urls(["https://a.example", "https://b.example"], 15_000)

设计契约（05 P3-05 两条防敷衍红线 + 04 D6 + 09 降级链）：

1. **零配置可用**：没有配置任何 API Key 时，优先级链末尾的 ``builtin``
   （DuckDuckGo HTML + ``httpx``）仍然能返回结果；任何一家 429 / 5xx / 超时 /
   解析失败都只记录结构化原因并降级到下一个源，**全部失败返回空列表**而不是
   裸异常。``search_detailed`` 额外返回完整降级轨迹供 UI/日志使用。
   09 §2.3 的顺序是「配置主源 → 其余有 Key 源 → builtin → browser」，
   浏览器档通过可注入的 :class:`BrowserSearch` 协议提供；未注入时记
   ``BROWSER_UNAVAILABLE`` 并跳过，绝不假装可用。
2. **禁止把原始 2MB HTML 塞爆上下文**：``fetch_url`` 先按字节上限流式读取，
   再优先用可选依赖 ``trafilatura`` 抽正文；未安装时回退到 stdlib
   ``html.parser`` 提取器（两条路径都有测试）。输出按 ``max_chars`` 截断并标记
   ``truncated=True``，``<script>/<style>/<nav>/<header>/<footer>`` 等一律剔除。
3. **多 URL 提取独立降级**：``extract_urls`` 按「显式/首选官方接口
   （firecrawl→tavily→exa）→ local（``fetch_url``）→ browser（可注入
   :class:`BrowserFetch`）」逐 URL 降级，单个 URL 失败不影响其他 URL；正文超过
   ``char_limit`` 时保留头尾各一半、中间插入「省略 N 字符」标记（N 按裁剪前
   真实字数计算，结果严格不超预算），全文落 ``<cache>/extract/<sha1>.<md|txt>``
   并在返回项的 ``full_text_path`` 里给出路径，``char_count`` 保留原长。

角色权限：``verifier`` 默认禁用搜索。权限判定是**同步回调**注入（本层不能
import ``roles``），生产由 ``api/search.py`` 读 ``RoleProfile.tool_overrides``
里 ``web_search`` 开关后传入；直接调用方不传时按内置默认（verifier 拒绝）执行，
未开启一律抛 :class:`SearchForbidden`（``code='SEARCH_FORBIDDEN'``）。

分层：``integrations``（第 1 层）只 import ``storage`` / ``schemas``；凭据库通过
:class:`CredentialStore` 协议（``has`` / ``get``）注入，Key 引用固定为
``cred:search:<id>``（与 ``providers/vault.py`` 的 ref 规则一致）。
"""

from __future__ import annotations

import asyncio
import hashlib
import html as _html
import json
import logging
import os
import re
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Final, Protocol, runtime_checkable
from urllib.parse import parse_qs, urlparse

import httpx

from ..storage.config_store import ConfigStore
from ..storage.paths import AppPaths
from ..storage.runtime_settings import (
    browser_timeout_s,
    extract_char_limit,
    load_runtime_config,
)
from .managed_tools import ManagedToolError
from .search_registry import NOUS_TOKEN_REF

try:  # 可选依赖：``pip install -e ".[search]"`` 才安装，绝不能变成必装。
    import trafilatura as _trafilatura
except ImportError:  # pragma: no cover - 取决于本地安装的可选组
    _trafilatura = None  # type: ignore[assignment]

__all__ = [
    "BUILTIN_SOURCE_ID",
    "BrowserFetch",
    "BrowserSearch",
    "CredentialStore",
    "DEFAULT_EXTRACT_CHARS",
    "DEFAULT_MAX_CHARS",
    "DEFAULT_MAX_RESULTS",
    "EXTRACT_ENGINE_ORDER",
    "ExtractItem",
    "FetchResult",
    "MANAGED_EXTRACT_ENGINES",
    "MANAGED_SOURCE_ID",
    "MANAGED_SOURCE",
    "MAX_EXTRACT_URLS",
    "MAX_FETCH_BYTES",
    "MIN_EXTRACT_CHARS",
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
    "default_extract_chars",
    "default_sources",
    "extract_text_stdlib",
    "has_trafilatura",
    "trafilatura_version",
]

_LOGGER: Final = logging.getLogger("koven.integrations.web_search")

#: 单次搜索默认返回条数（05 P3-05）。
DEFAULT_MAX_RESULTS: Final[int] = 8
#: 抓取正文默认字符预算（05 P3-05 红线：不得塞回原始 2MB HTML）。
DEFAULT_MAX_CHARS: Final[int] = 20_000
#: 字符预算上限：与 ``web.extract.char_limit`` 的配置上界一致（500k），
#: 即使调用方/配置传了更大的值也不允许超过它。
MAX_CHARS_LIMIT: Final[int] = 500_000
#: 抓取时最多读取的原始字节数（远小于 2MB 的典型“塞爆”体积，但足够覆盖文章页）。
MAX_FETCH_BYTES: Final[int] = 3 * 1024 * 1024
#: 单个源的默认超时（秒）；连接与读取分别设限，避免半开连接挂死 Sidecar。
DEFAULT_TIMEOUT_S: Final[float] = 15.0
#: 09 §3：搜索各档的单独超时——API 源 10s、builtin 8s、browser 15s。
SEARCH_TIMEOUTS: Final[dict[str, float]] = {
    "tavily": 10.0,
    "brave": 10.0,
    "exa": 10.0,
    "firecrawl": 10.0,
    # 托管网关多一跳（Nous → vendor），给足 20s，仍受全局 timeout 夹紧。
    "nous": 20.0,
    "builtin": 8.0,
    "browser": 15.0,
}


def browser_stage_timeout_s() -> float:
    """浏览器搜索档的整体预算：不低于 ``config.browser.timeout_s``。

    没有这条，用户把 ``browser.timeout_s`` 调到 60s 时，本档仍会在 15s 被
    ``asyncio.wait_for`` 掐断——配置看着生效、实际被外层截断，正是这次要修的毛病。
    读配置失败时回落 ``SEARCH_TIMEOUTS["browser"]``。
    """

    try:
        return max(SEARCH_TIMEOUTS["browser"], float(browser_timeout_s(load_runtime_config())))
    except Exception:  # noqa: BLE001 - 预算解析失败不该阻断搜索
        return SEARCH_TIMEOUTS["browser"]


#: 正文提取默认字符预算（09 §3.1：web_extract 的 char_limit 默认 15000）。
DEFAULT_EXTRACT_CHARS: Final[int] = 15_000


def default_extract_chars() -> int:
    """未显式传预算时的生效值：``config.yaml`` 的 ``web.extract.char_limit``。

    读配置失败（文件坏了/DPAPI 不可用）→ ``DEFAULT_EXTRACT_CHARS``，绝不把配置
    错误升级成抓取失败。显式入参永远优先，本函数只负责「没传时用什么」。
    """

    try:
        return extract_char_limit(load_runtime_config())
    except Exception:  # noqa: BLE001 - 预算解析失败不该阻断抓取
        return DEFAULT_EXTRACT_CHARS


#: 一次 ``extract_urls`` 最多接受的 URL 数（09 §3.1 的 schema 上限）。
MAX_EXTRACT_URLS: Final[int] = 5
#: 提取档顺序：有 Key 的官方接口在前，本地提取兜底，浏览器渲染最后。
EXTRACT_ENGINE_ORDER: Final[tuple[str, ...]] = ("firecrawl", "tavily", "exa")
#: 摘要字段上限，避免某家返回整页正文当 snippet。
_MAX_SNIPPET_CHARS: Final[int] = 600
#: web_extract 头尾截断的最小预算：低于此值夹紧而不是报错，保证
#: 「头 + 省略标记 + 尾」一定放得下（工具层 schema 的下限更高，为 500）。
MIN_EXTRACT_CHARS: Final[int] = 64
#: 头尾截断标记；``omitted`` 是裁剪前正文里未进入结果的真实字符数。
_OMIT_MARKER_TEMPLATE: Final[str] = "\n\n（中间省略 {omitted} 字符）\n\n"
#: SPA 判定阈值：正文少于这么多字符且 HTML 里 ``<script>`` 占比高时降级到浏览器。
_SPA_MIN_CHARS: Final[int] = 200

#: 托管订阅源 id（搜索走 Perplexity 网关，提取走 Firecrawl 网关）。
MANAGED_SOURCE_ID: Final[str] = "nous"
#: 显式选择 ``extract.engine=nous`` 时也走托管 Firecrawl 网关。
MANAGED_EXTRACT_ENGINES: Final[tuple[str, ...]] = ("nous",)

BUILTIN_SOURCE_ID: Final[str] = "builtin"
SEARCH_SOURCE_IDS: Final[tuple[str, ...]] = (
    "tavily",
    "brave",
    "exa",
    "firecrawl",
    MANAGED_SOURCE_ID,
    "builtin",
)

#: 订阅源元数据：``requires_key=False``（没有 Key 概念），但必须已登录才进链。
#: priority 45 位于所有自带 Key 的源之后、builtin 之前——用户自己的 Key 优先。
#: （实例化放在 :class:`SearchSource` 定义之后，见下方 ``MANAGED_SOURCE``。）

_USER_AGENT: Final[str] = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Koven/0.1 Safari/537.36"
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


#: 订阅托管源（真正实例化）：只在路由器拿到 ``managed`` 客户端时加入源表，
#: ``default_sources()`` 仍保持「五家固定 + builtin 兜底」的历史契约。
MANAGED_SOURCE: Final[SearchSource] = SearchSource(
    MANAGED_SOURCE_ID,
    "Nous 订阅网关",
    "managed",
    priority=45,
    requires_key=False,
    homepage="https://portal.nousresearch.com",
    note="用 Nous 订阅登录态调用托管网关（Perplexity 搜索 / Firecrawl 提取）。",
)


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
    #: 09 §2.2 的结构化降级轨迹：每档一条 ``{source, ok, count, latency_ms, ...}``。
    #: 旧的 ``attempts``（字符串列表，只含真正发起请求的源）保持不变以兼容既有调用方。
    attempt_details: list[dict[str, Any]] = field(default_factory=list)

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
            "attempt_details": [dict(item) for item in self.attempt_details],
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


class ExtractItem(dict[str, Any]):
    """单个 URL 的提取结果（``dict`` 子类：``item["engine"]`` 与 ``item.engine`` 都可用）。

    字段固定为：``url`` / ``final_url`` / ``ok`` / ``engine`` / ``chars`` /
    ``char_count`` / ``truncated`` / ``full_text_path`` / ``error_code`` /
    ``title`` / ``content`` / ``format`` / ``status_code`` / ``bytes_fetched`` /
    ``message``。``chars`` 是可见正文长度，``char_count`` 是裁剪前原长。
    直接是 dict，因此可以原样放进工具 ``meta`` 并 JSON 序列化。
    """

    __slots__ = ()

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:  # 属性访问拼错时按 Python 惯例抛 AttributeError
            raise AttributeError(name) from exc

    def to_dict(self) -> dict[str, Any]:
        return dict(self)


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


@runtime_checkable
class BrowserSearch(Protocol):
    """浏览器搜索档的可注入协议（09 §2.4）。

    生产实现由 Playwright 打开 bing/百度并抽取 ``li.b_algo`` / ``div.result``；
    测试注入返回固定 ``SearchResult`` 的假对象即可，路由层不关心实现细节。
    未注入时该档记 ``BROWSER_UNAVAILABLE`` 并跳过。
    """

    async def search(self, query: str, max_results: int = DEFAULT_MAX_RESULTS) -> Sequence[Any]: ...


@runtime_checkable
class BrowserFetch(Protocol):
    """浏览器提取档的可注入协议（09 §3.3 最后一档）。

    返回值支持三种形状，方便真实适配器与 mock：

    1. ``(html, final_url)`` 二元组：路由层再用本地提取器抽正文；
    2. ``html`` 字符串：``final_url`` 取入参 URL；
    3. :class:`FetchResult`：直接采用（``engine`` 会改写为 ``browser``）。
    """

    async def fetch_html(self, url: str, *, timeout_ms: int = 15_000) -> Any: ...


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


#: 托管网关错误码 → 搜索降级链用的 SourceError code（保留可判定的语义）。
_MANAGED_SOURCE_CODES: Final[dict[str, str]] = {
    "MANAGED_NO_TOKEN": "NO_TOKEN",
    "MANAGED_AUTH_FAILED": "AUTH_FAILED",
    "MANAGED_NOT_ENTITLED": "NOT_ENTITLED",
    "MANAGED_RATE_LIMITED": "RATE_LIMITED",
    "MANAGED_TIMEOUT": "TIMEOUT",
    "MANAGED_NETWORK_ERROR": "NETWORK_ERROR",
    "MANAGED_PARSE_ERROR": "PARSE_ERROR",
    "MANAGED_BACKEND_UNSUPPORTED": "NOT_ENTITLED",
    "MANAGED_EXTRACT_EMPTY": "EXTRACT_EMPTY",
}


def _source_error_from_managed(exc: ManagedToolError) -> SourceError:
    """把托管通道错误翻译成降级链的 ``SourceError``（保留上游状态码）。"""

    return SourceError(
        _MANAGED_SOURCE_CODES.get(exc.code, exc.code),
        exc.message,
        status_code=exc.http_status,
    )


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


def _coerce_browser_results(raw: Sequence[Any], limit: int) -> list[SearchResult]:
    """把浏览器档的返回值收敛成 ``SearchResult``（允许 mock 返回 dict）。"""

    out: list[SearchResult] = []
    if raw is None:
        return out
    if isinstance(raw, (SearchResult, Mapping)):
        raw = [raw]  # 允许适配器直接返回单个结果
    for item in raw:
        result: SearchResult | None
        if isinstance(item, SearchResult):
            result = item if item.source else replace(item, source="browser")
        elif isinstance(item, Mapping):
            result = _result_from_mapping("browser", item)
        else:
            result = None
        if result is None or not result.url.startswith(("http://", "https://")):
            continue
        out.append(result)
        if len(out) >= limit:
            break
    return out


def _clip_extract_head_tail(text: str, limit: int) -> tuple[str, int]:
    """把超预算正文裁成「头 + 省略标记 + 尾」，返回 ``(可见正文, 省略字符数)``。

    裁剪判定和省略数都基于裁剪前的真实正文长度；头尾各占剩余预算的一半
    （奇数时尾部多 1 个字符，尽量保住结尾的结论）。标记里的 N 是原正文中
    未进入结果的字符数，因此 ``len(可见正文) <= limit`` 严格成立。
    """

    length = len(text)
    if length <= limit:
        return text, 0

    # 先按「省略数 = 原长 - 预算」估标记长度；N 的位数变化（99→100）会反过来
    # 影响可用预算，循环最多几轮即可收敛。
    omitted = length - limit
    for _ in range(6):
        marker = _OMIT_MARKER_TEMPLATE.format(omitted=omitted)
        room = limit - len(marker)
        if room < 2:
            # 预算低于「标记 + 头尾各 1 字符」：夹紧到硬下限，绝不报错。
            limit = len(marker) + 2
            room = 2
        next_omitted = length - room
        if next_omitted == omitted:
            break
        omitted = next_omitted
    else:  # 位数极端跳变时按最终标记硬夹紧，保证仍不超限
        marker = _OMIT_MARKER_TEMPLATE.format(omitted=omitted)
        room = 2
        omitted = length - room
        marker = _OMIT_MARKER_TEMPLATE.format(omitted=omitted)

    head_len = room // 2
    tail_len = room - head_len
    head = text[:head_len]
    tail = text[-tail_len:] if tail_len else ""
    return head + marker + tail, omitted


def _make_extract_item(
    url: str,
    *,
    ok: bool,
    engine: str,
    error_code: str = "",
    message: str = "",
    format: str = "markdown",
    title: str = "",
    final_url: str = "",
    status_code: int | None = None,
    bytes_fetched: int = 0,
    content: str = "",
    truncated: bool = False,
    full_text_path: str = "",
    char_count: int | None = None,
) -> ExtractItem:
    """构造一个字段固定的 ``ExtractItem``（09 §3.2 的每 URL 一段）。"""

    visible = content or ""
    return ExtractItem(
        url=url,
        final_url=final_url or url,
        ok=bool(ok),
        engine=engine,
        chars=len(visible),
        # 裁剪前真实字数：未截断时等于可见长度，截断时保留原长供 UI/审计。
        char_count=len(visible) if char_count is None else int(char_count),
        truncated=bool(truncated),
        full_text_path=full_text_path,
        error_code=error_code,
        message=message,
        title=title,
        content=content,
        format=format,
        status_code=status_code,
        bytes_fetched=bytes_fetched,
    )


def _degradable_extract_error(status_code: int | None, code: str) -> bool:
    """09 §3.3 的降级判定：只有反爬/限流/上游炸与 SPA 空正文才换下一档。

    ``HTTP_404``、非法 URL、超时一律如实报错，避免无脑重试白烧配额。
    """

    # SPA/空正文优先判定：``fetch_url`` 的 EXTRACT_EMPTY 带 status_code=200，
    # 不能因为“HTTP 200”就当成不可降级。
    if code in ("EXTRACT_EMPTY", "PARSE_ERROR"):
        return True
    if status_code is not None:
        return status_code in (403, 429) or status_code >= 500
    return False


async def _extract_firecrawl(
    client: httpx.AsyncClient, api_key: str, url: str, timeout: float
) -> tuple[str, str, str, int]:
    """``POST /v1/scrape`` → ``data.markdown``。"""

    response = await client.post(
        "https://api.firecrawl.dev/v1/scrape",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"url": url, "formats": ["markdown"], "onlyMainContent": True},
        timeout=timeout,
    )
    if response.status_code >= 400:
        raise _status_error(response)
    payload = _json_body(response)
    data = payload.get("data")
    if not isinstance(data, Mapping):
        raise SourceError("PARSE_ERROR", "Firecrawl 响应缺少 data 对象")
    content = str(data.get("markdown") or data.get("content") or "").strip()
    metadata = data.get("metadata")
    meta = metadata if isinstance(metadata, Mapping) else {}
    title = str(meta.get("title") or "").strip()
    final_url = str(meta.get("sourceURL") or meta.get("url") or url).strip() or url
    if not content:
        raise SourceError("EXTRACT_EMPTY", "Firecrawl 未返回正文")
    return content, title, final_url, int(response.status_code)


async def _extract_tavily(
    client: httpx.AsyncClient, api_key: str, url: str, timeout: float
) -> tuple[str, str, str, int]:
    """``POST /extract`` → ``results[].raw_content``。"""

    response = await client.post(
        "https://api.tavily.com/extract",
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
        json={"urls": [url], "extract_depth": "basic"},
        timeout=timeout,
    )
    if response.status_code >= 400:
        raise _status_error(response)
    payload = _json_body(response)
    results = payload.get("results")
    if not isinstance(results, list) or not results:
        raise SourceError("EXTRACT_EMPTY", "Tavily 未返回任何提取结果")
    first = results[0] if isinstance(results[0], Mapping) else {}
    content = str(first.get("raw_content") or first.get("content") or "").strip()
    if not content:
        raise SourceError("EXTRACT_EMPTY", "Tavily 未返回正文")
    return (
        content,
        str(first.get("title") or "").strip(),
        str(first.get("url") or url).strip() or url,
        int(response.status_code),
    )


async def _extract_exa(
    client: httpx.AsyncClient, api_key: str, url: str, timeout: float
) -> tuple[str, str, str, int]:
    """``POST /contents`` → ``results[].text``。"""

    response = await client.post(
        "https://api.exa.ai/contents",
        headers={"x-api-key": api_key, "Content-Type": "application/json"},
        json={"urls": [url], "text": True},
        timeout=timeout,
    )
    if response.status_code >= 400:
        raise _status_error(response)
    payload = _json_body(response)
    results = payload.get("results")
    if not isinstance(results, list) or not results:
        raise SourceError("EXTRACT_EMPTY", "Exa 未返回任何提取结果")
    first = results[0] if isinstance(results[0], Mapping) else {}
    content = str(first.get("text") or "").strip()
    if not content:
        raise SourceError("EXTRACT_EMPTY", "Exa 未返回正文")
    return (
        content,
        str(first.get("title") or "").strip(),
        str(first.get("url") or url).strip() or url,
        int(response.status_code),
    )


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
        primary: str | None = None,
        extract_engine: str | None = None,
        browser_search: BrowserSearch | None = None,
        browser_fetch: BrowserFetch | None = None,
        cache_dir: str | os.PathLike[str] | None = None,
        managed: Any | None = None,
    ) -> None:
        self._vault = vault
        self._client = client
        self._sources: dict[str, SearchSource] = {s.id: s for s in (sources or default_sources())}
        # 托管通道：拿到客户端才把 ``nous`` 加进源表（未接线时源表保持原样，
        # source_status / 优先级链也不会凭空多出一条永远失败的源）。
        self._managed = managed
        if managed is not None:
            self._sources.setdefault(MANAGED_SOURCE.id, MANAGED_SOURCE)
        self._priority = tuple(priority) if priority else ()
        self._enabled = dict(enabled or {})
        self._permission = permission
        self._role_overrides = {str(k).lower(): bool(v) for k, v in (role_overrides or {}).items()}
        self._timeout_s = max(1.0, float(timeout_s))
        self._log = logger or _LOGGER
        # 09 §2.3：配置里显式选中的主源（search.json 的 provider）排最前。
        self._primary = str(primary or "").strip()
        # 09 §3.3：显式指定提取引擎时听用户的，否则按有 Key 的官方源排序。
        self._extract_engine = str(extract_engine or "").strip().lower()
        # 浏览器档为可注入协议：未注入时记 BROWSER_UNAVAILABLE，绝不假装可用。
        self._browser_search = browser_search
        self._browser_fetch = browser_fetch
        # 超长正文的落盘根目录；None 表示用 ``AppPaths().cache_dir``（惰性创建）。
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None

    # ---- 构造 ---------------------------------------------------------
    @classmethod
    def from_config(
        cls,
        config: Mapping[str, Any] | None = None,
        *,
        paths: AppPaths | str | None = None,
        **kwargs: Any,
    ) -> "WebSearchRouter":
        """从 ``config/search.json`` 读取 ``provider`` / ``priority`` / ``enabled``。

        ``paths`` 非空且未显式给 ``config`` 时自行读 ``search.json``；格式::

            {"provider": "firecrawl",            # 主源（09 §2.3 的 primary）
             "priority": ["brave", "tavily"],    # 其余有 Key 源的顺序
             "enabled": {"exa": false},
             "extract": {"engine": "tavily"}}    # 可选：显式提取引擎
        """
        data: Mapping[str, Any] = config or {}
        if config is None and paths is not None:
            data = ConfigStore(paths).read("search.json")
        priority = data.get("priority")
        enabled = data.get("enabled")
        extract_cfg = data.get("extract")
        extract_engine = data.get("extract_engine")
        if not extract_engine and isinstance(extract_cfg, Mapping):
            extract_engine = extract_cfg.get("engine")
        kwargs.setdefault("primary", data.get("provider"))
        kwargs.setdefault("extract_engine", extract_engine)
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

    def _search_order(self) -> list[SearchSource]:
        """09 §2.3 的降级顺序：主源 → 其余有 Key 源 → builtin（browser 单独一档）。

        ``ordered_sources`` 已经处理了 ``priority`` 配置与「未列出的源排后面」，
        这里只做两件事：把显式主源提到最前；把 ``builtin`` 固定排在有 Key 的源
        之后（它永远可用，不能让配置顺序把它挤到 API 源前面白打 401）。
        """

        ordered = [s for s in self.ordered_sources() if s.id != "browser"]
        keyed = [s for s in ordered if s.id != BUILTIN_SOURCE_ID]
        builtin = next((s for s in ordered if s.id == BUILTIN_SOURCE_ID), None)
        if self._primary == BUILTIN_SOURCE_ID:
            # 用户显式把 builtin 设成主源时听用户的。
            return ([builtin] if builtin is not None else []) + keyed
        if self._primary:
            primary = next((s for s in keyed if s.id == self._primary), None)
            if primary is not None:
                keyed.remove(primary)
                keyed.insert(0, primary)
        return keyed + ([builtin] if builtin is not None else [])

    def _source_timeout(self, source_id: str) -> float:
        """09 §2.3 的分档超时；未知源退回构造时的全局超时。"""

        return min(self._timeout_s, SEARCH_TIMEOUTS.get(source_id, self._timeout_s))

    def _has_key(self, source: SearchSource) -> bool:
        if self._vault is None:
            return False
        ref = NOUS_TOKEN_REF if source.id == MANAGED_SOURCE_ID else _cred_ref(source.id)
        try:
            return bool(self._vault.has(ref))
        except Exception:  # 保险库不可用（DPAPI 解密失败等）按“未配置”处理
            return False

    def _api_key(self, source: SearchSource) -> str | None:
        if self._vault is None:
            return None
        ref = NOUS_TOKEN_REF if source.id == MANAGED_SOURCE_ID else _cred_ref(source.id)
        try:
            value = self._vault.get(ref)
        except Exception:
            return None
        return value or None

    def _managed_ready(self) -> bool:
        """托管通道是否可路由（只检查 token，不联网、不猜权益）。"""

        if self._managed is None:
            return False
        try:
            return bool(self._managed.ready())
        except Exception:  # 托管客户端坏掉时按「不可用」处理
            self._log.warning("托管网关 ready() 失败，按不可用处理", exc_info=True)
            return False

    def route_for(self, source: SearchSource) -> tuple[str, str]:
        """``(channel, reason)``：``direct`` / ``managed`` / ``unavailable``。

        规则与 :func:`koven.integrations.managed_tools.decide_route` 同源：
        用户自己的 Key 优先；没有 Key 的 Firecrawl 回落到订阅网关。
        """

        if source.id == MANAGED_SOURCE_ID:
            return ("managed", "subscription") if self._managed_ready() else ("unavailable", "NO_TOKEN")
        has_key = self._has_key(source)
        if source.id == BUILTIN_SOURCE_ID:
            return "direct", "no_key_required"
        if has_key:
            return "direct", "user_key"
        if source.id == "firecrawl" and self._managed_ready():
            return "managed", "user_key_missing"
        return "unavailable", "MISSING_KEY"

    def source_status(self) -> list[dict[str, Any]]:
        """``GET /search/sources`` 的数据源：配置状态 + 是否参与优先级链。"""

        out: list[dict[str, Any]] = []
        for source in self.ordered_sources():
            has_key = self._has_key(source)
            enabled = self._enabled.get(source.id, True)
            if not enabled:
                available, reason = False, "DISABLED"
            else:
                channel, route_reason = self.route_for(source)
                available = channel != "unavailable"
                reason = "" if available else route_reason
            item = source.to_dict()
            item.update(
                {
                    "enabled": enabled,
                    "has_key": has_key,
                    "available": available,
                    "reason": reason,
                    # 观测用：这个源本轮会走官方接口还是订阅网关。
                    "channel": self.route_for(source)[0],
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

        stages = self._search_order()
        attempted: list[str] = []
        failures: list[SearchFailure] = []
        skipped: list[dict[str, str]] = []
        hit_latency_ms = 0
        used_source: str | None = None
        used_count = 0
        async with self._http() as client:
            for index, source in enumerate(stages):
                if not self._enabled.get(source.id, True):
                    skipped.append({"source": source.id, "reason": "DISABLED"})
                    continue
                channel, route_reason = self.route_for(source)
                if channel == "unavailable":
                    skipped.append({"source": source.id, "reason": route_reason})
                    continue
                api_key: str | None = None
                if channel == "direct" and source.requires_key:
                    api_key = self._api_key(source)
                    if not api_key:  # 理论不可达（route_for 已判过）；保守再挡一次
                        skipped.append({"source": source.id, "reason": "MISSING_KEY"})
                        continue

                attempted.append(source.id)
                started = time.perf_counter()
                try:
                    results = await self._run_source(
                        client, source, text, limit, api_key, managed=channel == "managed"
                    )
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
                hit_latency_ms = int((time.perf_counter() - started) * 1000)
                used_source = source.id
                used_count = len(results[:limit])
                return SearchOutcome(
                    query=text,
                    results=list(results[:limit]),
                    source=source.id,
                    # 09 §2.3：有源真的失败过才算「降级命中」；零配置时 builtin 是
                    # 正常档（中间那些 API 源只是缺 Key 被跳过，不是失败），不该标降级。
                    degraded=bool(failures),
                    attempts=attempted,
                    failures=failures,
                    skipped=skipped,
                    attempt_details=self._attempt_trace(
                        stages, attempted, failures, skipped, used_source, used_count, hit_latency_ms
                    ),
                )

        # ---- 09 §2.3 最后一档：浏览器（无 Key 兜底，可注入） ----
        browser_started = time.perf_counter()
        if self._browser_search is None:
            # 未注入不写进 ``skipped``（那是“配置态”语义），只在结构化轨迹里记
            # BROWSER_UNAVAILABLE，避免污染老调用方的 skipped 契约。
            self._log.info("browser 搜索档不可用（未注入 BrowserSearch），跳过")
        else:
            attempted.append("browser")
            browser_results: list[SearchResult] = []
            try:
                raw_results = await asyncio.wait_for(
                    self._browser_search.search(text, limit),
                    timeout=browser_stage_timeout_s(),
                )
                browser_results = _coerce_browser_results(raw_results, limit)
            except (asyncio.TimeoutError, TimeoutError) as exc:
                elapsed = int((time.perf_counter() - browser_started) * 1000)
                failures.append(
                    SearchFailure(
                        source="browser",
                        code="TIMEOUT",
                        message=f"浏览器搜索超时：{type(exc).__name__}",
                        latency_ms=elapsed,
                    )
                )
                self._log.warning("browser 搜索超时（%sms）", elapsed)
            except Exception as exc:  # 浏览器适配器异常同样只降级不冒泡
                elapsed = int((time.perf_counter() - browser_started) * 1000)
                failures.append(
                    SearchFailure(
                        source="browser",
                        code="BROWSER_ERROR",
                        message=f"{type(exc).__name__}: {exc}",
                        latency_ms=elapsed,
                    )
                )
                self._log.warning("browser 搜索失败（%sms）：%s", elapsed, exc)
            if browser_results:
                elapsed = int((time.perf_counter() - browser_started) * 1000)
                self._log.info("search degraded: 由 browser 兜底命中 %s 条结果", len(browser_results))
                return SearchOutcome(
                    query=text,
                    results=list(browser_results[:limit]),
                    source="browser",
                    degraded=True,
                    attempts=attempted,
                    failures=failures,
                    skipped=skipped,
                    attempt_details=self._attempt_trace(
                        stages, attempted, failures, skipped, "browser", len(browser_results[:limit]), elapsed
                    ),
                )
            if not any(item.source == "browser" for item in failures):
                failures.append(
                    SearchFailure(
                        source="browser",
                        code="EMPTY_RESULTS",
                        message="浏览器搜索页未解析出任何结果",
                        latency_ms=int((time.perf_counter() - browser_started) * 1000),
                    )
                )

        return SearchOutcome(
            query=text,
            results=[],
            source=None,
            degraded=bool(failures),
            attempts=attempted,
            failures=failures,
            skipped=skipped,
            attempt_details=self._attempt_trace(
                stages, attempted, failures, skipped, None, 0, 0
            ),
        )

    def _attempt_trace(
        self,
        stages: Sequence[SearchSource],
        attempted: Sequence[str],
        failures: Sequence[SearchFailure],
        skipped: Sequence[Mapping[str, str]],
        used_source: str | None,
        used_count: int,
        used_latency_ms: int,
    ) -> list[dict[str, Any]]:
        """把本轮的跳过/失败/命中整理成 09 §2.2 的结构化 attempts（每档一条）。"""

        failure_by_source = {item.source: item for item in failures}
        skip_by_source = {str(item.get("source")): str(item.get("reason") or "") for item in skipped}
        details: list[dict[str, Any]] = []
        for source_id in [pair.id for pair in stages] + ["browser"]:
            entry: dict[str, Any] = {
                "source": source_id,
                "ok": False,
                "count": 0,
                "latency_ms": 0,
                "status": "skipped",
                "error_code": "",
                "message": "",
            }
            if source_id in attempted:
                failure = failure_by_source.get(source_id)
                if failure is not None:
                    entry.update(
                        {
                            "status": "failed",
                            "error_code": failure.code,
                            "message": failure.message,
                            "latency_ms": failure.latency_ms,
                        }
                    )
                else:
                    entry.update(
                        {
                            "ok": source_id == used_source,
                            "count": used_count if source_id == used_source else 0,
                            "latency_ms": used_latency_ms if source_id == used_source else 0,
                            "status": "ok" if source_id == used_source else "failed",
                            "error_code": "" if source_id == used_source else "UNKNOWN",
                        }
                    )
            elif source_id in skip_by_source:
                reason = skip_by_source[source_id]
                # 09 §2.3 规则 2：未配置 Key 记 SKIPPED_NO_KEY，不算失败。
                entry.update(
                    {
                        "status": "skipped",
                        "error_code": "SKIPPED_NO_KEY" if reason == "MISSING_KEY" else reason,
                        "message": reason,
                    }
                )
            elif source_id == "browser":
                # 浏览器档未注入：仍然在轨迹里留一条 BROWSER_UNAVAILABLE。
                entry.update(
                    {
                        "status": "skipped",
                        "error_code": "BROWSER_UNAVAILABLE",
                        "message": "未注入 BrowserSearch",
                    }
                )
            else:
                continue
            details.append(entry)
        return details

    async def _run_source(
        self,
        client: httpx.AsyncClient,
        source: SearchSource,
        query: str,
        max_results: int,
        api_key: str | None,
        *,
        managed: bool = False,
    ) -> list[SearchResult]:
        timeout = self._source_timeout(source.id)
        if managed:
            return await self._run_managed_search(client, source, query, max_results, timeout)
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

    async def _run_managed_search(
        self,
        client: httpx.AsyncClient,
        source: SearchSource,
        query: str,
        max_results: int,
        timeout: float,
    ) -> list[SearchResult]:
        """走订阅网关：``nous`` 用 Perplexity，``firecrawl`` 用 Firecrawl 代理。"""

        if self._managed is None:  # 构造后客户端被换掉/清空
            raise SourceError("NO_TOKEN", "托管网关未接线（没有 token）")
        try:
            if source.id == MANAGED_SOURCE_ID:
                raw = await asyncio.wait_for(
                    self._managed.search(query, max_results, client=client), timeout=timeout
                )
            elif source.id == "firecrawl":
                raw = await asyncio.wait_for(
                    self._managed.search_vendor("firecrawl", query, max_results, client=client),
                    timeout=timeout,
                )
            else:  # pragma: no cover - route_for 只会给出上面两种
                raise SourceError("MANAGED_BACKEND_UNSUPPORTED", f"托管网关不代理 {source.id}")
        except asyncio.TimeoutError as exc:
            raise SourceError("TIMEOUT", "托管网关搜索超时") from exc
        except ManagedToolError as exc:
            raise _source_error_from_managed(exc) from exc
        results: list[SearchResult] = []
        for item in raw or []:
            parsed = _result_from_mapping(source.id, item)
            if parsed is not None:
                results.append(parsed)
            if len(results) >= max_results:
                break
        return results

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
        channel, route_reason = self.route_for(source)
        if channel == "unavailable":
            return ProbeResult(
                source_id=source.id,
                ok=False,
                latency_ms=0,
                error_code=route_reason,
                message=(
                    "未登录 Nous Portal（nous:access_token）"
                    if route_reason == "NO_TOKEN"
                    else "未配置 API Key（cred:search:%s）" % source.id
                ),
                had_key=False,
            )
        if channel == "direct" and source.requires_key:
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
                results = await self._run_source(
                    client, source, query, 3, api_key, managed=channel == "managed"
                )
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
        max_chars: int | None = None,
        *,
        role: str | None = None,
        permission: bool | None = None,
    ) -> FetchResult:
        """抓取网页并提取正文，按 ``max_chars`` 截断（绝不返回原始大 HTML）。

        ``max_chars=None`` 时取 ``config.yaml`` 的 ``web.extract.char_limit``
        （默认 15000）；显式入参照旧优先。
        """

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
        budget = max_chars if max_chars is not None else default_extract_chars()
        limit = max(1, min(int(budget), MAX_CHARS_LIMIT))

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

    # ---- 多 URL 提取（09 §3） -----------------------------------------
    def _api_key_for(self, engine_id: str) -> str | None:
        """按引擎 id 取 Key；``sources`` 没登记该 id 时临时构造一个源元数据。"""

        source = self._sources.get(engine_id)
        if source is None:
            source = SearchSource(engine_id, engine_id, "api", priority=90, requires_key=True)
        return self._api_key(source)

    def _pick_extract_engine(self) -> str:
        """09 §3.3 的选择规则：显式指定 > 第一个有 Key 的官方源 > 订阅网关 > local。"""

        if self._extract_engine in EXTRACT_ENGINE_ORDER:
            # 显式指定但没 Key 时下面会在 extract_urls 里降级到 local/托管。
            return self._extract_engine
        if self._extract_engine in MANAGED_EXTRACT_ENGINES:
            return MANAGED_SOURCE_ID
        if self._extract_engine == "local":
            return "local"
        for engine_id in EXTRACT_ENGINE_ORDER:
            if self._api_key_for(engine_id):
                return engine_id
        if self._managed_ready():
            return MANAGED_SOURCE_ID
        return "local"

    async def extract_urls(
        self,
        urls: Sequence[str] | str,
        char_limit: int | None = None,
        format: str = "markdown",
        *,
        role: str | None = None,
        permission: bool | None = None,
    ) -> list[ExtractItem]:
        """批量提取正文（1..5 个 URL），单 URL 失败不影响其他 URL。

        降级链（09 §3.3）：显式/首选官方接口 → local（``fetch_url`` 本地提取）
        → browser（可注入 ``BrowserFetch``，未注入记 ``BROWSER_UNAVAILABLE``）。
        超过 ``char_limit`` 的全文落 ``<cache>/extract/<sha1>.<md|txt>``，
        返回项里的 ``full_text_path`` 可供后续 ``read_file`` 继续读。
        """

        self._check_permission(role, permission)
        if format not in ("markdown", "text"):
            raise ValueError("format 只支持 'markdown' 或 'text'")
        budget = char_limit if char_limit is not None else default_extract_chars()
        limit = max(MIN_EXTRACT_CHARS, min(int(budget), MAX_CHARS_LIMIT))
        if isinstance(urls, str):
            raw_urls: Sequence[Any] = [urls]
        elif urls is None:
            raw_urls = []
        else:
            raw_urls = list(urls)
        targets = [str(item).strip() for item in raw_urls if str(item or "").strip()]
        if not targets:
            raise ValueError("urls 不能为空")
        # 09 §3.1：schema 上限 5，路由层再兜一次，避免被直接调用时打爆配额。
        targets = targets[:MAX_EXTRACT_URLS]

        engine = self._pick_extract_engine()
        api_key: str | None = None
        managed = engine in MANAGED_EXTRACT_ENGINES
        if engine in EXTRACT_ENGINE_ORDER:
            api_key = self._api_key_for(engine)
            if not api_key:
                # 用户自己的 Firecrawl Key 优先；没有 Key 才回落到订阅网关。
                if engine == "firecrawl" and self._managed_ready():
                    managed, engine = True, MANAGED_SOURCE_ID
                    self._log.info("提取引擎 firecrawl 未配置 Key，改用 Nous 托管网关")
                else:
                    self._log.info("提取引擎 %s 未配置 Key，降级到 local", engine)
                    engine = "local"
        elif managed and not self._managed_ready():
            self._log.info("提取引擎 nous 未登录，降级到 local")
            engine = "local"

        items: list[ExtractItem] = []
        async with self._http() as client:
            for target in targets:
                try:
                    items.append(
                        await self._extract_one(
                            client, target, engine, api_key, limit, format, managed=managed
                        )
                    )
                except Exception as exc:  # 单 URL 的意外异常也不能中断整批
                    self._log.warning("提取 %s 时未预期异常：%s", target, exc, exc_info=True)
                    items.append(
                        _make_extract_item(
                            target,
                            ok=False,
                            engine="none",
                            error_code="EXTRACT_FAILED",
                            message=f"{type(exc).__name__}: {exc}",
                            format=format,
                        )
                    )
        return items

    async def _extract_one(
        self,
        client: httpx.AsyncClient,
        target: str,
        engine: str,
        api_key: str | None,
        limit: int,
        format: str,
        *,
        managed: bool = False,
    ) -> ExtractItem:
        """单个 URL 的提取：官方接口/订阅网关 → local → browser，按 09 §3.3 判定是否降级。"""

        parsed = urlparse(target)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return _make_extract_item(
                target,
                ok=False,
                engine="none",
                error_code="INVALID_URL",
                message="只支持 http/https 绝对 URL",
                format=format,
            )

        if managed or (engine in EXTRACT_ENGINE_ORDER and api_key):
            try:
                if managed:
                    content, title, final_url, status_code = await self._extract_managed(client, target)
                else:
                    content, title, final_url, status_code = await self._run_extract_api(
                        client, engine, target, api_key or ""
                    )
                return self._finish_extract(
                    target,
                    content,
                    title=title,
                    final_url=final_url or target,
                    status_code=status_code,
                    engine=engine,
                    bytes_fetched=len(content.encode("utf-8")),
                    limit=limit,
                    format=format,
                )
            except SourceError as exc:
                code = f"HTTP_{exc.status_code}" if exc.status_code else exc.code
                if not _degradable_extract_error(exc.status_code, exc.code):
                    return _make_extract_item(
                        target,
                        ok=False,
                        engine=engine,
                        error_code=code,
                        message=exc.message,
                        format=format,
                        status_code=exc.status_code,
                    )
                self._log.warning(
                    "提取引擎 %s 失败（%s）：%s；降级到 local", engine, code, exc.message
                )
            except (httpx.TimeoutException, TimeoutError) as exc:
                # 09 §3.3：超时不属于「换一档就能拿到」的情况，如实报错。
                return _make_extract_item(
                    target,
                    ok=False,
                    engine=engine,
                    error_code="TIMEOUT",
                    message=f"提取超时：{type(exc).__name__}",
                    format=format,
                )
            except httpx.HTTPError as exc:
                return _make_extract_item(
                    target,
                    ok=False,
                    engine=engine,
                    error_code="NETWORK_ERROR",
                    message=f"{type(exc).__name__}: {exc}",
                    format=format,
                )

        # ---- local 档：复用 fetch_url 的流式读取 + trafilatura/stdlib 提取 ----
        local = await self.fetch_url(
            target, format=format, max_chars=MAX_CHARS_LIMIT, permission=True
        )
        if local.ok:
            return self._finish_extract(
                target,
                local.content,
                title=local.title,
                final_url=local.final_url or target,
                status_code=local.status_code,
                engine="local",
                bytes_fetched=local.bytes_fetched,
                limit=limit,
                format=format,
            )
        if not _degradable_extract_error(local.status_code, local.error_code):
            return _make_extract_item(
                target,
                ok=False,
                engine=local.engine or "local",
                error_code=local.error_code or "EXTRACT_FAILED",
                message=local.message,
                format=format,
                status_code=local.status_code,
                bytes_fetched=local.bytes_fetched,
            )
        self._log.warning(
            "local 提取失败（%s），尝试浏览器渲染：%s", local.error_code, target
        )

        # ---- browser 档：显式注入才可用，绝不假装成功 ----
        if self._browser_fetch is None:
            return _make_extract_item(
                target,
                ok=False,
                engine="none",
                error_code="BROWSER_UNAVAILABLE",
                message="本地提取失败且未注入浏览器（BrowserFetch），无法渲染该页面",
                format=format,
                status_code=local.status_code,
                bytes_fetched=local.bytes_fetched,
            )
        try:
            rendered = await asyncio.wait_for(
                self._browser_fetch.fetch_html(target, timeout_ms=15_000), timeout=15.0
            )
            page = self._browser_page(target, rendered, format=format)
        except (asyncio.TimeoutError, TimeoutError) as exc:
            return _make_extract_item(
                target,
                ok=False,
                engine="browser",
                error_code="TIMEOUT",
                message=f"浏览器渲染超时：{type(exc).__name__}",
                format=format,
            )
        except Exception as exc:
            return _make_extract_item(
                target,
                ok=False,
                engine="browser",
                error_code="BROWSER_ERROR",
                message=f"{type(exc).__name__}: {exc}",
                format=format,
            )
        if not page.ok:
            return _make_extract_item(
                target,
                ok=False,
                engine="browser",
                error_code=page.error_code or "EXTRACT_FAILED",
                message=page.message,
                format=format,
                status_code=page.status_code,
                bytes_fetched=page.bytes_fetched,
            )
        return self._finish_extract(
            target,
            page.content,
            title=page.title,
            final_url=page.final_url or target,
            status_code=page.status_code,
            engine="browser",
            bytes_fetched=page.bytes_fetched,
            limit=limit,
            format=format,
        )

    async def _run_extract_api(
        self, client: httpx.AsyncClient, engine: str, url: str, api_key: str
    ) -> tuple[str, str, str, int]:
        """调用官方提取接口，返回 ``(正文, 标题, final_url, HTTP 状态)``。"""

        timeout = self._source_timeout(engine)
        if engine == "firecrawl":
            return await _extract_firecrawl(client, api_key, url, timeout)
        if engine == "tavily":
            return await _extract_tavily(client, api_key, url, timeout)
        if engine == "exa":
            return await _extract_exa(client, api_key, url, timeout)
        raise SourceError("UNKNOWN_ENGINE", f"未知提取引擎 {engine}")

    async def _extract_managed(
        self, client: httpx.AsyncClient, url: str
    ) -> tuple[str, str, str, int]:
        """订阅网关提取（Firecrawl 代理）：``(正文, 标题, final_url, HTTP 状态)``。"""

        if self._managed is None:
            raise SourceError("NO_TOKEN", "托管网关未接线（没有 token）")
        try:
            item = await asyncio.wait_for(
                self._managed.extract(url, client=client),
                timeout=self._source_timeout(MANAGED_SOURCE_ID),
            )
        except asyncio.TimeoutError as exc:
            raise SourceError("TIMEOUT", "托管网关提取超时") from exc
        except ManagedToolError as exc:
            raise _source_error_from_managed(exc) from exc
        return (
            str(item.get("content") or ""),
            str(item.get("title") or ""),
            str(item.get("final_url") or url),
            int(item.get("status") or 200),
        )

    def _browser_page(
        self, url: str, rendered: Any, *, format: str
    ) -> FetchResult:
        """把 ``BrowserFetch`` 的三种返回形状统一成 :class:`FetchResult`。"""

        if isinstance(rendered, FetchResult):
            return replace(rendered, engine="browser")
        html_text = ""
        final_url = url
        if isinstance(rendered, tuple) and rendered:
            html_text = str(rendered[0] or "")
            if len(rendered) > 1:
                final_url = str(rendered[1] or url)
        elif isinstance(rendered, str):
            html_text = rendered
        else:
            raise ValueError(f"BrowserFetch.fetch_html 返回类型不支持：{type(rendered).__name__}")
        if not html_text.strip():
            return FetchResult(
                url=url,
                final_url=final_url,
                format=format,
                engine="browser",
                ok=False,
                error_code="BROWSER_EMPTY",
                message="浏览器渲染后页面为空",
            )
        page = self._extract_page(
            url,
            final_url,
            "text/html",
            html_text.encode("utf-8", "replace"),
            capped=False,
            format=format,
            max_chars=MAX_CHARS_LIMIT,
        )
        return replace(page, engine="browser")

    def _finish_extract(
        self,
        url: str,
        content: str,
        *,
        title: str,
        final_url: str,
        status_code: int | None,
        engine: str,
        bytes_fetched: int,
        limit: int,
        format: str,
    ) -> ExtractItem:
        """收口：超预算时头尾各半并落盘全文，返回 ``chars``/``char_count``。

        截断判定只看 ``len(full) > limit``（裁剪前真实字数）；``chars`` 是最终
        可见长度，``char_count`` 始终是原正文长度。
        """

        full = str(content or "").strip()
        char_count = len(full)
        truncated = char_count > limit
        visible, _omitted = _clip_extract_head_tail(full, limit)
        full_text_path = self._persist_full_text(full, format) if truncated else ""
        return _make_extract_item(
            url,
            ok=True,
            engine=engine,
            error_code="",
            message="",
            format=format,
            title=title,
            final_url=final_url,
            status_code=status_code,
            bytes_fetched=bytes_fetched,
            content=visible,
            truncated=truncated,
            full_text_path=full_text_path,
            char_count=char_count,
        )

    def _persist_full_text(self, content: str, format: str) -> str:
        """超长正文落 ``<cache>/extract/<sha1>.<md|txt>``；失败只降级不报错。"""

        try:
            base = self._cache_dir if self._cache_dir is not None else AppPaths().cache_dir
            folder = Path(base) / "extract"
            folder.mkdir(parents=True, exist_ok=True)
            suffix = "md" if format == "markdown" else "txt"
            digest = hashlib.sha1(content.encode("utf-8")).hexdigest()
            path = folder / f"{digest}.{suffix}"
            path.write_text(content, encoding="utf-8")
            return str(path)
        except Exception as exc:  # 落盘失败不能把提取结果也弄丢
            self._log.warning("全文落盘失败（本次仍返回截断正文）：%s", exc)
            return ""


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
