"""``browser.engine`` 的候选引擎选择与启动降级（两个浏览器入口共用的唯一实现）。

为什么单列：``integrations/browser_runtime.py``（搜索/提取档）与
``integrations/builtin_mcp/browser_server.py``（内置 MCP 浏览器）各自复制过一份
「chromium → chrome → msedge」硬编码降级。用户把 ``browser.engine`` 配成 ``chrome``
时仍被自带 Chromium 顶掉，两份逻辑一改就漂移。候选列表、回落判定、日志格式
全部收敛到本模块。

引擎语义（常量单一事实源在 ``storage.app_config.BROWSER_ENGINES``）：

* ``auto``：自带 Chromium → 系统 Chrome → 系统 Edge（历史顺序）；
* ``chromium``：只认 Playwright 自带 Chromium（缺失时由调用方安装一次，装不上直接失败）；
* ``chrome`` / ``msedge``：只认系统浏览器该通道；起不来才回落 ``auto``，
  并把 ``requested_engine`` / 实际 ``engine`` / ``engine_fallback_reason`` 如实交回，
  **绝不静默换引擎**。

分层：本模块属 ``integrations``（第 1 层），只依赖 stdlib 与 ``storage`` 常量，
不 import 任何浏览器入口，被两个入口单向引用，不会形成环。
"""

from __future__ import annotations

import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final

from ..storage.app_config import BROWSER_ENGINES, DEFAULT_BROWSER_ENGINE

__all__ = [
    "AUTO_ENGINE_ORDER",
    "BrowserLaunchFailed",
    "LaunchOutcome",
    "engine_candidates",
    "format_launch_line",
    "launch_browser",
    "launch_kwargs",
]

_LOGGER: Final = logging.getLogger("koven.integrations.browser_engine")

#: ``auto`` 的降级顺序（与历史行为一致：自带 Chromium 优先，系统浏览器兜底）。
AUTO_ENGINE_ORDER: Final[tuple[str, ...]] = ("chromium", "chrome", "msedge")

#: 需要 ``channel=`` 启动参数的系统浏览器通道。
_CHANNEL_OF: Final[dict[str, str]] = {"chrome": "chrome", "msedge": "msedge"}

#: Playwright 在「没装该通道」时抛的错误文案（不同版本措辞略有差异）。
_NOT_INSTALLED_MARKERS: Final[tuple[str, ...]] = (
    "not found",
    "not installed",
    "doesn't exist",
    "does not exist",
    "executable doesn't exist",
)


def engine_candidates(requested: str) -> tuple[str, ...]:
    """``browser.engine`` → 允许尝试的引擎顺序（``chromium`` 只给自带，``chrome`` 只给通道）。"""

    engine = str(requested or "").strip().lower()
    if engine == "chromium":
        return ("chromium",)
    if engine in _CHANNEL_OF:
        return (engine,)
    return AUTO_ENGINE_ORDER


def launch_kwargs(engine: str, *, headless: bool) -> dict[str, Any]:
    """把引擎名翻成 ``playwright.chromium.launch(**kwargs)`` 的参数。"""

    kwargs: dict[str, Any] = {"headless": headless}
    channel = _CHANNEL_OF.get(engine)
    if channel:
        kwargs["channel"] = channel
    return kwargs


@dataclass(frozen=True)
class LaunchOutcome:
    """一次成功启动的结果（调用方据此写日志与 ``meta``）。"""

    browser: Any
    engine: str
    requested_engine: str
    engine_fallback_reason: str = ""
    install_note: str = ""

    @property
    def effective_engine(self) -> str:
        """生效的模式：回落过就是 ``auto``，否则等于用户请求值。"""

        return "auto" if self.engine_fallback_reason else self.requested_engine


