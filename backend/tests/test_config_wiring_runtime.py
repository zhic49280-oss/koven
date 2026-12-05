"""四个运行时设置键真的接线：``terminal.shell`` / ``terminal.timeout_s`` /
``browser.headless`` / ``browser.timeout_s``。

为什么需要这组测试：这四个键以前「能写、能过 schema 校验、运行时不读」，用户改完
没有任何变化（``docs/INSTALL.md`` 里明说只做校验）。本文件钉住四件事：

1. **shell 优先级链**：工具显式入参 > ``KOVEN_SHELL`` > ``config.terminal.shell``
   > ``auto`` 探测，四个分支各一条；无效值 warning 后回落，绝不抛；
2. **命令超时**：默认值来自 ``config.terminal.timeout_s``，工具入参仍可覆盖；
3. **browser.headless**：两个浏览器入口（``integrations/browser_runtime.py`` 与
   ``integrations/builtin_mcp/browser_server.py``）都把配置传进启动参数；
4. **browser.timeout_s**：同一份配置换算成毫秒，两处默认值不再分叉。
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from koven.integrations import browser_runtime
from koven.integrations.builtin_mcp import browser_server
from koven.storage import shell_env
from koven.storage.app_config import AppConfig
from koven.storage.bootstrap import bootstrap
from koven.storage.paths import AppPaths
from koven.storage.runtime_settings import (
    browser_headless,
    browser_timeout_ms,
    describe_runtime_settings,
    load_runtime_config,
    runtime_shell,
    shell_preference,
    terminal_timeout_sec,
)
from koven.storage.shell_env import resolve_shell
from koven.tools import builtin_tools
from koven.tools.base import ToolContext


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """隔离数据根：测试永远不会读到开发机真实的 ``config.yaml``。"""

    target = tmp_path / "home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    monkeypatch.delenv("KOVEN_SHELL", raising=False)
    return target


def _write_config(home: Path, text: str) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(text, encoding="utf-8")


@pytest.fixture()
def fake_shells(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """把 shell 探测固定成「pwsh/powershell/cmd 都装好」，避免依赖本机环境。"""

    paths = {
        "pwsh": "C:/fake/pwsh.exe",
        "powershell": "C:/fake/powershell.exe",
        "cmd": "C:/fake/cmd.exe",
    }
    monkeypatch.setattr(shell_env, "_which", lambda name: paths.get(name, ""))
    monkeypatch.setattr(
        shell_env, "_ps_version", lambda exe: "7.4" if "pwsh" in exe else "5.1"
    )
    monkeypatch.setenv("COMSPEC", paths["cmd"])
    return paths


# ---------------------------------------------------------------------------
# (a) terminal.shell：优先级链四个分支
# ---------------------------------------------------------------------------


def test_shell_tool_argument_beats_env_and_config(
    fake_shells: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KOVEN_SHELL", "pwsh")
    spec = resolve_shell("powershell", configured="cmd")
    assert spec.kind == "powershell"
    assert spec.source == "tool-arg"
    assert spec.preference == "powershell"


def test_shell_env_beats_config(
    fake_shells: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KOVEN_SHELL", "pwsh")
    spec = resolve_shell(configured="cmd")
    assert spec.kind == "pwsh"
    assert spec.source == "KOVEN_SHELL"


def test_shell_config_used_when_env_absent(
    fake_shells: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KOVEN_SHELL", raising=False)
    spec = resolve_shell(configured="cmd")
    assert spec.kind == "cmd"
    assert spec.source == "config.terminal.shell"


def test_shell_auto_detect_order_when_nothing_configured(
    fake_shells: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KOVEN_SHELL", raising=False)
    spec = resolve_shell(configured="auto")
    # pwsh 存在 → 选 pwsh；preference 仍是 auto，来源标明「从 config 的 auto 探测而来」。
    assert spec.kind == "pwsh"
    assert spec.preference == "auto"
    assert spec.source.startswith("auto-detect")


def test_runtime_shell_reads_config_file(home: Path, fake_shells: dict[str, str]) -> None:
    """配置写在磁盘上时，``runtime_shell()`` 必须读到它（不是只看 env）。"""

    _write_config(home, "terminal:\n  shell: cmd\n")
    spec = runtime_shell()
    assert spec.kind == "cmd"
    assert spec.source == "config.terminal.shell"


# ---------------------------------------------------------------------------
# (d) 无效值 warning + 回落，不抛异常
# ---------------------------------------------------------------------------


def test_invalid_configured_shell_warns_and_falls_back(
    fake_shells: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.delenv("KOVEN_SHELL", raising=False)
    with caplog.at_level(logging.WARNING, logger="koven.storage.shell_env"):
        spec = resolve_shell(configured="bash")
    assert spec.kind in {"pwsh", "powershell", "cmd"}
    assert any("bash" in record.message for record in caplog.records)


def test_missing_requested_shell_falls_back(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """配置要 pwsh 但机器上没装：warning + 回落到探测结果，不抛。"""

    monkeypatch.delenv("KOVEN_SHELL", raising=False)
    monkeypatch.setattr(
        shell_env, "_which", lambda name: "C:/fake/powershell.exe" if name == "powershell" else ""
    )
    monkeypatch.setattr(shell_env, "_ps_version", lambda exe: "5.1")
    with caplog.at_level(logging.WARNING, logger="koven.storage.shell_env"):
        spec = resolve_shell(configured="pwsh")
    assert spec.kind == "powershell"
    assert any("pwsh" in record.message for record in caplog.records)


def test_invalid_shell_in_config_file_does_not_raise(
    home: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """schema 之外的 shell 值：读配置回落默认值 + warning，调用方拿到 auto。"""

    _write_config(home, "terminal:\n  shell: bash\n")
    with caplog.at_level(logging.WARNING, logger="koven.storage.runtime_settings"):
        config = load_runtime_config()
    assert config.terminal.shell == "auto"
    assert shell_preference(config) == "auto"
    assert caplog.records  # 至少有一条可读的 warning


# ---------------------------------------------------------------------------
# (b) terminal.timeout_s：默认值来自配置，工具入参仍可覆盖
# ---------------------------------------------------------------------------


def test_terminal_timeout_comes_from_config() -> None:
    config = AppConfig.model_validate({"terminal": {"timeout_s": 7}})
    assert terminal_timeout_sec(config) == 7
    # 配置缺失 → 常量兜底（120s，单一事实源在 runtime_settings）。
    assert terminal_timeout_sec(AppConfig()) == 120


def test_terminal_timeout_reads_config_file(home: Path) -> None:
    _write_config(home, "terminal:\n  timeout_s: 9\n")
    assert terminal_timeout_sec(load_runtime_config()) == 9


class _FakeProc:
    """捕获 ``communicate(timeout=...)`` 的假子进程（不真跑命令，测试才够快）。"""

    def __init__(self, argv: list[str], **kwargs: Any) -> None:
        self.argv = argv
        self.kwargs = kwargs
        self.pid = 4242
        self.returncode = 0
        self.timeouts: list[float | None] = []

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        self.timeouts.append(timeout)
        return "fake-out", ""


def _patch_popen(monkeypatch: pytest.MonkeyPatch) -> list[_FakeProc]:
    created: list[_FakeProc] = []

    def _factory(argv: list[str], **kwargs: Any) -> _FakeProc:
        proc = _FakeProc(argv, **kwargs)
        created.append(proc)
        return proc

    fake_module = SimpleNamespace(
        Popen=_factory,
        DEVNULL=subprocess.DEVNULL,
        PIPE=subprocess.PIPE,
        CREATE_NEW_PROCESS_GROUP=0,
        CREATE_NO_WINDOW=0,
        TimeoutExpired=subprocess.TimeoutExpired,
    )
    monkeypatch.setattr(builtin_tools, "subprocess", fake_module)
    return created


def _run(monkeypatch: pytest.MonkeyPatch, worktree: Path, config: AppConfig, args: dict[str, Any]):
    created = _patch_popen(monkeypatch)
    ctx = ToolContext(
        session_id="s1",
        role="backend",
        worktree_path=str(worktree),
        extras={"app_config": config},
    )
    result = asyncio.run(builtin_tools.execute(ctx, "run_command", args))
    assert created, "run_command 没有启动子进程"
    return result, created[0]


def test_run_command_uses_configured_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = AppConfig.model_validate({"terminal": {"timeout_s": 5}})
    result, proc = _run(monkeypatch, tmp_path, config, {"command": "echo hi"})
    assert proc.timeouts == [5]
    assert result.meta["timeout_sec"] == 5


def test_run_command_explicit_arg_overrides_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = AppConfig.model_validate({"terminal": {"timeout_s": 300}})
    result, proc = _run(monkeypatch, tmp_path, config, {"command": "echo hi", "timeout_sec": 3})
    assert proc.timeouts == [3]
    assert result.meta["timeout_sec"] == 3


# ---------------------------------------------------------------------------
# (c) browser.headless / browser.timeout_s：两个入口都读配置
# ---------------------------------------------------------------------------

BROWSER_CONFIG = "browser:\n  headless: false\n  timeout_s: 45\n"


def test_browser_runtime_applies_headless_and_timeout(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(home, BROWSER_CONFIG)
    monkeypatch.setattr(browser_runtime, "_chromium_executable", lambda _pw: sys.executable)

    host = browser_runtime._BrowserHost()
    host._apply_runtime_config()
    assert host.headless is False
    assert host.timeout_ms == 45_000

    calls: list[dict[str, Any]] = []

    class _Chromium:
        async def launch(self, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return object()

    fake_playwright = SimpleNamespace(chromium=_Chromium())
    asyncio.run(host._launch(fake_playwright))
    assert calls and calls[0]["headless"] is False


def test_browser_server_applies_headless_and_timeout(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(home, BROWSER_CONFIG)
    monkeypatch.setattr(browser_server, "_chromium_executable", lambda _pw: sys.executable)

    session = browser_server._BrowserSession()
    session._apply_runtime_config()
    assert session.headless is False
    assert session.timeout_ms == 45_000
    # 工具入参缺省时用配置值；显式入参仍然优先。
    assert browser_server._timeout_ms({}) == 45_000
    assert browser_server._timeout_ms({"timeout_ms": 1234}) == 1234

    calls: list[dict[str, Any]] = []

    class _Chromium:
        async def launch(self, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return object()

    asyncio.run(session._launch(SimpleNamespace(chromium=_Chromium())))
    assert calls and calls[0]["headless"] is False


def test_browser_adapters_default_timeout_from_config(home: Path) -> None:
    _write_config(home, BROWSER_CONFIG)
    assert browser_runtime.PlaywrightFetch()._timeout_ms == 45_000
    assert browser_runtime.PlaywrightSearch()._timeout_ms == 45_000
    # 显式入参优先，且夹在 1s..600s。
    assert browser_runtime.PlaywrightFetch(timeout_ms=2_000)._timeout_ms == 2_000


def test_browser_defaults_converge_on_one_constant() -> None:
    """两个入口的默认值必须来自同一处（以前 15s / 30s 各自为政）。"""

    from koven.storage.runtime_settings import DEFAULT_BROWSER_TIMEOUT_MS

    assert browser_runtime.DEFAULT_TIMEOUT_MS == DEFAULT_BROWSER_TIMEOUT_MS
    assert browser_server.DEFAULT_TIMEOUT_MS == DEFAULT_BROWSER_TIMEOUT_MS


def test_browser_invalid_values_fall_back(home: Path) -> None:
    """``headless: maybe`` 这类值不抛异常，回落默认 True。"""

    config = AppConfig.model_validate({"browser": {"headless": True}})
    assert browser_headless({"browser": {"headless": "maybe"}}) is True
    assert browser_headless(config) is True
    assert browser_timeout_ms({"browser": {"timeout_s": "oops"}}) == 30_000


# ---------------------------------------------------------------------------
# (4) 启动日志：实际生效值必须可读
# ---------------------------------------------------------------------------


def test_describe_runtime_settings_reports_effective_values(
    home: Path, fake_shells: dict[str, str]
) -> None:
    _write_config(
        home,
        "terminal:\n  shell: cmd\n  timeout_s: 60\nbrowser:\n  headless: false\n  timeout_s: 45\n",
    )
    lines = describe_runtime_settings()
    terminal_line = next(line for line in lines if line.startswith("terminal →"))
    browser_line = next(line for line in lines if line.startswith("browser →"))
    assert "shell=cmd" in terminal_line
    assert "timeout=60s" in terminal_line
    assert "source=config.terminal.shell" in terminal_line
    assert "headless=false" in browser_line
    assert "timeout=45s (45000ms)" in browser_line


def test_bootstrap_emits_runtime_settings(home: Path, fake_shells: dict[str, str]) -> None:
    _write_config(home, "browser:\n  headless: false\n")
    lines: list[str] = []
    bootstrap(AppPaths(home), warn=lines.append)
    assert any(line.startswith("terminal →") for line in lines)
    assert any("headless=false" in line for line in lines if line.startswith("browser →"))
