"""``browser.engine`` 真有语义：``auto`` / ``chromium`` / ``chrome`` / ``msedge``。

背景：``browser.engine`` 曾经默认值就是框架名 ``playwright``，两个浏览器入口
（``integrations/browser_runtime.py`` 与 ``integrations/builtin_mcp/browser_server.py``）
也都把「chromium → chrome → msedge」写死在各自的 ``_launch`` 里——配置写 ``chrome``
仍会被自带 Chromium 顶掉。本文件钉住五件事：

1. 四种取值各自的候选列表（``auto`` 降级序 / ``chromium`` 只认自带 /
   ``chrome``、``msedge`` 只认系统通道）；
2. ``chromium`` 缺二进制时先装一次，再启动；
3. ``chrome`` / ``msedge`` 没装时回落 ``auto``，并把
   ``requested_engine`` / 实际 ``engine`` / ``engine_fallback_reason`` 交回，日志可读；
4. 非法值回落 ``auto`` 并 warning，不阻断启动；
5. 旧值 ``playwright`` 兼容成 ``auto``（不报错、不阻断）。
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from koven.integrations import browser_runtime
from koven.integrations.browser_engine import (
    BrowserLaunchFailed,
    engine_candidates,
    format_launch_line,
    launch_kwargs,
    launch_browser,
)
from koven.integrations.builtin_mcp import browser_server
from koven.storage.app_config import (
    BROWSER_ENGINES,
    DEFAULT_CONFIG,
    AppConfig,
    load_config,
)
from koven.storage.runtime_settings import browser_engine, describe_runtime_settings


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """隔离数据根：不读开发机真实 ``config.yaml``。"""

    target = tmp_path / "home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    return target


def _write_config(home: Path, text: str) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(text, encoding="utf-8")


class _FakeChromium:
    """记录每次 ``launch(**kwargs)``；``fail`` 里的引擎按「没装」报错。"""

    def __init__(self, fail: set[str] | None = None, *, reason: str = "is not found at C:/fake") -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail = fail or set()
        self.reason = reason

    async def launch(self, **kwargs: Any) -> Any:
        self.calls.append(dict(kwargs))
        engine = kwargs.get("channel") or "chromium"
        if engine in self.fail:
            raise RuntimeError(f"Chromium distribution '{engine}' {self.reason}")
        return SimpleNamespace(engine=engine)

    @property
    def attempted(self) -> list[str]:
        return [call.get("channel") or "chromium" for call in self.calls]


def _playwright(fake: _FakeChromium) -> Any:
    return SimpleNamespace(chromium=fake)


# ---------------------------------------------------------------------------
# (1) 四种取值的候选列表
# ---------------------------------------------------------------------------


def test_default_engine_is_auto() -> None:
    assert DEFAULT_CONFIG["browser"]["engine"] == "auto"
    assert AppConfig().browser.engine == "auto"
    assert browser_engine({}) == "auto"
    assert browser_engine(AppConfig()) == "auto"
    assert BROWSER_ENGINES == ("auto", "chromium", "chrome", "msedge")


def test_engine_candidates_per_value() -> None:
    assert engine_candidates("auto") == ("chromium", "chrome", "msedge")
    assert engine_candidates("chromium") == ("chromium",)
    assert engine_candidates("chrome") == ("chrome",)
    assert engine_candidates("msedge") == ("msedge",)
    # 未知值按 auto 处理（schema 之外的值不该让浏览器档整个不可用）。
    assert engine_candidates("bogus") == ("chromium", "chrome", "msedge")


def test_launch_kwargs_only_sets_channel_for_system_engines() -> None:
    assert launch_kwargs("chromium", headless=True) == {"headless": True}
    assert launch_kwargs("chrome", headless=False) == {"headless": False, "channel": "chrome"}
    assert launch_kwargs("msedge", headless=True) == {"headless": True, "channel": "msedge"}


def test_auto_falls_back_through_the_historical_order() -> None:
    """``auto``：chromium 起不来 → chrome → msedge；不装 = 不跳级。"""

    fake = _FakeChromium(fail={"chromium", "chrome"})
    outcome = asyncio.run(
        launch_browser(
            _playwright(fake),
            requested_engine="auto",
            headless=True,
            chromium_executable=lambda _pw: sys.executable,
        )
    )
    assert fake.attempted == ["chromium", "chrome", "msedge"]
    assert outcome.engine == "msedge"
    assert outcome.requested_engine == "auto"
    assert outcome.engine_fallback_reason == ""


def test_chromium_engine_only_uses_bundled_binary() -> None:
    """``chromium``：只启动自带 Chromium，系统通道连试都不试。"""

    fake = _FakeChromium()
    outcome = asyncio.run(
        launch_browser(
            _playwright(fake),
            requested_engine="chromium",
            headless=False,
            chromium_executable=lambda _pw: sys.executable,
        )
    )
    assert fake.attempted == ["chromium"]
    assert fake.calls == [{"headless": False}]
    assert outcome.engine == "chromium"
    assert outcome.engine_fallback_reason == ""

    # 自带 Chromium 起不来 → 直接失败，绝不偷偷换成系统 Chrome/Edge。
    broken = _FakeChromium(fail={"chromium"})
    with pytest.raises(BrowserLaunchFailed) as excinfo:
        asyncio.run(
            launch_browser(
                _playwright(broken),
                requested_engine="chromium",
                headless=True,
                chromium_executable=lambda _pw: sys.executable,
            )
        )
    assert broken.attempted == ["chromium"]
    assert "chromium" in str(excinfo.value)


def test_chromium_engine_installs_when_binary_missing() -> None:
    """``chromium`` 缺二进制：先 ``playwright install chromium`` 再启动。"""

    fake = _FakeChromium()
    installs: list[int] = []

    async def _install() -> str:
        installs.append(1)
        return "Chromium 安装完成"

    outcome = asyncio.run(
        launch_browser(
            _playwright(fake),
            requested_engine="chromium",
            headless=True,
            ensure_chromium=_install,
            chromium_executable=lambda _pw: "",
        )
    )
    assert installs == [1]
    assert fake.attempted == ["chromium"]
    assert outcome.engine == "chromium"
    assert outcome.install_note == "Chromium 安装完成"


# ---------------------------------------------------------------------------
# (2) chrome / msedge：只认系统通道，没装就回落 auto 并报原因
# ---------------------------------------------------------------------------


def test_msedge_engine_uses_only_the_system_channel() -> None:
    fake = _FakeChromium()
    outcome = asyncio.run(
        launch_browser(
            _playwright(fake),
            requested_engine="msedge",
            headless=True,
            chromium_executable=lambda _pw: sys.executable,
        )
    )
    assert fake.calls == [{"headless": True, "channel": "msedge"}]
    assert outcome.engine == "msedge"
    assert outcome.requested_engine == "msedge"
    assert outcome.engine_fallback_reason == ""


def test_chrome_missing_falls_back_to_auto_and_reports_reason() -> None:
    fake = _FakeChromium(fail={"chrome"})
    lines: list[str] = []
    outcome = asyncio.run(
        launch_browser(
            _playwright(fake),
            requested_engine="chrome",
            headless=True,
            chromium_executable=lambda _pw: sys.executable,
            log=lines.append,
        )
    )
    # 先只试 chrome，失败后回落到 auto（已试过的 chrome 不重复启动）。
    assert fake.attempted == ["chrome", "chromium"]
    assert outcome.engine == "chromium"
    assert outcome.requested_engine == "chrome"
    assert outcome.engine_fallback_reason == "chrome not installed"
    line = format_launch_line(outcome, headless=True, timeout_ms=45_000)
    assert line == (
        "browser → engine=auto requested=chrome fallback=chrome not installed"
        " actual=chromium headless=true timeout=45000ms"
    )
    assert any("fallback=chrome not installed" in entry for entry in lines)


def test_chrome_launch_failure_that_is_not_install_is_reported_differently() -> None:
    fake = _FakeChromium(fail={"chrome"}, reason="crashed on startup")
    outcome = asyncio.run(
        launch_browser(
            _playwright(fake),
            requested_engine="chrome",
            headless=True,
            chromium_executable=lambda _pw: sys.executable,
        )
    )
    assert outcome.engine_fallback_reason == "chrome launch failed"


# ---------------------------------------------------------------------------
# (3) 两个入口共用同一份选择逻辑（含日志与 meta）
# ---------------------------------------------------------------------------


def test_both_browser_entries_honor_engine_and_fallback(
    home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """``browser.engine: chrome`` 在 search/extract 档与 MCP 浏览器里决策一致。"""

    _write_config(home, "browser:\n  engine: chrome\n")
    monkeypatch.setattr(browser_runtime, "_chromium_executable", lambda _pw: sys.executable)
    monkeypatch.setattr(browser_server, "_chromium_executable", lambda _pw: sys.executable)

    host = browser_runtime._BrowserHost()
    host._apply_runtime_config()
    assert host.requested_engine == "chrome"

    fake = _FakeChromium(fail={"chrome"})
    with caplog.at_level(logging.INFO, logger="koven.integrations.browser_runtime"):
        asyncio.run(host._launch(_playwright(fake)))
    assert fake.attempted == ["chrome", "chromium"]
    assert host.engine == "chromium"
    assert host.engine_fallback_reason == "chrome not installed"
    log_text = "\n".join(record.getMessage() for record in caplog.records)
    assert "browser → engine=auto requested=chrome fallback=chrome not installed" in log_text

    session = browser_server._BrowserSession()
    session._apply_runtime_config()
    server_fake = _FakeChromium(fail={"chrome"})
    asyncio.run(session._launch(_playwright(server_fake)))
    assert server_fake.attempted == ["chrome", "chromium"]
    assert browser_server._meta(session) == {
        "engine": "chromium",
        "requested_engine": "chrome",
        "engine_fallback_reason": "chrome not installed",
    }


def test_browser_server_meta_reports_requested_engine_without_fallback(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(home, "browser:\n  engine: msedge\n")
    monkeypatch.setattr(browser_server, "_chromium_executable", lambda _pw: sys.executable)

    session = browser_server._BrowserSession()
    session._apply_runtime_config()
    asyncio.run(session._launch(_playwright(_FakeChromium())))
    assert browser_server._meta(session) == {
        "engine": "msedge",
        "requested_engine": "msedge",
        "engine_fallback_reason": "",
    }


# ---------------------------------------------------------------------------
# (4) 非法值 / (5) 旧值兼容
# ---------------------------------------------------------------------------


def test_invalid_engine_falls_back_to_auto_with_warning(
    home: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _write_config(home, "browser:\n  engine: firefox\n")
    with caplog.at_level(logging.WARNING, logger="koven.storage.app_config"):
        config = load_config()
    assert config.browser.engine == "auto"
    assert any("firefox" in record.getMessage() for record in caplog.records)

    # 运行期同口径：Mapping 输入也不会返回非法值。
    with caplog.at_level(logging.WARNING, logger="koven.storage.runtime_settings"):
        assert browser_engine({"browser": {"engine": "firefox"}}) == "auto"
    assert any("firefox" in record.getMessage() for record in caplog.records)


def test_legacy_playwright_value_is_read_as_auto(
    home: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """旧配置里的 ``playwright``（框架名）→ ``auto``，warn 但不报错、不阻断启动。"""

    _write_config(home, "browser:\n  engine: playwright\n")
    with caplog.at_level(logging.WARNING, logger="koven.storage.app_config"):
        config = load_config()
    assert config.browser.engine == "auto"
    assert any("playwright" in record.getMessage() for record in caplog.records)

    # 启动日志如实打出「生效值 + 用户原值」，不静默改口径。
    lines = describe_runtime_settings({"browser": {"engine": "playwright"}})
    browser_line = next(line for line in lines if line.startswith("browser →"))
    assert "engine=auto" in browser_line
    assert "requested=playwright" in browser_line
