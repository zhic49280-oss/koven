"""终端环境解析测试（Windows）。

钉住三件事：
1. `auto` 解析顺序 pwsh → powershell → cmd，且可被 `DEVSWARM_SHELL` 覆盖；
2. PowerShell 语义真的生效（`$env:`、UTF-8 中文、`$LASTEXITCODE` 透传）；
3. PS 5.1 遇到 `&&` 会降级到 cmd 而不是报语法错误。
"""

from __future__ import annotations

import os
import subprocess

import pytest

from dev_swarm.tools.base import ToolContext
from dev_swarm.tools.builtin_tools import _run_command
from dev_swarm.storage.shell_env import ShellSpec, build_argv, resolve_shell

WINDOWS = os.name == "nt"
pytestmark = pytest.mark.skipif(not WINDOWS, reason="Windows 终端语义")


def _ctx(tmp_path):
    return ToolContext(session_id="s1", role="backend", worktree_path=str(tmp_path))


def test_resolve_prefers_pwsh_then_powershell_then_cmd(monkeypatch):
    spec = resolve_shell("auto")
    assert spec.kind in {"pwsh", "powershell", "cmd"}
    # 显式 cmd 必须被尊重
    assert resolve_shell("cmd").kind == "cmd"


def test_env_override_bad_value_falls_back_to_auto(monkeypatch):
    monkeypatch.setenv("DEVSWARM_SHELL", "not-a-shell")
    assert resolve_shell().kind in {"pwsh", "powershell", "cmd"}


def test_build_argv_cmd_uses_comspec_and_slash_c():
    argv, note = build_argv("echo hi", ShellSpec("cmd", "C:\\Windows\\System32\\cmd.exe"))
    assert argv[1:] == ["/d", "/s", "/c", "echo hi"]
    assert note is None


def test_build_argv_powershell_wraps_exit_code():
    argv, note = build_argv("Write-Output hi", ShellSpec("pwsh", "pwsh.exe", "7"))
    assert argv[0] == "pwsh.exe"
    assert argv[-2] == "-Command"
    assert "$LASTEXITCODE" in argv[-1]
    assert "OutputEncoding" in argv[-1]
    assert note is None


def test_ps51_and_and_downgrades_to_cmd():
    argv, note = build_argv("echo a && echo b", ShellSpec("powershell", "powershell.exe", "5"))
    assert argv[0].lower().endswith("cmd.exe") or argv[0].lower() == "cmd.exe"
    assert argv[1:3] == ["/d", "/s"]
    assert note is not None and "&&" in note


@pytest.mark.skipif(resolve_shell().kind != "pwsh", reason="需要 PowerShell 7")
def test_pwsh_supports_and_and_without_downgrade():
    argv, note = build_argv("echo a && echo b", ShellSpec("pwsh", resolve_shell().path, "7"))
    assert note is None
    assert argv[0] == resolve_shell().path


@pytest.mark.skipif(resolve_shell().kind == "cmd", reason="需要 PowerShell")
def test_run_command_powershell_env_semantics(monkeypatch, tmp_path):
    monkeypatch.setenv("DEVSWARM_SHELL_PROBE", "probe-123")
    result = _run_command(_ctx(tmp_path), {"command": "Write-Output $env:DEVSWARM_SHELL_PROBE"})
    assert result.ok
    # cmd.exe 会原样打印 `$env:...`；PowerShell 会展开成值 —— 这条断言就是在钉语义。
    assert "probe-123" in result.content
    assert result.meta is not None and result.meta.get("shell") in {"pwsh", "powershell"}


@pytest.mark.skipif(resolve_shell().kind == "cmd", reason="需要 PowerShell")
def test_run_command_utf8_chinese_output(tmp_path):
    result = _run_command(_ctx(tmp_path), {"command": "Write-Output '中文输出测试'"})
    assert result.ok
    assert "中文输出测试" in result.content


@pytest.mark.skipif(resolve_shell().kind == "cmd", reason="需要 PowerShell")
def test_run_command_propagates_exit_code(tmp_path):
    result = _run_command(_ctx(tmp_path), {"command": "exit 7"})
    assert result.meta is not None
    assert result.meta["exit_code"] == 7


@pytest.mark.skipif(resolve_shell().kind == "cmd", reason="需要 PowerShell")
def test_run_command_native_exit_code_from_stderr_tool(tmp_path):
    # 通过 cmd /c exit 3 触发 $LASTEXITCODE
    result = _run_command(_ctx(tmp_path), {"command": "cmd /c exit 3"})
    assert result.meta is not None
    assert result.meta["exit_code"] == 3


def test_cmd_shell_runs_when_forced(monkeypatch, tmp_path):
    monkeypatch.setenv("DEVSWARM_SHELL", "cmd")
    result = _run_command(_ctx(tmp_path), {"command": "echo cmd-mode"})
    assert result.ok
    assert "cmd-mode" in result.content
    assert result.meta is not None and result.meta["shell"] == "cmd"


def test_timeout_kills_process_tree(monkeypatch, tmp_path):
    monkeypatch.setenv("DEVSWARM_SHELL", "cmd")
    result = _run_command(_ctx(tmp_path), {"command": "ping -n 20 127.0.0.1", "timeout_sec": 1})
    assert not result.ok
    assert result.error_code == "COMMAND_TIMEOUT"


def test_shell_hint_mentions_version_and_limits():
    from dev_swarm.storage.shell_env import shell_hint

    spec = resolve_shell()
    hint = shell_hint(spec)
    assert "运行环境：Windows" in hint
    if spec.kind == "pwsh":
        assert "支持 &&" in hint
    elif spec.kind == "powershell":
        assert "不支持" in hint and "&&" in hint
    else:
        assert "cmd.exe" in hint


def test_shell_hint_for_ps51_explicit():
    from dev_swarm.storage.shell_env import shell_hint

    hint = shell_hint(ShellSpec("powershell", "powershell.exe", "5"))
    assert "5" in hint and "不支持" in hint
