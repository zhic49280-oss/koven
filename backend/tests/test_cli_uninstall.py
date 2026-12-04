"""``koven uninstall`` 验收：Windows 受管环境必须排到本进程退出后再删。

背景（2026-12-04 实测）：``uv tool uninstall`` 要删的正是**正在运行的 venv**，Windows
直接报 ``os error 5 拒绝访问``——就地卸载在受管环境下 100% 失败。所以受管环境改为
「本进程退出后由系统 PowerShell 完成」，就地卸载只保留给 POSIX 与外部环境。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from koven import cli


@pytest.fixture()
def home(tmp_path: Path) -> Path:
    target = tmp_path / "koven-home"
    target.mkdir(parents=True, exist_ok=True)
    return target


def _fake_popen(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    class _Proc:
        pid = 4242

        def __init__(self, argv, **_kwargs):
            calls.append(list(argv))

    monkeypatch.setattr(cli.subprocess, "Popen", _Proc)
    return calls


def _forbid_run(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*_a, **_k):  # pragma: no cover - 受管环境不该就地跑 uv
        raise AssertionError("受管环境不得就地 uv uninstall")

    monkeypatch.setattr(cli.subprocess, "run", _boom)


def test_deferred_uninstall_command_waits_then_removes(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """排队的命令必须：等本进程 PID → uninstall → 删桌面壳 → (--purge) 删 home。"""

    calls = _fake_popen(monkeypatch)
    monkeypatch.setattr(cli.shutil, "which", lambda *a, **k: "C:/fake/powershell.exe")
    desktop = home / "desktop"
    (desktop / "app").mkdir(parents=True)

    log = cli._queue_cli_uninstall_after_exit("uv", home, desktop_root=desktop, purge=True)

    assert log == home / "logs" / "cli-uninstall.log"
    assert len(calls) == 1
    argv = calls[0]
    assert argv[0] == "C:/fake/powershell.exe"
    script = argv[-1]
    assert f"Wait-Process -Id {os.getpid()}" in script
    assert "tool uninstall 'koven-agent'" in script
    assert f"Remove-Item -LiteralPath '{desktop}'" in script
    assert f"Remove-Item -LiteralPath '{home}'" in script


def test_deferred_uninstall_without_purge_keeps_home(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_popen(monkeypatch)
    monkeypatch.setattr(cli.shutil, "which", lambda *a, **k: "C:/fake/powershell.exe")

    cli._queue_cli_uninstall_after_exit("uv", home, desktop_root=home / "desktop", purge=False)

    script = calls[0][-1]
    assert f"Remove-Item -LiteralPath '{home}'" not in script


def test_deferred_needs_powershell(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没有 powershell 就如实返回 None，交给调用方就地尝试（不假装已安排）。"""

    monkeypatch.setattr(cli.shutil, "which", lambda *a, **k: None)
    assert cli._queue_cli_uninstall_after_exit(
        "uv", home, desktop_root=home / "desktop", purge=False
    ) is None


def test_managed_uninstall_on_windows_never_runs_uv_in_place(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Windows 受管环境：只排队，不就地 `uv tool uninstall`（会 os error 5）。"""

    calls = _fake_popen(monkeypatch)
    _forbid_run(monkeypatch)
    monkeypatch.setattr(cli, "_defer_managed_uninstall", lambda: True)
    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("uv", "uv（测试）"))
    monkeypatch.setattr(cli, "_resolve_cli_tool", lambda name, home_: "C:/fake/uv.exe")
    monkeypatch.setattr(cli.shutil, "which", lambda *a, **k: "C:/fake/powershell.exe")
    monkeypatch.setattr(cli, "_remove_user_path_entry", lambda _path: False)

    code = cli.main(["uninstall", "--yes", "--home", str(home)])

    out = capsys.readouterr().out
    assert code == 0, out
    assert len(calls) == 1 and calls[0][0] == "C:/fake/powershell.exe"
    assert "Uninstall queued" in out


def test_posix_uninstall_still_runs_in_place(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """非 Windows：就地删（立即可见），不起后台进程。"""

    runs: list[list[str]] = []

    class _Done:
        returncode = 0

    def _run(argv, **_kwargs):
        runs.append(list(argv))
        return _Done()

    monkeypatch.setattr(cli.subprocess, "run", _run)
    monkeypatch.setattr(cli, "_defer_managed_uninstall", lambda: False)
    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("uv", "uv（测试）"))
    monkeypatch.setattr(cli, "_resolve_cli_tool", lambda name, home_: "C:/fake/uv.exe")
    monkeypatch.setattr(cli, "_remove_user_path_entry", lambda _path: False)

    def _forbid_popen(*_a, **_k):  # pragma: no cover - 非 Windows 不该起后台进程
        raise AssertionError("非 Windows 不该排队")

    monkeypatch.setattr(cli.subprocess, "Popen", _forbid_popen)

    assert cli.main(["uninstall", "--yes", "--home", str(home)]) == 0
    assert runs == [["C:/fake/uv.exe", "tool", "uninstall", cli.CLI_DIST_NAME]]


def test_dry_run_never_spawns_or_runs(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "_defer_managed_uninstall", lambda: True)
    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("uv", "uv（测试）"))
    monkeypatch.setattr(cli, "_resolve_cli_tool", lambda name, home_: "C:/fake/uv.exe")
    _forbid_run(monkeypatch)
    monkeypatch.setattr(cli.subprocess, "Popen", _raise_popen())

    code = cli.main(["uninstall", "--dry-run", "--home", str(home)])

    out = capsys.readouterr().out
    assert code == 0
    assert "Dry run" in out


def _raise_popen():
    def _popen(*_a, **_k):  # pragma: no cover - dry-run 不该起任何进程
        raise AssertionError("--dry-run 不得起进程")

    return _popen


def test_every_subcommand_help_formats() -> None:
    """每个子命令的 ``--help`` 都要能排版。

    回归：``uninstall --home`` 的 help 里写了单个 ``%LOCALAPPDATA%``，argparse 按
    ``%`` 格式化直接抛 ``ValueError: unsupported format character 'O'``，
    ``koven uninstall --help`` 崩溃（0.2.20 实测）。help 文本里的百分号必须写 ``%%``。
    """

    parser = cli.build_parser()
    subparsers = [action for action in parser._actions if hasattr(action, "choices") and action.choices]
    assert subparsers, "argparse 结构变了：没找到子命令"
    for subparser in subparsers[0].choices.values():
        text = subparser.format_help()
        assert "usage:" in text
