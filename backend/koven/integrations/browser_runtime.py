"""真实浏览器适配层：搜索档（``BrowserSearch``）与提取档（``BrowserFetch``）。

为什么单列一个模块（09 §2.3 / §3.3 的最后一档）：

* 搜索链的兜底是「打开真实搜索引擎结果页再抽结果」——API 源没配 Key、
  DuckDuckGo 被墙或被验证码拦下时，只有真浏览器还能给出人类能看到的结果；
* 提取链的兜底是「navigate 后取渲染后的 HTML」——SPA / 反爬页面的原始响应里
  根本没有正文，本地 ``trafilatura`` / stdlib 提取器再强也抽不出东西；
* Playwright 是**可选依赖**（``backend`` 的 ``browser`` extra），因此本模块与
  ``web_search`` 的分层契约保持一致：只依赖 stdlib + 惰性 import，
  未安装时由 :func:`get_browser_adapters` 返回 ``(None, None)``，调用方照常降级，
  **绝不让服务启动失败**。

实现要点：

* **协议用 duck typing**：本模块不 import ``web_search`` 里的 ``Protocol``（避免
  循环依赖与启动开销），只在真正构造结果时惰性 import ``SearchResult``；
  因此 :class:`PlaywrightSearch` / :class:`PlaywrightFetch` 天然满足
  ``BrowserSearch.search`` / ``BrowserFetch.fetch_html`` 的结构契约。
* **启动顺序固定为 chromium → chrome → msedge**（与 ``browser_server`` 一致），
  自带 Chromium 缺失时先自动执行 ``python -m playwright install chromium``
  （10 分钟上限），三条路都失败抛 :class:`BrowserUnavailable`。
* **浏览器按事件循环复用**：Playwright 的连接对象绑定在创建它的 loop 上，
  因此每个 loop 一份 Browser + Context（Cookie / 滚动位置在同档内保留），
  跨线程/跨 loop 调用不会互相踩踏。
* **失败一律结构化**：``BrowserUnavailable`` 带 ``code`` / ``hint``，
  ``web_search`` 路由层会把它翻译成 ``BROWSER_ERROR`` / ``TIMEOUT`` 并继续降级，
  不会把裸异常抛给 API 或工具层。
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import subprocess
import sys
import threading
import weakref
from typing import Any, Final
from urllib.parse import quote

from ..storage.runtime_settings import (
    DEFAULT_BROWSER_TIMEOUT_MS,
    browser_headless,
    browser_timeout_ms,
    load_runtime_config,
)

__all__ = [
    "BrowserUnavailable",
    "PlaywrightFetch",
    "PlaywrightSearch",
    "get_browser_adapters",
    "install_chromium",
    "playwright_available",
    "reset_browser_adapters",
]

_LOGGER: Final = logging.getLogger("koven.integrations.browser_runtime")

#: 单次导航/操作的默认超时。单一事实源在 ``storage.runtime_settings``
#: （``browser.timeout_s``，缺省 30s）；原来这里写 15s、``browser_server`` 写 30s，
#: 用户改配置两处都不生效——现在统一由配置驱动。
DEFAULT_TIMEOUT_MS: Final[int] = DEFAULT_BROWSER_TIMEOUT_MS
#: 自动下载 Chromium 的上限（与 ``browser_server`` 一致：10 分钟）。
INSTALL_TIMEOUT_S: Final[float] = 600.0
#: 搜索结果页等待「网络空闲」的宽限：Bing 有长连接，等太久反而白烧预算。
_NETWORK_IDLE_MS: Final[int] = 3_000
#: 摘要上限，避免把整页正文当 snippet 塞爆上下文。
_MAX_SNIPPET_CHARS: Final[int] = 600
#: 可复制的手动修复命令（出现在 ``BrowserUnavailable.hint`` 里）。
SETUP_BROWSER_COMMAND: Final[str] = "koven setup-browser"

#: 伪装成普通 Windows Chrome：无头 Chromium 默认 UA 带 ``HeadlessChrome``，
#: Bing / 百度会据此直接吐验证码页。
_USER_AGENT: Final[str] = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

#: 搜索/正文都不需要图片、媒体与字体：拦住它们能显著缩短首屏时间。
_BLOCKED_RESOURCE_TYPES: Final[frozenset[str]] = frozenset({"image", "media", "font"})

#: Bing 结果页：``li.b_algo`` 是稳定多年的自然结果块（广告在 ``li.b_ad``）。
_BING_SCRIPT: Final[str] = """
(() => {
  const items = [];
  for (const node of document.querySelectorAll('li.b_algo')) {
    const link = node.querySelector('h2 a[href]');
    if (!link) continue;
    const snippetNode = node.querySelector('.b_caption p, .b_snippet, p');
    items.push({
      title: (link.innerText || link.textContent || '').trim(),
      url: link.href || '',
      snippet: snippetNode ? (snippetNode.innerText || snippetNode.textContent || '').trim() : '',
    });
  }
  return items;
})()
"""

#: 百度结果页：真实 URL 常在容器的 ``mu`` 属性里，``href`` 只是跳转链接。
_BAIDU_SCRIPT: Final[str] = """
(() => {
  const items = [];
  const selector = '#content_left div.result, #content_left div.result-op, #content_left div.c-container';
  for (const node of document.querySelectorAll(selector)) {
    const link = node.querySelector('h3 a[href]');
    if (!link) continue;
    const snippetNode = node.querySelector('[class*="content-right"], .c-abstract, .c-span-last');
    const real = node.getAttribute('mu') || '';
    items.push({
      title: (link.innerText || link.textContent || '').trim(),
      url: real || link.href || '',
      snippet: snippetNode ? (snippetNode.innerText || snippetNode.textContent || '').trim() : '',
    });
  }
  return items;
})()
"""

#: 搜索引擎表：Bing 在前（DOM 稳定、无跳转链接），百度兜底（国内网络更易达）。
_SEARCH_ENGINES: Final[tuple[dict[str, str], ...]] = (
    {
        "id": "bing",
        "url": "https://www.bing.com/search?q={query}&count={count}&setlang=zh-hans",
        "script": _BING_SCRIPT,
    },
    {
        "id": "baidu",
        "url": "https://www.baidu.com/s?wd={query}&rn={count}",
        "script": _BAIDU_SCRIPT,
    },
)


class BrowserUnavailable(Exception):
    """浏览器不可用（未装 playwright / 三条引擎都起不来 / 渲染失败）。

    与 ``BrowserToolError`` 同形：带稳定 ``code`` 与可复制的 ``hint``，
    方便上层直接写进 ``SearchFailure`` / ``ExtractItem`` 的结构化原因里。
    """

    def __init__(self, message: str, *, code: str = "BROWSER_UNAVAILABLE", hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "hint": self.hint}


# ---------------------------------------------------------------------------
# 依赖探测与 Chromium 安装
# ---------------------------------------------------------------------------


def playwright_available() -> bool:
    """playwright 是否可 import（只查 spec，不真正 import，避免拖慢启动）。"""

    try:
        return importlib.util.find_spec("playwright") is not None
    except (ImportError, ValueError):  # 半损坏的安装 / 打包后缺少元数据
        return False


def _chromium_executable(playwright: Any) -> str:
    """Playwright 自带 Chromium 的可执行文件路径（取不到返回空串）。"""

    try:
        return str(playwright.chromium.executable_path or "")
    except Exception:  # noqa: BLE001 - 驱动侧异常不该让工具崩掉
        return ""


def install_chromium(*, timeout_s: float = INSTALL_TIMEOUT_S) -> tuple[bool, str]:
    """执行 ``python -m playwright install chromium``，返回 ``(是否成功, 说明)``。

    只在**首次缺浏览器二进制**时调用；进度与错误收进返回值并打到日志，
    不污染 Sidecar 的 stdout（那是 JSON-RPC 帧的通道）。
    """

    args = [sys.executable, "-m", "playwright", "install", "chromium"]
    _LOGGER.info("下载 Playwright Chromium：%s", " ".join(args))
    try:
        proc = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return False, f"Chromium 下载超时（>{int(timeout_s)} 秒）"
    except OSError as exc:
        return False, f"无法执行安装命令（{type(exc).__name__}: {exc}）"

    output = (proc.stdout or "").strip()
    if proc.returncode != 0:
        return False, f"Chromium 安装失败（exit={proc.returncode}）：{output[-800:] or '无输出'}"
    return True, "Chromium 安装完成"


# ---------------------------------------------------------------------------
# 浏览器宿主：每个事件循环一份 Browser + Context
# ---------------------------------------------------------------------------


class _BrowserHost:
    """惰性启动并复用浏览器；同一 loop 内所有适配器共享 Cookie 与进程。"""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._install_task: asyncio.Task[tuple[bool, str]] | None = None
        #: 实际使用的引擎：chromium（自带）/ chrome / msedge（系统兜底）。
        self.engine = ""
        #: 实际生效的超时（毫秒），首次启动浏览器时按 ``browser.timeout_s`` 解析。
        self.timeout_ms = DEFAULT_TIMEOUT_MS
        #: 实际生效的无头模式，随启动参数一起决定（日志/测试据此判断配置是否生效）。
        self.headless = True

    async def page(self) -> Any:
        """开一个新标签页（调用方负责 ``await page.close()``）。"""

        async with self._lock:
            await self._ensure_browser()
            page = await self._context.new_page()
            page.set_default_timeout(self.timeout_ms)
            page.set_default_navigation_timeout(self.timeout_ms)
            return page

    async def aclose(self) -> None:
        """关闭浏览器（测试 / 进程优雅退出用；失败不影响调用方）。"""

        async with self._lock:
            for closeable in (self._context, self._browser):
                try:
                    if closeable is not None:
                        await closeable.close()
                except Exception:  # noqa: BLE001
                    pass
            self._context = None
            self._browser = None
            if self._playwright is not None:
                try:
                    await self._playwright.stop()
                except Exception:  # noqa: BLE001
                    pass
                self._playwright = None

    # -- 生命周期 -----------------------------------------------------------
    def _apply_runtime_config(self) -> None:
        """把 ``browser.headless`` / ``browser.timeout_s`` 解析到本 host（启动前一次）。"""

        config = load_runtime_config()
        self.timeout_ms = browser_timeout_ms(config)
        self.headless = browser_headless(config)

    async def _ensure_browser(self) -> None:
        if self._playwright is None:
            try:
                from playwright.async_api import async_playwright
            except ImportError as exc:  # 理论上调用方已用 playwright_available 拦过
                raise BrowserUnavailable(
                    "未安装 playwright（可选依赖），浏览器档不可用",
                    hint=(
                        'pip install -e "backend[browser]" 后执行 '
                        f"`{SETUP_BROWSER_COMMAND}`；"
                        "或设置 PLAYWRIGHT_BROWSERS_PATH 指向已有的浏览器目录"
                    ),
                ) from exc
            self._playwright = await async_playwright().start()
        if self._browser is None or not self._browser.is_connected():
            # 配置在「真正启动浏览器」这一刻读取：改了 config.yaml 重启即生效，
            # 未启动时零成本（不读盘、不探测 shell）。
            self._apply_runtime_config()
            self._browser, self.engine = await self._launch(self._playwright)
            self._context = await self._browser.new_context(
                user_agent=_USER_AGENT,
                locale="zh-CN",
                viewport={"width": 1366, "height": 900},
                extra_http_headers={
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                },
            )
            self._context.set_default_timeout(self.timeout_ms)
            self._context.set_default_navigation_timeout(self.timeout_ms)
            # 图片/媒体/字体与正文无关，拦住可显著缩短首屏（搜索页尤其明显）。
            try:
                await self._context.route("**/*", _abort_heavy_resources)
            except Exception:  # noqa: BLE001 - 路由失败只是变慢，不该阻断
                _LOGGER.debug("注册资源拦截路由失败，继续按默认策略加载", exc_info=True)
            _LOGGER.info("Playwright 浏览器就绪（engine=%s）", self.engine)

    async def _launch(self, playwright: Any) -> tuple[Any, str]:
        """自带 Chromium（缺失则自动下载）→ 系统 Chrome → 系统 Edge。"""

        browsers_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
        # "0" 是 Playwright 的特殊值（装进包内），不是真实目录，不能当路径校验。
        if browsers_path and browsers_path != "0":
            from pathlib import Path

            candidate = Path(browsers_path).expanduser()
            if candidate.exists() and not candidate.is_dir():
                raise BrowserUnavailable(
                    f"PLAYWRIGHT_BROWSERS_PATH 不是目录：{browsers_path}",
                    hint=(
                        f"修正环境变量，或执行 `{SETUP_BROWSER_COMMAND}` 重新下载 Chromium；"
                        "也可把 ms-playwright 浏览器目录随安装包一起分发"
                    ),
                )

        install_note = ""
        executable = _chromium_executable(playwright)
        if not executable or not os.path.exists(executable):
            install_note = await self._ensure_chromium_installed()

        attempts: tuple[tuple[str, dict[str, Any]], ...] = (
            ("chromium", {"headless": self.headless}),
            ("chrome", {"headless": self.headless, "channel": "chrome"}),
            ("msedge", {"headless": self.headless, "channel": "msedge"}),
        )
        failures: list[str] = []
        for engine, kwargs in attempts:
            try:
                browser = await playwright.chromium.launch(**kwargs)
            except Exception as exc:  # noqa: BLE001 - 逐个候选降级，最后统一报错
                detail = (str(exc).strip().splitlines() or [""])[0][:160]
                failures.append(f"{engine}: {type(exc).__name__}: {detail}")
                continue
            _LOGGER.info(
                "browser → engine=%s headless=%s timeout=%sms (browser.* from config.yaml)",
                engine,
                str(self.headless).lower(),
                self.timeout_ms,
            )
            return browser, engine

        message = "无法启动浏览器（" + "；".join(failures) + "）"
        if install_note:
            message = f"{message}；自动安装结果：{install_note}"
        raise BrowserUnavailable(
            message,
            hint=(
                f"在终端执行 `{SETUP_BROWSER_COMMAND}` 重新下载 Chromium，"
                "或安装 Microsoft Chrome / Edge 后重试"
            ),
        )

    async def _ensure_chromium_installed(self) -> str:
        """首次缺 Chromium 时自动下载；重复调用复用同一个后台任务。

        ``asyncio.shield`` 保证上层 15s 超时被取消时下载不被掐断——否则下次
        调用会从头再下一遍。安装结果写进返回值，由 :meth:`_launch` 汇总报错。
        """

        if self._install_task is None or self._install_task.done():
            self._install_task = asyncio.create_task(asyncio.to_thread(install_chromium))
        try:
            ok, note = await asyncio.shield(self._install_task)
        except asyncio.CancelledError:
            # 上层超时取消：下载继续在后台跑，下次调用直接复用结果。
            _LOGGER.warning("等待 Chromium 安装时被取消，下载仍在后台继续")
            raise
        _LOGGER.info("%s", note)
        if not ok:
            _LOGGER.warning("自带 Chromium 不可用，回退系统 Chrome / Edge：%s", note)
        return note


async def _abort_heavy_resources(route: Any) -> None:
    """只放行文档/脚本/样式/XHR，拦掉图片、媒体与字体。"""

    try:
        if route.request.resource_type in _BLOCKED_RESOURCE_TYPES:
            await route.abort()
        else:
            await route.continue_()
    except Exception:  # noqa: BLE001 - 页面已关闭时路由回调会抛错
        pass


#: 每个事件循环一份 host；WeakKeyDictionary 让 loop 被回收时自动摘掉条目。
_HOSTS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _BrowserHost]" = (
    weakref.WeakKeyDictionary()
)
_HOSTS_LOCK: Final = threading.Lock()


def _get_host() -> _BrowserHost:
    loop = asyncio.get_running_loop()
    with _HOSTS_LOCK:
        host = _HOSTS.get(loop)
        if host is None:
            host = _BrowserHost()
            _HOSTS[loop] = host
        return host


# ---------------------------------------------------------------------------
# 搜索档
# ---------------------------------------------------------------------------


def _clip(text: str, limit: int = _MAX_SNIPPET_CHARS) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def _is_result_url(url: str) -> bool:
    if not url.startswith(("http://", "https://")):
        return False
    # Bing 的站内跳转链接（/ck/a?...）对调用方没有价值。
    lowered = url.lower()
    return not ("bing.com/ck/" in lowered or "www.bing.com/ck" in lowered)


def _to_results(rows: Any, limit: int) -> list[Any]:
    """把页面抽出的字典收敛成 ``SearchResult``（惰性 import，避免循环依赖）。"""

    if not isinstance(rows, list):
        return []
    from .web_search import SearchResult  # 局部 import：本模块不在导入期依赖 web_search

    out: list[SearchResult] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "").strip()
        title = _clip(str(row.get("title") or ""), 300)
        if not title or not _is_result_url(url) or url in seen:
            continue
        seen.add(url)
        out.append(
            SearchResult(
                title=title,
                url=url,
                snippet=_clip(str(row.get("snippet") or "")),
                source="browser",
            )
        )
        if len(out) >= limit:
            break
    return out


def _default_timeout_ms(value: int | None) -> int:
    """浏览器默认超时：显式入参优先，否则取 ``browser.timeout_s``。

    夹到 1s..600s（与 ``BrowserConfig.timeout_s`` 的 schema 上界一致），
    调用方传垃圾值也只回落默认值，不抛异常。
    """

    if value is None:
        value = browser_timeout_ms(load_runtime_config())
    try:
        return max(1_000, min(int(value), 600_000))
    except (TypeError, ValueError):
        _LOGGER.warning("browser timeout=%r is not an integer, using default", value)
        return DEFAULT_TIMEOUT_MS


class PlaywrightSearch:
    """``BrowserSearch`` 的真实实现：打开 Bing / 百度结果页并抽标题、链接、摘要。

    返回 ``list[SearchResult]``（``source="browser"``）；页面能打开但抽不出结果时
    返回空列表，让路由层记 ``EMPTY_RESULTS``；只有浏览器本身起不来才抛
    :class:`BrowserUnavailable`。
    """

    def __init__(self, *, timeout_ms: int | None = None) -> None:
        self._timeout_ms = _default_timeout_ms(timeout_ms)

    async def search(self, query: str, max_results: int = 8) -> list[Any]:
        text = str(query or "").strip()
        if not text:
            return []
        limit = max(1, min(int(max_results), 50))
        errors: list[str] = []
        for engine in _SEARCH_ENGINES:
            try:
                rows = await self._search_engine(engine, text, limit)
            except BrowserUnavailable:
                raise  # 浏览器起不来：直接交给上层记 BROWSER_UNAVAILABLE
            except Exception as exc:  # noqa: BLE001 - 单家搜索页失败只降级到下一家
                detail = (str(exc).strip().splitlines() or [""])[0][:160]
                errors.append(f"{engine['id']}: {type(exc).__name__}: {detail}")
                _LOGGER.warning("浏览器搜索 %s 失败：%s", engine["id"], detail)
                continue
            results = _to_results(rows, limit)
            if results:
                _LOGGER.info("浏览器搜索命中：engine=%s count=%s", engine["id"], len(results))
                return results
            _LOGGER.info("浏览器搜索 %s 未解析出结果，尝试下一家", engine["id"])
        if errors and len(errors) >= len(_SEARCH_ENGINES):
            raise BrowserUnavailable("所有搜索引擎结果页均打不开：" + "；".join(errors))
        return []

    async def _search_engine(self, engine: dict[str, str], query: str, limit: int) -> Any:
        url = engine["url"].format(query=quote(query, safe=""), count=limit)
        page = await _get_host().page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=self._timeout_ms)
            try:
                await page.wait_for_load_state("networkidle", timeout=_NETWORK_IDLE_MS)
            except Exception:  # noqa: BLE001 - 长连接页面等不到空闲是常态
                pass
            return await page.evaluate(engine["script"])
        finally:
            try:
                await page.close()
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------
# 提取档
# ---------------------------------------------------------------------------


class PlaywrightFetch:
    """``BrowserFetch`` 的真实实现：navigate 后取渲染完成的 HTML / innerText。

    返回 ``(html, final_url)`` 二元组——路由层会用本地提取器再抽一次正文，
    因此这里保留 HTML 结构（标题层级、列表、表格）而不是直接返回纯文本；
    页面确实没有 HTML 时才退回 ``document.body.innerText``。
    """

    def __init__(self, *, timeout_ms: int | None = None) -> None:
        self._timeout_ms = _default_timeout_ms(timeout_ms)

    async def fetch_html(self, url: str, *, timeout_ms: int | None = None) -> tuple[str, str]:
        target = str(url or "").strip()
        if not target.startswith(("http://", "https://")):
            raise BrowserUnavailable("浏览器渲染只支持 http/https 绝对 URL", code="INVALID_URL")
        timeout = _default_timeout_ms(timeout_ms or self._timeout_ms)
        page = await _get_host().page()
        try:
            await page.goto(target, wait_until="domcontentloaded", timeout=timeout)
            # SPA：给异步渲染留一点时间；等不到网络空闲不算失败。
            try:
                await page.wait_for_load_state("networkidle", timeout=min(5_000, timeout))
            except Exception:  # noqa: BLE001
                pass
            # 懒加载页面：先滚到底再取内容，正文才完整。
            try:
                await page.evaluate(
                    "() => window.scrollTo(0, document.body ? document.body.scrollHeight : 0)"
                )
            except Exception:  # noqa: BLE001
                pass
            final_url = str(getattr(page, "url", "") or target)
            html = await page.content()
            if not str(html or "").strip():
                html = await page.evaluate("document.body ? document.body.innerText : ''")
            return str(html or ""), final_url
        except BrowserUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一翻译成结构化错误
            name = type(exc).__name__
            detail = (str(exc).strip().splitlines() or [""])[0][:200]
            code = "TIMEOUT" if "Timeout" in name else "NAV_FAILED"
            raise BrowserUnavailable(
                f"浏览器渲染失败（{name}: {detail}）",
                code=code,
                hint="确认 URL 可访问且未被反爬拦截；可稍后重试或改用其它提取源",
            ) from None
        finally:
            try:
                await page.close()
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------
# 生产注入入口
# ---------------------------------------------------------------------------

_ADAPTERS_LOCK: Final = threading.Lock()
_ADAPTERS: tuple[PlaywrightSearch | None, PlaywrightFetch | None] | None = None


def get_browser_adapters() -> tuple[PlaywrightSearch | None, PlaywrightFetch | None]:
    """返回 ``(browser_search, browser_fetch)``；playwright 未装时返回 ``(None, None)``。

    只构造轻量对象，**不启动浏览器**（真正启动在第一次 ``search`` / ``fetch_html``
    时发生），因此可以安全地在每个路由构造处调用；结果进程内缓存一次，
    避免每次请求都探测依赖并重复刷 warning。
    """

    global _ADAPTERS
    with _ADAPTERS_LOCK:
        if _ADAPTERS is None:
            if playwright_available():
                _ADAPTERS = (PlaywrightSearch(), PlaywrightFetch())
                _LOGGER.info("浏览器档已注入（search + web_extract 降级链末档，惰性启动）")
            else:
                _ADAPTERS = (None, None)
                _LOGGER.warning(
                    "未安装 playwright 可选依赖：search 的 browser 档与 web_extract 的浏览器渲染"
                    '均不可用（其余降级链照常工作）。安装：pip install -e "backend[browser]" '
                    f"后执行 `{SETUP_BROWSER_COMMAND}`"
                )
        return _ADAPTERS


def reset_browser_adapters() -> None:
    """清空适配器缓存（测试，或运行期装好 playwright 后想立即生效时调用）。"""

    global _ADAPTERS
    with _ADAPTERS_LOCK:
        _ADAPTERS = None
