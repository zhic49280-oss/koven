"""内置 ``browser-builtin`` MCP Server（Playwright 异步 API，可选依赖）。

为什么单列一条「内置浏览器」：

* 精选目录里的 ``playwright`` 条目走 ``npx @playwright/mcp``，干净 Windows 沙箱
  没有 Node 就连不上；本条目复用**随包 Python**，只要 playwright 可选依赖与浏览器
  二进制齐备即可用；
* 同一进程内复用**一个 Browser + 一个 Page**：模型连续点击/输入/截图时不会每次
  重开浏览器，行为与真实浏览一致（Cookie、滚动位置都保留）；
* 所有失败都返回结构化 ``error_code``（``TIMEOUT`` / ``NAV_FAILED`` /
  ``BROWSER_UNAVAILABLE`` / ``INVALID_ARGUMENT`` / ``SCRIPT_NOT_ALLOWED``），
  绝不把异常抛回 stdio 循环。

运行：``python -m koven.integrations.builtin_mcp.browser_server``

依赖说明（playwright 是**可选依赖**，写进 ``pyproject.toml`` 的 ``browser`` extra）::

    pip install -e "backend[browser]"   # 装 Python 包（不含浏览器二进制）
    koven setup-browser                 # 下载 Playwright 自带 Chromium（首次启动也会自动装）

浏览器二进制目录优先取环境变量 ``PLAYWRIGHT_BROWSERS_PATH``（打包侧把 ms-playwright
一起分发时用）；启动哪个引擎由 ``config.yaml`` 的 ``browser.engine`` 决定（与
``integrations/browser_runtime.py`` 共用 ``integrations/browser_engine.py``）：
``auto`` = 自带 Chromium → 系统 Chrome → Edge；``chromium`` 只认自带（缺失时自动
``python -m playwright install chromium``，进度打 stderr，超时 10 分钟）；``chrome`` /
``msedge`` 只用系统通道，装不上才回落 ``auto``。``meta`` 里同时给出 ``engine``（实际）、
``requested_engine`` 与 ``engine_fallback_reason``，回落绝不静默。所有候选都失败则返回
``BROWSER_UNAVAILABLE`` 与可复制命令 ``koven setup-browser``。
"""

from __future__ import annotations

import asyncio
import atexit
import concurrent.futures
import json
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any, Final

from ._stdio import ToolSpec, serve
from ..browser_engine import (
    BrowserLaunchFailed,
    format_launch_line,
    launch_browser,
)
from ...storage.runtime_settings import (
    DEFAULT_BROWSER_TIMEOUT_MS,
    browser_engine,
    browser_headless,
    browser_timeout_ms,
    describe_runtime_settings,
    load_runtime_config,
)

__all__ = ["EVAL_ALLOWLIST", "build_tools", "install_chromium", "main"]

SERVER_NAME: Final[str] = "koven-browser"
VERSION: Final[str] = "0.1.0"

#: 单次操作的默认超时（毫秒）。单一事实源在 ``storage.runtime_settings``
#: （``browser.timeout_s``，缺省 30s）；``browser_runtime`` 用同一个常量。
DEFAULT_TIMEOUT_MS: Final[int] = DEFAULT_BROWSER_TIMEOUT_MS
MIN_TIMEOUT_MS: Final[int] = 1_000
#: 与 ``BrowserConfig.timeout_s`` 的上界（600s）对齐，避免配置调大了却被这里夹回去。
MAX_TIMEOUT_MS: Final[int] = 600_000
#: 后台事件循环的兜底宽限：Playwright 自己会先按 timeout_ms 抛超时。
LOOP_GUARD_SLACK_S: Final[float] = 10.0

DEFAULT_SNAPSHOT_CHARS: Final[int] = 8_000
MIN_SNAPSHOT_CHARS: Final[int] = 200
MAX_SNAPSHOT_CHARS: Final[int] = 200_000

WAIT_UNTIL_CHOICES: Final[tuple[str, ...]] = ("load", "domcontentloaded", "networkidle", "commit")
ALLOWED_SCHEMES: Final[tuple[str, ...]] = ("http://", "https://", "file://", "about:")
SCREENSHOT_DIR: Final[Path] = Path.home() / "cache" / "screenshots"

#: 自动下载 Chromium 的上限（用户要求 10 分钟）。
INSTALL_TIMEOUT_S: Final[float] = 600.0
#: 可复制的手动修复命令（出现在 BROWSER_UNAVAILABLE 的 hint 里）。
SETUP_BROWSER_COMMAND: Final[str] = "koven setup-browser"