class BrowserLaunchFailed(RuntimeError):
    """所有候选引擎都起不来（或浏览器目录配置非法）。

    入口层把它翻译成各自的错误类型（``BrowserUnavailable`` / ``BrowserToolError``），
    因此这里只带通用的 ``message`` / ``hint`` / ``failures`` / ``install_note``。
    """

    def __init__(
        self,
        message: str,
        *,
        hint: str = "",
        failures: tuple[str, ...] = (),
        install_note: str = "",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.failures = failures
        self.install_note = install_note


def format_launch_line(outcome: LaunchOutcome, *, headless: bool, timeout_ms: int) -> str:
    """启动日志行（两个入口同一格式）。

    真实形态：``browser → engine=auto requested=chrome fallback=chrome not installed
    actual=chromium headless=true timeout=45000ms``——回落时 ``engine=`` 是生效模式
    ``auto``，``actual=`` 才是真正启动的二进制，绝不把两者混为一谈。
    """

    parts = [f"browser → engine={outcome.effective_engine}"]
    parts.append(f"requested={outcome.requested_engine}")
    if outcome.engine_fallback_reason:
        parts.append(f"fallback={outcome.engine_fallback_reason}")
    parts.append(f"actual={outcome.engine}")
    parts.append(f"headless={str(bool(headless)).lower()}")
    parts.append(f"timeout={timeout_ms}ms")
    return " ".join(parts)


def _normalize_requested(requested: str) -> str:
    engine = str(requested or "").strip().lower()
    return engine if engine in BROWSER_ENGINES else DEFAULT_BROWSER_ENGINE


def _check_browsers_path() -> None:
    """``PLAYWRIGHT_BROWSERS_PATH`` 存在但不是目录 = 配置错误（``"0"`` 是特殊值）。"""

    from pathlib import Path

    browsers_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if not browsers_path or browsers_path == "0":
        return
    candidate = Path(browsers_path).expanduser()
    if candidate.exists() and not candidate.is_dir():
        raise BrowserLaunchFailed(
            f"PLAYWRIGHT_BROWSERS_PATH 不是目录：{browsers_path}",
            hint=(
                "修正环境变量，或执行 `koven setup-browser` 重新下载 Chromium；"
                "也可把 ms-playwright 浏览器目录随安装包一起分发"
            ),
        )


def _failure_reason(requested: str, failure: str) -> str:
    """把首条失败翻译成可读的回落原因（``chrome not installed`` / ``chrome launch failed``）。"""

    text = failure.lower()
    if any(marker in text for marker in _NOT_INSTALLED_MARKERS):
        return f"{requested} not installed"
    return f"{requested} launch failed"


async def launch_browser(
    playwright: Any,
    *,
    requested_engine: str,
    headless: bool,
    ensure_chromium: Callable[[], Awaitable[str]] | None = None,
    chromium_executable: Callable[[Any], str] | None = None,
    log: Callable[[str], None] | None = None,
) -> LaunchOutcome:
    """按 ``requested_engine`` 启动浏览器；返回 :class:`LaunchOutcome`。

    参数：

    * ``ensure_chromium``：缺自带 Chromium 时的安装协程（返回说明文本）。两个入口的
      安装实现不同（一个组件复用后台任务、一个要打进度到 stderr），所以由调用方注入；
    * ``chromium_executable``：取自带 Chromium 路径的函数（测试可替换）；
    * ``log``：日志落地方式（``logging.info`` 或 MCP 的 stderr）。

    只有 ``chrome`` / ``msedge`` 失败时才回落 ``auto``（排除已试过的引擎，不重复启动），
    其它模式失败直接抛 :class:`BrowserLaunchFailed`。
    """

    say = log or _LOGGER.info
    get_executable = chromium_executable or _default_chromium_executable
    requested = _normalize_requested(requested_engine)
    _check_browsers_path()

    install_notes: list[str] = []
    failures: list[str] = []

    async def _ensure_if_needed(engines: tuple[str, ...]) -> None:
        if "chromium" not in engines or ensure_chromium is None:
            return
        executable = str(get_executable(playwright) or "")
        if executable and os.path.exists(executable):
            return
        note = await ensure_chromium()
        if note:
            install_notes.append(note)

    async def _try(engines: tuple[str, ...]) -> tuple[Any, str] | None:
        for engine in engines:
            try:
                browser = await playwright.chromium.launch(
                    **launch_kwargs(engine, headless=headless)
                )
            except Exception as exc:  # noqa: BLE001 - 逐个候选降级，最后统一报错
                detail = (str(exc).strip().splitlines() or [""])[0][:160]
                failures.append(f"{engine}: {type(exc).__name__}: {detail}")
                continue
            return browser, engine
        return None

    primary = engine_candidates(requested)
    await _ensure_if_needed(primary)
    launched = await _try(primary)
    if launched is not None:
        return LaunchOutcome(
            browser=launched[0],
            engine=launched[1],
            requested_engine=requested,
            install_note="；".join(install_notes),
        )

    reason = ""
    if requested in _CHANNEL_OF:
        # 系统通道没装/起不来：回落 auto，但原因必须带出去（不静默）。
        reason = _failure_reason(requested, failures[0] if failures else "")
        fallback = tuple(engine for engine in AUTO_ENGINE_ORDER if engine not in primary)
        say(
            f"browser → requested={requested} fallback={reason}；"
            f"回落到 auto（{' → '.join(fallback)}）"
        )
        await _ensure_if_needed(fallback)
        launched = await _try(fallback)
        if launched is not None:
            return LaunchOutcome(
                browser=launched[0],
                engine=launched[1],
                requested_engine=requested,
                engine_fallback_reason=reason,
                install_note="；".join(install_notes),
            )

    install_note = "；".join(install_notes)
    message = "无法启动浏览器（" + "；".join(failures) + "）"
    if install_note:
        message = f"{message}；自动安装结果：{install_note}"
    raise BrowserLaunchFailed(
        message,
        hint=(
            "在终端执行 `koven setup-browser` 重新下载 Chromium，"
            "或安装 Microsoft Chrome / Edge 后重试"
        ),
        failures=tuple(failures),
        install_note=install_note,
    )


def _default_chromium_executable(playwright: Any) -> str:
    """Playwright 自带 Chromium 的可执行文件路径（取不到返回空串）。"""

    try:
        return str(playwright.chromium.executable_path or "")
    except Exception:  # noqa: BLE001 - 驱动侧异常不该让工具崩掉
        return ""