#: ``browser_eval`` 的脚本白名单：只允许这些固定表达式，杜绝任意脚本执行。
EVAL_ALLOWLIST: Final[dict[str, str]] = {
    "title": "document.title",
    "url": "location.href",
    "ready_state": "document.readyState",
    "text_length": "document.body ? document.body.innerText.length : 0",
    "html_length": "document.documentElement ? document.documentElement.outerHTML.length : 0",
    "links": "Array.from(document.querySelectorAll('a[href]')).slice(0, 50).map((a) => a.href)",
    "forms": "({ forms: document.forms.length, inputs: document.querySelectorAll('input,textarea,select').length })",
    "viewport": "({ width: window.innerWidth, height: window.innerHeight })",
    "scroll": "({ x: window.scrollX, y: window.scrollY, height: document.documentElement.scrollHeight })",
}


class BrowserToolError(Exception):
    """带 ``error_code`` 的工具级错误（由 handler 转成 JSON，不抛给 stdio 循环）。"""

    __slots__ = ("code", "message", "hint")

    def __init__(self, code: str, message: str, *, hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"ok": False, "error_code": self.code, "message": self.message}
        if self.hint:
            payload["hint"] = self.hint
        return payload


def _classify(exc: BaseException, action: str, *, default_code: str) -> BrowserToolError:
    """把 Playwright 异常翻译成结构化错误码；超时一律 ``TIMEOUT``。"""
    if isinstance(exc, BrowserToolError):
        return exc
    name = type(exc).__name__
    detail = (str(exc).strip().splitlines() or [""])[0][:400]
    if "Timeout" in name or "timeout" in detail.lower():
        return BrowserToolError(
            "TIMEOUT",
            f"{action} 超时（{detail or name}）",
            hint="调大 timeout_ms，或先确认页面是否已加载完成",
        )
    return BrowserToolError(
        default_code,
        f"{action} 失败（{name}: {detail}）",
        hint="检查选择器/URL 是否有效；可先 browser_navigate 再 browser_snapshot 查看当前页面",
    )


def _chromium_executable(playwright: Any) -> str:
    """Playwright 自带 Chromium 的可执行文件路径（取不到就返回空串）。"""
    try:
        return str(playwright.chromium.executable_path or "")
    except Exception:  # noqa: BLE001 - 驱动侧异常不应让工具崩掉
        return ""


def install_chromium(
    *,
    force: bool = False,
    timeout_s: float = INSTALL_TIMEOUT_S,
) -> tuple[bool, str]:
    """执行 ``python -m playwright install chromium``，返回 ``(是否成功, 说明)``。

    同时供「首次启动自动安装」与 ``koven setup-browser`` 复用；进度与错误全部打到
    stderr（stdio MCP 的 stdout 只能走 JSON-RPC 帧，不能混入安装日志）。
    """
    args = [sys.executable, "-m", "playwright", "install", "chromium"]
    if force:
        args.append("--force")
    print(f"[{SERVER_NAME}] 下载 Chromium：{' '.join(args)}", file=sys.stderr, flush=True)
    try:
        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        return False, f"无法执行安装命令（{type(exc).__name__}: {exc}）"

    tail: list[str] = []

    def _pump() -> None:
        """逐行转发安装进度到 stderr（stdio 的 stdout 只能走 JSON-RPC 帧）。"""
        stream = proc.stdout
        if stream is None:
            return
        for line in stream:
            tail.append(line)
            if len(tail) > 200:
                del tail[: len(tail) - 200]
            try:
                sys.stderr.write(line)
                sys.stderr.flush()
            except (OSError, ValueError):
                pass

    reader = threading.Thread(target=_pump, name="chromium-install-log", daemon=True)
    reader.start()
    try:
        returncode = proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - 极端情况
            pass
        return False, f"Chromium 下载超时（>{int(timeout_s)} 秒）"
    finally:
        reader.join(timeout=5)

    output = "".join(tail).strip()
    if returncode != 0:
        return False, f"Chromium 安装失败（exit={returncode}）：{output[-800:] or '无输出'}"
    return True, "Chromium 安装完成"


class _BrowserSession:
    """进程内单例：一个后台事件循环 + 一个 Browser + 一个 Page。

    为什么不用 ``asyncio.run``：那会为每次工具调用新建并关闭事件循环，而
    Playwright 的连接对象绑定在原循环上，循环一关浏览器就不可用。这里起一个常驻
    daemon 线程跑 ``run_forever``，工具调用通过 ``run_coroutine_threadsafe`` 投递。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        #: 实际使用的引擎：chromium（自带）/ chrome / msedge（系统通道）。
        self.engine = ""
        #: 用户请求的 ``browser.engine``（auto / chromium / chrome / msedge）。
        self.requested_engine = ""
        #: 请求的通道不可用、回落 auto 时的原因（空串 = 未回落）。
        self.engine_fallback_reason = ""
        #: 实际生效的默认超时（毫秒）与无头模式，首次启动时按 ``browser.*`` 解析。
        self.timeout_ms = DEFAULT_TIMEOUT_MS
        self.headless = True
        #: 正在自动下载 Chromium（submit 的超时兜底据此放宽）。
        self.installing = False
        #: 页面事件环形缓冲：控制台错误/警告、未捕获异常、失败网络请求。
        self._console_events: deque[dict[str, Any]] = deque(maxlen=100)
        self._network_errors: deque[dict[str, Any]] = deque(maxlen=100)

    # -- 线程/循环 ---------------------------------------------------------
    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is None or self._loop.is_closed():
                loop = asyncio.new_event_loop()
                thread = threading.Thread(
                    target=loop.run_forever,
                    name="browser-mcp-loop",
                    daemon=True,
                )
                thread.start()
                self._loop = loop
            return self._loop

    def submit(
        self,
        factory: Callable[["_BrowserSession"], Awaitable[dict[str, Any]]],
        timeout_ms: int,
    ) -> dict[str, Any]:
        """在后台循环里跑一个协程，阻塞当前（stdio）线程直到结果返回。

        兜底宽限只约束「一次浏览器操作」。首次使用要自动下载 Chromium（可能几分钟），
        这期间 ``installing`` 为真，不掐断也不谎报超时。
        """
        loop = self._ensure_loop()
        future = asyncio.run_coroutine_threadsafe(factory(self), loop)
        deadline = time.monotonic() + timeout_ms / 1000.0 + LOOP_GUARD_SLACK_S
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if self.installing:
                    # 下载中：把兜底期限顺延一个完整安装窗口，继续等。
                    deadline = time.monotonic() + INSTALL_TIMEOUT_S
                    continue
                future.cancel()
                raise BrowserToolError(
                    "TIMEOUT",
                    f"浏览器操作超过 {timeout_ms} ms 仍未返回",
                    hint="调大 timeout_ms，或先用 browser_snapshot 确认页面状态",
                )
            try:
                return future.result(timeout=min(remaining, 1.0))
            except concurrent.futures.TimeoutError:
                continue

    # -- 浏览器生命周期 -----------------------------------------------------
    def _apply_runtime_config(self) -> None:
        """把 ``browser.engine`` / ``browser.headless`` / ``browser.timeout_s`` 解析到本 session。"""

        config = load_runtime_config()
        self.timeout_ms = browser_timeout_ms(config)
        self.headless = browser_headless(config)
        self.requested_engine = browser_engine(config)

    async def _ensure_page(self) -> Any:
        if self._playwright is None:
            try:
                from playwright.async_api import async_playwright
            except ImportError:
                raise BrowserToolError(
                    "BROWSER_UNAVAILABLE",
                    "未安装 playwright（可选依赖），内置浏览器不可用",
                    hint=(
                        'pip install -e "backend[browser]" 后执行 '
                        f"`{SETUP_BROWSER_COMMAND}`；"
                        "或设置 PLAYWRIGHT_BROWSERS_PATH 指向已有的浏览器目录"
                    ),
                ) from None
            self._playwright = await async_playwright().start()
        if self._browser is None or not self._browser.is_connected():
            # 启动浏览器这一刻读配置：改了 config.yaml 重启即生效。
            self._apply_runtime_config()
            self._browser, self.engine = await self._launch(self._playwright)
            self._context = await self._browser.new_context()
            self._context.set_default_timeout(self.timeout_ms)
            self._context.set_default_navigation_timeout(self.timeout_ms)
        if self._page is None or self._page.is_closed():
            self._page = await self._context.new_page()
            self._page.set_default_timeout(self.timeout_ms)
            self._page.set_default_navigation_timeout(self.timeout_ms)
            self._attach_page_listeners(self._page)
        return self._page

    def _attach_page_listeners(self, page: Any) -> None:
        """挂接控制台与网络异常监听（只收 error/warning 与 4xx/5xx 失败请求）。"""

        def _on_console(msg: Any) -> None:
            level = str(getattr(msg, "type", "") or "").lower()
            if level not in {"error", "warning", "warn"}:
                return
            self._console_events.append(
                {
                    "level": "warning" if level == "warn" else level,
                    "text": str(getattr(msg, "text", "") or "")[:500],
                }
            )

        def _on_pageerror(err: Any) -> None:
            self._console_events.append(
                {"level": "pageerror", "text": str(err)[:500]}
            )

        def _on_requestfailed(req: Any) -> None:
            failure = getattr(req, "failure", None)
            if callable(failure):
                try:
                    failure = failure()
                except Exception:  # noqa: BLE001
                    failure = None
            self._network_errors.append(
                {
                    "kind": "requestfailed",
                    "method": str(getattr(req, "method", "") or ""),
                    "url": str(getattr(req, "url", "") or "")[:400],
                    "error": str(failure or "failed")[:200],
                }
            )

        def _on_response(resp: Any) -> None:
            status = int(getattr(resp, "status", 0) or 0)
            if status < 400:
                return
            self._network_errors.append(
                {
                    "kind": "http_error",
                    "status": status,
                    "url": str(getattr(resp, "url", "") or "")[:400],
                }
            )

        try:
            page.on("console", _on_console)
            page.on("pageerror", _on_pageerror)
            page.on("requestfailed", _on_requestfailed)
            page.on("response", _on_response)
        except Exception:  # noqa: BLE001 - mock page 可能不实现 on()
            return

    def read_diagnostics(
        self, *, include_warnings: bool = False, clear: bool = False
    ) -> dict[str, Any]:
        """读取已捕获的控制台错误与网络失败记录。"""
        console = [
            item
            for item in self._console_events
            if include_warnings or item.get("level") in {"error", "pageerror"}
        ]
        network = list(self._network_errors)
        if clear:
            self._console_events.clear()
            self._network_errors.clear()
        return {
            "console_errors": console,
            "network_errors": network,
            "console_error_count": len(console),
            "network_error_count": len(network),
        }

    async def _launch(self, playwright: Any) -> tuple[Any, str]:
        """按 ``browser.engine`` 启动浏览器；候选与回落判定与 ``browser_runtime`` 共用一份实现。

        返回 ``(browser, engine)``；``engine`` / ``requested_engine`` /
        ``engine_fallback_reason`` 会写进每次工具结果的 ``meta``。
        """

        try:
            outcome = await launch_browser(
                playwright,
                requested_engine=self.requested_engine,
                headless=self.headless,
                ensure_chromium=self._install_chromium_for_launch,
                chromium_executable=_chromium_executable,
                log=lambda text: print(f"[{SERVER_NAME}] {text}", file=sys.stderr, flush=True),
            )
        except BrowserLaunchFailed as exc:
            raise BrowserToolError("BROWSER_UNAVAILABLE", str(exc), hint=exc.hint) from None

        self.engine = outcome.engine
        self.requested_engine = outcome.requested_engine
        self.engine_fallback_reason = outcome.engine_fallback_reason
        print(
            f"[{SERVER_NAME}] "
            + format_launch_line(outcome, headless=self.headless, timeout_ms=self.timeout_ms),
            file=sys.stderr,
            flush=True,
        )
        return outcome.browser, outcome.engine

    async def _install_chromium_for_launch(self) -> str:
        """缺自带 Chromium 时下载一次；下载期间 ``installing`` 为真（submit 据此放宽兜底）。"""

        self.installing = True
        try:
            ok, note = await asyncio.to_thread(install_chromium)
        finally:
            self.installing = False
        print(f"[{SERVER_NAME}] {note}", file=sys.stderr, flush=True)
        if not ok:
            print(
                f"[{SERVER_NAME}] 自带 Chromium 不可用",
                file=sys.stderr,
                flush=True,
            )
        return note

    async def _snapshot_text(self, page: Any, max_chars: int) -> tuple[str, str, bool]:
        """优先可访问性快照（对模型更友好），失败退回正文 innerText。"""
        source = "aria"
        try:
            text = await page.locator("body").aria_snapshot()
        except Exception:  # noqa: BLE001 - 老版本 Playwright/无 body 页面回退正文
            source = "text"
            try:
                text = await page.inner_text("body")
            except Exception:
                text = await page.content()
        text = str(text or "")
        if len(text) > max_chars:
            omitted = len(text) - max_chars
            text = f"{text[:max_chars]}\n...[truncated {omitted} chars]"
            return text, source, True
        return text, source, False

    def shutdown(self) -> None:
        """进程退出时尽力关浏览器与后台循环（失败也不影响退出码）。"""
        loop = self._loop
        if loop is None or loop.is_closed():
            return

        async def _close() -> None:
            try:
                if self._browser is not None:
                    await self._browser.close()
            finally:
                if self._playwright is not None:
                    await self._playwright.stop()

        try:
            asyncio.run_coroutine_threadsafe(_close(), loop).result(timeout=5)
        except Exception:  # noqa: BLE001 - 退出阶段只做尽力清理
            pass
        try:
            loop.call_soon_threadsafe(loop.stop)
        except RuntimeError:
            pass


_SESSION = _BrowserSession()
atexit.register(_SESSION.shutdown)


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------
def _error(code: str, message: str, *, hint: str = "") -> tuple[str, bool]:
    return _dump(BrowserToolError(code, message, hint=hint).payload()), True


def _dump(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


def _meta(session: "_BrowserSession") -> dict[str, str]:
    """实际引擎 + 用户请求值 + 回落原因（chromium / chrome / msedge），回落绝不静默。"""

    return {
        "engine": session.engine or "unknown",
        "requested_engine": session.requested_engine,
        "engine_fallback_reason": session.engine_fallback_reason,
    }


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _default_timeout_ms() -> int:
    """未传 ``timeout_ms`` 时的默认值：``browser.timeout_s``（缺省 30s）。"""

    return max(MIN_TIMEOUT_MS, min(browser_timeout_ms(load_runtime_config()), MAX_TIMEOUT_MS))


def _timeout_ms(arguments: Mapping[str, Any]) -> int:
    fallback = _default_timeout_ms()
    raw = arguments.get("timeout_ms")
    try:
        value = int(raw) if raw is not None else fallback
    except (TypeError, ValueError):
        value = fallback
    return max(MIN_TIMEOUT_MS, min(value, MAX_TIMEOUT_MS))


def _int_arg(arguments: Mapping[str, Any], name: str, default: int) -> int:
    try:
        return int(arguments.get(name) if arguments.get(name) is not None else default)
    except (TypeError, ValueError):
        return default


def _invoke(
    factory: Callable[[_BrowserSession], Awaitable[dict[str, Any]]],
    timeout_ms: int,
) -> tuple[str, bool]:
    try:
        payload = _SESSION.submit(factory, timeout_ms)
    except BrowserToolError as exc:
        return _dump(exc.payload()), True
    except Exception as exc:  # noqa: BLE001 - 兜底：任何异常都变成结构化错误
        return _dump(
            {
                "ok": False,
                "error_code": "INTERNAL",
                "message": f"{type(exc).__name__}: {exc}",
            }
        ), True
    return _dump(payload), False


# ---------------------------------------------------------------------------
# 工具实现
# ---------------------------------------------------------------------------
def _navigate(arguments: Mapping[str, Any]) -> tuple[str, bool]:
    url = str(arguments.get("url") or "").strip()
    if not url:
        return _error("INVALID_ARGUMENT", "url 不能为空")
    if not url.lower().startswith(ALLOWED_SCHEMES):
        return _error("INVALID_ARGUMENT", "url 必须是 http:// / https:// / file:// / about: 开头")
    wait_until = str(arguments.get("wait_until") or "domcontentloaded")
    if wait_until not in WAIT_UNTIL_CHOICES:
        return _error("INVALID_ARGUMENT", f"wait_until 只支持 {', '.join(WAIT_UNTIL_CHOICES)}")
    timeout_ms = _timeout_ms(arguments)

    async def op(session: _BrowserSession) -> dict[str, Any]:
        page = await session._ensure_page()
        try:
            response = await page.goto(url, wait_until=wait_until, timeout=timeout_ms)
        except Exception as exc:  # noqa: BLE001 - 导航失败必须结构化返回
            raise _classify(exc, f"导航到 {url}", default_code="NAV_FAILED") from None
        try:
            title = await page.title()
        except Exception:  # noqa: BLE001 - 标题取不到不算导航失败
            title = ""
        return {
            "ok": True,
            "url": page.url,
            "title": title,
            "status": getattr(response, "status", None) if response is not None else None,
            "meta": _meta(session),
        }

    return _invoke(op, timeout_ms)


def _snapshot(arguments: Mapping[str, Any]) -> tuple[str, bool]:
    max_chars = _int_arg(arguments, "max_chars", DEFAULT_SNAPSHOT_CHARS)
    max_chars = max(MIN_SNAPSHOT_CHARS, min(max_chars, MAX_SNAPSHOT_CHARS))
    timeout_ms = _timeout_ms(arguments)

    async def op(session: _BrowserSession) -> dict[str, Any]:
        page = await session._ensure_page()
        try:
            text, source, truncated = await session._snapshot_text(page, max_chars)
            title = await page.title()
        except Exception as exc:  # noqa: BLE001
            raise _classify(exc, "读取页面快照", default_code="SNAPSHOT_FAILED") from None
        return {
            "ok": True,
            "url": page.url,
            "title": title,
            "source": source,  # aria = 可访问性树文本；text = 正文回退
            "truncated": truncated,
            "content": text,
            "meta": _meta(session),
        }

    return _invoke(op, timeout_ms)


def _click(arguments: Mapping[str, Any]) -> tuple[str, bool]:
    selector = str(arguments.get("selector") or "").strip()
    raw_x, raw_y = arguments.get("x"), arguments.get("y")
    timeout_ms = _timeout_ms(arguments)
    if not selector and (raw_x is None or raw_y is None):
        return _error("INVALID_ARGUMENT", "需要 selector，或同时提供 x / y 坐标")

    async def op(session: _BrowserSession) -> dict[str, Any]:
        page = await session._ensure_page()
        try:
            if selector:
                await page.click(selector, timeout=timeout_ms)
                target: dict[str, Any] = {"selector": selector}
            else:
                x, y = float(raw_x), float(raw_y)
                await page.mouse.click(x, y)
                target = {"x": x, "y": y}
        except Exception as exc:  # noqa: BLE001
            raise _classify(exc, "点击", default_code="CLICK_FAILED") from None
        return {"ok": True, "clicked": True, "target": target, "url": page.url, "meta": _meta(session)}

    return _invoke(op, timeout_ms)


def _type(arguments: Mapping[str, Any]) -> tuple[str, bool]:
    selector = str(arguments.get("selector") or "").strip()
    if not selector:
        return _error("INVALID_ARGUMENT", "selector 不能为空")
    text = arguments.get("text")
    text = "" if text is None else str(text)
    enter = _as_bool(arguments.get("enter"))
    timeout_ms = _timeout_ms(arguments)

    async def op(session: _BrowserSession) -> dict[str, Any]:
        page = await session._ensure_page()
        try:
            await page.fill(selector, text, timeout=timeout_ms)
            if enter:
                await page.press(selector, "Enter", timeout=timeout_ms)
        except Exception as exc:  # noqa: BLE001
            raise _classify(exc, f"向 {selector} 输入文本", default_code="TYPE_FAILED") from None
        return {
            "ok": True,
            "selector": selector,
            "chars": len(text),
            "submitted": enter,
            "url": page.url,
            "meta": _meta(session),
        }

    return _invoke(op, timeout_ms)


def _press(arguments: Mapping[str, Any]) -> tuple[str, bool]:
    key = str(arguments.get("key") or "").strip()
    if not key:
        return _error("INVALID_ARGUMENT", "key 不能为空（例如 Enter / Tab / Escape / Control+A）")
    timeout_ms = _timeout_ms(arguments)

    async def op(session: _BrowserSession) -> dict[str, Any]:
        page = await session._ensure_page()
        try:
            await page.keyboard.press(key)  # Keyboard.press 不接受 timeout
        except Exception as exc:  # noqa: BLE001
            raise _classify(exc, f"按下按键 {key}", default_code="PRESS_FAILED") from None
        return {"ok": True, "pressed": key, "url": page.url, "meta": _meta(session)}

    return _invoke(op, timeout_ms)


def _scroll(arguments: Mapping[str, Any]) -> tuple[str, bool]:
    dy = _int_arg(arguments, "dy", 600)
    dy = max(-10_000, min(dy, 10_000))
    timeout_ms = _timeout_ms(arguments)

    async def op(session: _BrowserSession) -> dict[str, Any]:
        page = await session._ensure_page()
        try:
            await page.mouse.wheel(0, dy)
            # 等一帧，避免读到滚动前的旧位置
            await page.evaluate("new Promise((resolve) => requestAnimationFrame(() => resolve(1)))")
            position = await page.evaluate("({ x: window.scrollX, y: window.scrollY })")
        except Exception as exc:  # noqa: BLE001
            raise _classify(exc, f"滚动 {dy}px", default_code="SCROLL_FAILED") from None
        return {"ok": True, "dy": dy, "position": position, "url": page.url, "meta": _meta(session)}

    return _invoke(op, timeout_ms)


def _screenshot(arguments: Mapping[str, Any]) -> tuple[str, bool]:
    full_page = _as_bool(arguments.get("full_page"))
    timeout_ms = _timeout_ms(arguments)

    async def op(session: _BrowserSession) -> dict[str, Any]:
        page = await session._ensure_page()
        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        target = SCREENSHOT_DIR / f"browser-{stamp}.png"
        try:
            await page.screenshot(path=str(target), full_page=full_page, timeout=timeout_ms)
        except Exception as exc:  # noqa: BLE001
            raise _classify(exc, "截图", default_code="SCREENSHOT_FAILED") from None
        return {
            "ok": True,
            "path": str(target),
            "bytes": target.stat().st_size,
            "full_page": full_page,
            "url": page.url,
            "meta": _meta(session),
        }

    return _invoke(op, timeout_ms)


def _eval(arguments: Mapping[str, Any]) -> tuple[str, bool]:
    # 同时接受 script=（白名单名或白名单表达式）与 name=，避免调用方猜参数名。
    script = str(arguments.get("script") or arguments.get("name") or "").strip()
    expression = EVAL_ALLOWLIST.get(script)
    if expression is None:
        expression = next((item for item in EVAL_ALLOWLIST.values() if item == script), "")
    if not expression:
        return _error(
            "SCRIPT_NOT_ALLOWED",
            f"脚本不在白名单内：{script or '（空）'}",
            hint="可用名称：" + ", ".join(EVAL_ALLOWLIST),
        )
    timeout_ms = _timeout_ms(arguments)

    async def op(session: _BrowserSession) -> dict[str, Any]:
        page = await session._ensure_page()
        try:
            value = await page.evaluate(expression)
        except Exception as exc:  # noqa: BLE001
            raise _classify(exc, "执行白名单脚本", default_code="EVAL_FAILED") from None
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
        if len(text) > 20_000:
            text = text[:20_000] + f"\n...[truncated {len(text) - 20_000} chars]"
        return {"ok": True, "script": script, "result": text, "url": page.url, "meta": _meta(session)}

    return _invoke(op, timeout_ms)


def _resize(args: Mapping[str, Any]) -> dict[str, Any]:
    timeout_ms = _parse_timeout(args)
    raw_w = args.get("width")
    raw_h = args.get("height")
    if isinstance(raw_w, bool) or isinstance(raw_h, bool) or not isinstance(raw_w, int) or not isinstance(raw_h, int):
        raise BrowserToolError("BAD_ARGS", "width 与 height 必须为整数（例如 1440 x 900）")
    if not (320 <= raw_w <= 3840 and 240 <= raw_h <= 2160):
        raise BrowserToolError("BAD_ARGS", "视口尺寸超出范围（宽 320..3840，高 240..2160）")

    async def op(session: _BrowserSession) -> dict[str, Any]:
        page = await session._ensure_page()
        await page.set_viewport_size({"width": raw_w, "height": raw_h})
        return {
            "width": raw_w,
            "height": raw_h,
            "url": page.url,
            "meta": session._meta(),
        }

    return _invoke(op, timeout_ms)


def _console(args: Mapping[str, Any]) -> dict[str, Any]:
    timeout_ms = _parse_timeout(args)
    include_warnings = bool(args.get("include_warnings", False))
    clear = bool(args.get("clear", False))

    async def op(session: _BrowserSession) -> dict[str, Any]:
        page = await session._ensure_page()
        diag = session.read_diagnostics(include_warnings=include_warnings, clear=clear)
        return {
            "url": page.url,
            **diag,
            "meta": session._meta(),
        }

    return _invoke(op, timeout_ms)


def _wait_for(args: Mapping[str, Any]) -> dict[str, Any]:
    timeout_ms = _parse_timeout(args)
    selector = str(args.get("selector") or "").strip()
    text = str(args.get("text") or "").strip()
    state = str(args.get("state") or "visible").strip()
    if not selector and not text:
        raise BrowserToolError("BAD_ARGS", "selector 与 text 至少提供一个")
    if state not in {"visible", "hidden", "attached", "detached"}:
        raise BrowserToolError("BAD_ARGS", f"不支持的 state={state!r}")

    async def op(session: _BrowserSession) -> dict[str, Any]:
        page = await session._ensure_page()
        target = page.locator(selector).first if selector else page.get_by_text(text).first
        await target.wait_for(state=state, timeout=timeout_ms)
        return {
            "matched": selector or f"text={text}",
            "state": state,
            "url": page.url,
            "meta": session._meta(),
        }

    return _invoke(op, timeout_ms)


# ---------------------------------------------------------------------------
# MCP 工具表
# ---------------------------------------------------------------------------
def build_tools() -> list[ToolSpec]:
    """内置浏览器工具集（一个进程内共用一个 page，顺序即真实操作顺序）。"""

    timeout_default = _default_timeout_ms()
    timeout_schema = {
        "type": "integer",
        "minimum": MIN_TIMEOUT_MS,
        "maximum": MAX_TIMEOUT_MS,
        "default": timeout_default,
        "description": f"单次操作超时（毫秒）；缺省取 config.browser.timeout_s（{timeout_default}ms）",
    }
    return [
        ToolSpec(
            "browser_navigate",
            "Navigate the shared headless browser page and return url/title/status",
            {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "http/https/file/about 绝对地址"},
                    "wait_until": {
                        "type": "string",
                        "enum": list(WAIT_UNTIL_CHOICES),
                        "default": "domcontentloaded",
                    },
                    "timeout_ms": timeout_schema,
                },
                "required": ["url"],
            },
            _navigate,
        ),
        ToolSpec(
            "browser_snapshot",
            "Read the current page as accessibility text (falls back to innerText), truncated to max_chars",
            {
                "type": "object",
                "properties": {
                    "max_chars": {
                        "type": "integer",
                        "minimum": MIN_SNAPSHOT_CHARS,
                        "maximum": MAX_SNAPSHOT_CHARS,
                        "default": DEFAULT_SNAPSHOT_CHARS,
                    },
                    "timeout_ms": timeout_schema,
                },
            },
            _snapshot,
        ),
        ToolSpec(
            "browser_click",
            "Click an element by CSS/text selector, or click viewport coordinates x/y",
            {
                "type": "object",
                "properties": {
                    "selector": {"type": "string", "description": "Playwright 选择器（css=/text=/role= 均可）"},
                    "x": {"type": "number", "description": "视口横坐标（与 y 同时提供）"},
                    "y": {"type": "number", "description": "视口纵坐标（与 x 同时提供）"},
                    "timeout_ms": timeout_schema,
                },
            },
            _click,
        ),
        ToolSpec(
            "browser_type",
            "Fill a form field with text; optionally press Enter afterwards",
            {
                "type": "object",
                "properties": {
                    "selector": {"type": "string"},
                    "text": {"type": "string"},
                    "enter": {"type": "boolean", "default": False},
                    "timeout_ms": timeout_schema,
                },
                "required": ["selector"],
            },
            _type,
        ),
        ToolSpec(
            "browser_press",
            "Press a keyboard key on the page (Enter, Tab, Escape, Control+A, ...)",
            {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "timeout_ms": timeout_schema,
                },
                "required": ["key"],
            },
            _press,
        ),
        ToolSpec(
            "browser_scroll",
            "Scroll the page vertically by dy pixels and return the new scroll position",
            {
                "type": "object",
                "properties": {
                    "dy": {"type": "integer", "default": 600, "description": "正数向下、负数向上"},
                    "timeout_ms": timeout_schema,
                },
            },
            _scroll,
        ),
        ToolSpec(
            "browser_screenshot",
            "Save a PNG screenshot under <home>/cache/screenshots and return its path and byte size",
            {
                "type": "object",
                "properties": {
                    "full_page": {"type": "boolean", "default": False},
                    "timeout_ms": timeout_schema,
                },
            },
            _screenshot,
        ),
        ToolSpec(
            "browser_eval",
            "Evaluate one whitelisted read-only expression (title/url/ready_state/text_length/links/forms/viewport/scroll)",
            {
                "type": "object",
                "properties": {
                    "script": {
                        "type": "string",
                        "description": "白名单名称：" + ", ".join(EVAL_ALLOWLIST),
                    },
                    "timeout_ms": timeout_schema,
                },
                "required": ["script"],
            },
            _eval,
        ),
        ToolSpec(
            "browser_resize",
            "Resize the browser viewport (e.g. 1440x900 desktop or 1100x700 compact) for responsive checks",
            {
                "type": "object",
                "properties": {
                    "width": {"type": "integer", "minimum": 320, "maximum": 3840},
                    "height": {"type": "integer", "minimum": 240, "maximum": 2160},
                    "timeout_ms": timeout_schema,
                },
                "required": ["width", "height"],
            },
            _resize,
        ),
        ToolSpec(
            "browser_console",
            "Return captured browser console errors, uncaught pageerrors, and failed HTTP/network requests",
            {
                "type": "object",
                "properties": {
                    "include_warnings": {"type": "boolean", "default": False},
                    "clear": {"type": "boolean", "default": False},
                    "timeout_ms": timeout_schema,
                },
            },
            _console,
        ),
        ToolSpec(
            "browser_wait_for",
            "Wait until a selector or visible text reaches the desired state (visible/hidden/attached/detached)",
            {
                "type": "object",
                "properties": {
                    "selector": {"type": "string", "description": "Playwright 选择器"},
                    "text": {"type": "string", "description": "等待出现的文本"},
                    "state": {
                        "type": "string",
                        "enum": ["visible", "hidden", "attached", "detached"],
                        "default": "visible",
                    },
                    "timeout_ms": timeout_schema,
                },
            },
            _wait_for,
        ),
    ]


def main() -> int:
    # 子进程启动时把实际生效的 browser.* 打到 stderr（MCP 客户端会收进日志）：
    # 用户改完 config.yaml 重启，就能看到 headless/timeout 是否真的变了。
    for line in describe_runtime_settings():
        print(f"[{SERVER_NAME}] {line}", file=sys.stderr, flush=True)
    return serve(SERVER_NAME, VERSION, build_tools())


if __name__ == "__main__":
    raise SystemExit(main())
