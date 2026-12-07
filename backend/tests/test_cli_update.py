"""``koven update`` 验收：CLI 自动升级、``--check`` 只读、失败不阻断、三段输出。

覆盖：

1. 检查模式：只读、不起子进程、不创建任何目录；
2. pipx 安装：真调 ``pipx upgrade <dist>``（subprocess 被替身捕获，断言 argv）、
   回显子进程输出、升级后说明「重启后生效」；
3. uv tool 安装：真调 ``uv tool upgrade <name>``；
4. 源码/普通 pip：不执行任何升级命令，只提示；
5. 升级失败（含 Windows 文件占用）：不中断，桌面壳照样换版，末尾汇总失败项；
6. 桌面壳未装/坏来源：旧版本保留，CLI 段与数据段照常输出；
7. ``--desktop-only`` 跳过 CLI 段；
8. 同版本跳过：latest wheel 与已装版本相同 → 不起安装子进程、不出现 ``--force``；
9. 受管环境（uv tool / pipx venv）内：不就地安装，改为生成「等父 PID 退出 + 安装」
   的 helper 脚本并分离启动，输出进 ``<home>/logs/cli-upgrade.log``；
10. 外部环境：仍按原行为就地 ``--force`` 安装。

所有测试都带 ``--no-shortcut``，且 ``--from`` 指向本地目录，绝不联网。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterable

import pytest

from koven import cli

_REAL_DESKTOP_APP_RUNNING = cli._desktop_app_running


@pytest.fixture(autouse=True)
def _desktop_not_running(monkeypatch: pytest.MonkeyPatch) -> None:
    """默认假装桌面壳没在跑。

    真机上 Koven.exe 可能正开着；`_run_cli_upgrade_flow` 会因此拒绝升级（正确行为），
    但那会让所有升级用例在本机红灯。需要验证拒绝逻辑的用例自己改回 True。
    """

    monkeypatch.setattr(cli, "_desktop_app_running", lambda: False)


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """隔离数据根；``--check`` 必须保持只读，所以不预先创建。"""

    target = tmp_path / "koven-home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    return target


def _make_unpacked(root: Path, version: str, *, marker: str = "v1") -> Path:
    """造一个最小的 electron win-unpacked 目录（主程序 + resources + 版本文件）。"""

    root.mkdir(parents=True, exist_ok=True)
    (root / "Koven.exe").write_bytes(b"MZ fake electron main " + marker.encode("utf-8"))
    (root / "resources").mkdir(exist_ok=True)
    (root / "resources" / "app.asar").write_bytes(b"asar-" + marker.encode("utf-8"))
    (root / "version").write_text(version, encoding="utf-8")
    return root


def _manifest(home: Path) -> dict:
    return json.loads((home / "desktop" / "desktop.json").read_text(encoding="utf-8"))


def _accept_pipx_and_uv(monkeypatch: pytest.MonkeyPatch) -> None:
    """让 ``shutil.which`` 对 pipx/uv 返回假路径（其他查询仍走真实实现）。"""

    real_which = cli.shutil.which

    def _which(name: str, *args: object, **kwargs: object) -> str | None:
        if name in {"pipx", "uv"}:
            return f"C:/fake/bin/{name}.exe"
        return real_which(name, *args, **kwargs)

    monkeypatch.setattr(cli.shutil, "which", _which)


def _install_fake_popen(
    monkeypatch: pytest.MonkeyPatch, *, code: int = 0, lines: Iterable[str] = ()
) -> list[list[str]]:
    """把 ``subprocess.Popen`` 换成立即返回的替身，记录每次 argv。"""

    calls: list[list[str]] = []

    class _FakeProcess:
        def __init__(self, argv: list[str], **_kwargs: object) -> None:
            calls.append(list(argv))
            self.stdout = iter([f"{line}\n" for line in lines])
            self._code = code
            self.killed = False

        def wait(self, timeout: float | None = None) -> int:
            return self._code

        def kill(self) -> None:
            self.killed = True
            self._code = -9

    # 升级前的「取 Release 最新 wheel」会走 subprocess.run（内部用 Popen），
    # 与替身冲突；升级命令本身的断言不需要真实下载，统一 stub 成「取不到」。
    monkeypatch.setattr(cli, "_download_latest_cli_wheel", lambda _work: None)
    # 迁移自管 uv 会联网/复制：单测一律 stub 成失败（不改变断言的行为）。
    monkeypatch.setattr(cli, "_install_managed_uv", lambda _home: "")
    monkeypatch.setattr(cli.subprocess, "Popen", _FakeProcess)
    return calls


def test_check_reports_three_sections_without_touching_disk(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--check``：三段都要有，pipx 建议命令要准，且零副作用。"""

    monkeypatch.setattr(
        cli.sys,
        "executable",
        "C:/Users/demo/.local/pipx/venvs/koven-agent/Scripts/python.exe",
    )

    import subprocess as _sp

    def _read_only_spawn(argv: object, *_args: object, **_kwargs: object) -> object:
        # --check 允许只读地查 Release（gh release view），但绝不能执行安装。
        text = " ".join(str(part) for part in (argv or []))
        if "release" in text and "view" in text:
            return _sp.CompletedProcess(argv, 1, stdout="", stderr="gh 不可用（测试）")
        raise AssertionError(f"update --check 不得起子进程或执行安装：{text}")

    monkeypatch.setattr(cli.subprocess, "run", _read_only_spawn)
    monkeypatch.setattr(cli.subprocess, "Popen", _read_only_spawn)

    code = cli.main(["update", "--check"])

    out = capsys.readouterr().out
    assert code == 0
    assert "Koven update check" in out
    assert "→ Installed: CLI" in out and cli.__version__ in out
    assert "→ Desktop: not installed" in out
    assert not home.exists()  # 只读：连数据根都不创建


def test_check_with_installed_desktop_uses_uv_hint(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """uv tool 安装的解释器 → ``uv tool upgrade``；已装桌面壳只报版本，不改版本。"""

    source = _make_unpacked(tmp_path / "win-unpacked", "1.0.0")
    assert cli.main(["desktop", "install", "--from", str(source), "--no-shortcut"]) == 0
    before = _manifest(home)
    capsys.readouterr()

    monkeypatch.setattr(
        cli.sys,
        "executable",
        "C:/Users/demo/AppData/Roaming/uv/tools/koven-agent/Scripts/python.exe",
    )

    code = cli.main(["update", "--check"])

    out = capsys.readouterr().out
    assert code == 0
    assert "→ CLI" in out and "up to date" in out
    assert "→ Desktop: 1.0.0" in out
    assert _manifest(home) == before  # check 不换版


def test_update_executes_pipx_upgrade_and_updates_desktop(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """pipx 安装：不询问确认，直接跑 ``pipx upgrade <dist>``，再换桌面壳。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("pipx", "pipx（测试）"))
    _accept_pipx_and_uv(monkeypatch)
    calls = _install_fake_popen(
        monkeypatch,
        code=0,
        lines=["upgraded koven-agent 1.0.0 -> 2.0.0", "done"],
    )
    # 升级后磁盘上的版本变了：要给出「重启后生效」的说明。
    monkeypatch.setattr(cli, "_installed_cli_version", lambda: "2.0.0")

    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    new = _make_unpacked(tmp_path / "new" / "win-unpacked", "2.0.0", marker="new")
    assert cli.main(["desktop", "install", "--from", str(old), "--no-shortcut"]) == 0
    capsys.readouterr()

    code = cli.main(["update", "--from", str(new), "--no-shortcut"])

    out = capsys.readouterr().out
    assert code == 0
    assert calls == [[f"C:/fake/bin/pipx.exe", "upgrade", cli.CLI_DIST_NAME]]
    assert "installed 2.0.0 (restart koven to use)" in out
    assert out.index("→ CLI") < out.index("→ Desktop")
    assert "2.0.0" in out
    record = _manifest(home)
    assert record["version"] == "2.0.0"
    assert record["previous_version"] == "1.0.0"
    assert (home / "desktop" / "app" / "Koven.exe").read_bytes() == b"MZ fake electron main new"
    assert "✓ Update complete" in out


def test_update_executes_uv_tool_upgrade(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """uv tool 安装：跑 ``uv tool upgrade <name>``，桌面壳同样换版。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("uv", "uv（测试）"))
    _accept_pipx_and_uv(monkeypatch)
    calls = _install_fake_popen(monkeypatch, code=0, lines=["Updated koven-agent"])
    monkeypatch.setattr(cli, "_installed_cli_version", lambda: cli.__version__)

    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    new = _make_unpacked(tmp_path / "new" / "win-unpacked", "2.0.0", marker="new")
    assert cli.main(["desktop", "install", "--from", str(old), "--no-shortcut"]) == 0
    capsys.readouterr()

    code = cli.main(["update", "--from", str(new), "--no-shortcut"])

    out = capsys.readouterr().out
    assert code == 0
    assert calls == [[f"C:/fake/bin/uv.exe", "tool", "upgrade", cli.CLI_DIST_NAME]]
    assert "installed" in out
    assert _manifest(home)["version"] == "2.0.0"


@pytest.mark.parametrize("kind", ["source", "pip"])
def test_update_source_or_pip_never_spawns(
    kind: str,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """源码/普通 pip 安装：只提示命令，绝不起子进程，也照样更新桌面壳。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: (kind, f"{kind}（测试）"))
    _accept_pipx_and_uv(monkeypatch)

    def _no_spawn(*_args: object, **_kwargs: object) -> None:  # pragma: no cover - 不该被调用
        raise AssertionError("源码/pip 安装不得自动执行升级")

    monkeypatch.setattr(cli.subprocess, "Popen", _no_spawn)

    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    new = _make_unpacked(tmp_path / "new" / "win-unpacked", "2.0.0", marker="new")
    assert cli.main(["desktop", "install", "--from", str(old), "--no-shortcut"]) == 0
    capsys.readouterr()

    code = cli.main(["update", "--from", str(new), "--no-shortcut"])

    out = capsys.readouterr().out
    assert code == 0
    assert "not managed here" in out
    assert cli._cli_upgrade_hint(kind) in out
    assert _manifest(home)["version"] == "2.0.0"


def test_update_cli_failure_still_updates_desktop_and_summarizes(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """pipx 升级失败（Windows 文件占用）：不中断，桌面壳照换，末尾汇总失败。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("pipx", "pipx（测试）"))
    _accept_pipx_and_uv(monkeypatch)
    _install_fake_popen(
        monkeypatch,
        code=1,
        lines=[
            "Installing collected packages: koven-agent",
            "ERROR: Could not install packages due to an OSError: [WinError 32] "
            "另一个程序正在使用此文件，进程无法访问。",
        ],
    )
    monkeypatch.setattr(cli, "_installed_cli_version", lambda: cli.__version__)

    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    new = _make_unpacked(tmp_path / "new" / "win-unpacked", "2.0.0", marker="new")
    assert cli.main(["desktop", "install", "--from", str(old), "--no-shortcut"]) == 0
    capsys.readouterr()

    # 桌面壳有可用来源（--from），但 CLI 段已经失败：桌面壳仍要换到 2.0.0。
    code = cli.main(["update", "--from", str(new), "--no-shortcut"])

    out = capsys.readouterr().out
    assert code == 1
    assert "✗ exit 1" in out
    assert "files locked" in out
    assert "→ Desktop" in out
    assert "✗ Update finished" in out and "- CLI:" in out
    assert "2.0.0" in out
    assert _manifest(home)["version"] == "2.0.0"


def test_update_missing_pipx_binary_still_continues(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """识别为 pipx 但 PATH 里没有 pipx：报失败、不起子进程，桌面壳照常更新。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("pipx", "pipx（测试）"))
    monkeypatch.setattr(cli.shutil, "which", lambda name, *a, **k: None)
    # 仓库已公开，默认会取到 Release wheel；本用例只测「pipx 缺失」这条分支，显式关掉下载。
    monkeypatch.setattr(cli, "_download_latest_cli_wheel", lambda _work: None)

    def _no_spawn(*_args: object, **_kwargs: object) -> None:  # pragma: no cover - 不该被调用
        raise AssertionError("找不到 pipx 就不该起子进程")

    monkeypatch.setattr(cli.subprocess, "Popen", _no_spawn)

    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    new = _make_unpacked(tmp_path / "new" / "win-unpacked", "2.0.0", marker="new")
    assert cli.main(["desktop", "install", "--from", str(old), "--no-shortcut"]) == 0
    capsys.readouterr()

    code = cli.main(["update", "--from", str(new), "--no-shortcut"])

    out = capsys.readouterr().out
    assert code == 1
    assert "cannot find pipx on PATH" in out
    assert _manifest(home)["version"] == "2.0.0"
    assert "✗ Update finished" in out


def test_update_without_desktop_degrades_but_prints_all_sections(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """未装桌面壳：按「只装 CLI」处理——exit 0，三段输出完整，并给出 install 命令。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("source", "源码（测试）"))
    source = _make_unpacked(tmp_path / "win-unpacked", "9.0.0")

    code = cli.main(["update", "--from", str(source), "--no-shortcut"])

    out = capsys.readouterr().out
    assert code == 0
    assert "not installed (koven desktop install)" in out and "desktop install" in out
    assert "✓ Update complete" in out
    assert not (home / "desktop" / "app").exists()


def test_update_failure_keeps_old_desktop_and_other_sections(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """坏来源：旧版本一点不动、exit 2，数据段照常输出（失败不吞后续）。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("source", "源码（测试）"))
    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    assert cli.main(["desktop", "install", "--from", str(old), "--no-shortcut"]) == 0
    before = _manifest(home)
    capsys.readouterr()

    broken = tmp_path / "broken" / "win-unpacked"
    (broken / "resources").mkdir(parents=True)
    (broken / "version").write_text("9.9.9", encoding="utf-8")

    code = cli.main(["update", "--from", str(broken), "--no-shortcut"])

    out = capsys.readouterr().out
    assert code == 2
    assert "✗" in out and "missing desktop executable" in out
    assert _manifest(home) == before
    assert (home / "desktop" / "app" / "Koven.exe").read_bytes() == b"MZ fake electron main old"


def test_desktop_only_skips_cli_section(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """``--desktop-only``：CLI 段只留跳过说明，不再打印任何安装命令。"""

    code = cli.main(["update", "--check", "--desktop-only"])

    out = capsys.readouterr().out
    assert code == 0
    assert "skipped (--desktop-only" in out
    assert "pipx upgrade" not in out
    assert "pip install" not in out


def test_detect_cli_install_kinds(tmp_path: Path) -> None:
    """安装方式识别只看解释器路径：pipx / uv / 普通 pip 环境。"""

    pipx_python = tmp_path / "pipx" / "venvs" / "koven-agent" / "Scripts" / "python.exe"
    uv_python = tmp_path / "uv" / "tools" / "koven-agent" / "Scripts" / "python.exe"
    pip_python = tmp_path / "venv" / "Lib" / "site-packages" / "koven" / "python.exe"

    assert cli._detect_cli_install(str(pipx_python), environ={})[0] == "pipx"
    assert cli._detect_cli_install(str(uv_python), environ={})[0] == "uv"
    assert cli._detect_cli_install(str(pip_python), environ={})[0] == "pip"


def test_update_installs_latest_release_wheel_instead_of_plain_upgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``pipx/uv upgrade`` 只会按老来源重装（Nothing to upgrade）；拿到最新 wheel 必须强制安装。"""

    _accept_pipx_and_uv(monkeypatch)
    wheel = tmp_path / "koven_agent-9.9.9-py3-none-any.whl"
    wheel.write_text("x", encoding="utf-8")
    calls = _install_fake_popen(monkeypatch)
    # 必须在 _install_fake_popen 之后覆盖：那个 fixture 默认把下载 stub 成 None。
    monkeypatch.setattr(cli, "_download_latest_cli_wheel", lambda _work: wheel)

    ok, reason = cli._run_cli_upgrade("uv", home=tmp_path)

    assert ok is True, reason
    assert calls and calls[0][0].endswith("uv.exe") or calls[0][0].endswith("uv")
    argv = calls[0]
    assert argv[1:4] == ["tool", "install", "--force"]
    assert str(wheel) in argv
    assert "upgrade" not in argv


def _wheel(tmp_path: Path, version: str) -> Path:
    """造一个按 PEP 427 命名的假 wheel（只用于版本比较，不需要真能安装）。"""

    wheel = tmp_path / f"koven_agent-{version}-py3-none-any.whl"
    wheel.write_text("x", encoding="utf-8")
    return wheel


def _helper_path(home: Path) -> Path:
    name = "koven-cli-upgrade.cmd" if os.name == "nt" else "koven-cli-upgrade.sh"
    return home / "cache" / "cli-upgrade" / name


def test_update_skips_install_when_latest_wheel_is_same_version(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """同版本：直接跳过，不执行 ``--force``（重装正在跑的环境只会命中文件占用）。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("uv", "uv（测试）"))
    _accept_pipx_and_uv(monkeypatch)
    wheel = _wheel(tmp_path, cli.__version__)
    calls = _install_fake_popen(monkeypatch)
    monkeypatch.setattr(cli, "_download_latest_cli_wheel", lambda _work: wheel)
    monkeypatch.setattr(cli, "_installed_cli_version", lambda: cli.__version__)
    monkeypatch.setattr(cli, "_in_managed_cli_env", lambda *a, **k: True)

    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    new = _make_unpacked(tmp_path / "new" / "win-unpacked", "2.0.0", marker="new")
    assert cli.main(["desktop", "install", "--from", str(old), "--no-shortcut"]) == 0
    capsys.readouterr()

    code = cli.main(["update", "--from", str(new), "--no-shortcut"])

    out = capsys.readouterr().out
    assert code == 0
    assert calls == []  # 一个安装子进程都没有
    assert "up to date" in out
    assert "--force" not in out
    assert _manifest(home)["version"] == "2.0.0"  # 桌面壳段照常执行


def test_managed_env_queues_worker_after_parent_pid_exit(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """受管 uv tool 环境：不就地安装，改由分离的 python worker 等父 PID 退出后装。

    2026-12-04 真机事故：旧实现生成 ``koven-cli-upgrade.cmd``，靠 ``cmd.exe`` +
    ``tasklist|find`` 等父进程，会弹出一个控制台窗口；用户关掉窗口升级就静默丢失。
    现在必须是「python -m koven.cli _upgrade-worker」分离进程，且不生成 .cmd。
    """

    tool_dir = tmp_path / "uptools"
    monkeypatch.setenv("UV_TOOL_DIR", str(tool_dir))
    monkeypatch.setattr(
        cli.sys, "executable", str(tool_dir / "koven-agent" / "Scripts" / "python.exe")
    )
    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("uv", "uv（测试）"))
    _accept_pipx_and_uv(monkeypatch)
    wheel = _wheel(tmp_path, "9.9.9")
    calls = _install_fake_popen(monkeypatch)
    monkeypatch.setattr(cli, "_download_latest_cli_wheel", lambda _work: wheel)
    monkeypatch.setattr(cli, "_installed_cli_version", lambda: cli.__version__)

    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    new = _make_unpacked(tmp_path / "new" / "win-unpacked", "2.0.0", marker="new")
    assert cli.main(["desktop", "install", "--from", str(old), "--no-shortcut"]) == 0
    capsys.readouterr()

    code = cli.main(["update", "--from", str(new), "--no-shortcut"])

    out = capsys.readouterr().out
    assert code == 0, out
    # 不再生成批处理 helper（它才是弹窗与静默失败的根源）。
    assert not _helper_path(home).is_file(), out
    assert "upgrade scheduled" in out and "after this process exits" in out
    # 排队时留下锁，worker 结束时清；日志路径给到用户。
    assert (home / "cache" / "cli-upgrade" / "upgrade.lock").is_file()
    assert str(cli._cli_upgrade_log_path(home)) in out

    # 唯一的子进程是分离的独立 worker 脚本，用 uv-tools venv 之外的基础解释器拉起。
    assert len(calls) == 1
    launcher = calls[0]
    worker_script = home / "cache" / "cli-upgrade" / "worker.py"
    assert worker_script.is_file()
    assert launcher[1] == str(worker_script), launcher
    assert "--parent-pid" in launcher and str(os.getpid()) in launcher
    assert "--" in launcher
    trailing = launcher[launcher.index("--") + 1 :]
    assert "tool" in trailing and "--force" in trailing and str(wheel) in trailing
    if os.name == "nt":
        assert launcher[0].lower().endswith("python.exe")
    assert not Path(launcher[0]).resolve().is_relative_to((home / "runtime" / "uv-tools").resolve())


def test_upgrade_worker_waits_parent_then_installs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """worker 本体：父进程退出后调用 uv tool install --force，并写结果文件。"""

    home = tmp_path / "koven-home"
    (home / "cache" / "cli-upgrade").mkdir(parents=True)
    wheel = _wheel(tmp_path, "9.9.9")
    calls: list[list[str]] = []

    monkeypatch.setattr(cli, "_wait_for_process_exit", lambda pid, timeout: True)
    monkeypatch.setattr(cli, "_resolve_cli_tool", lambda name, home_: "uv")

    def fake_run(argv, **kwargs):
        calls.append(list(argv))

        class _Done:
            returncode = 0

        return _Done()

    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    args = cli.argparse.Namespace(
        kind="uv", wheel=str(wheel), home=str(home), parent_pid=1234, wait_seconds=5
    )

    assert cli._run_upgrade_worker(args) == 0
    assert calls and calls[0][:4] == ["uv", "tool", "install", "--force"]
    assert str(wheel) in calls[0]
    result = cli._cli_upgrade_result_path(home)
    assert '"ok": true' in result.read_text(encoding="utf-8")
    log = cli._cli_upgrade_log_path(home).read_text(encoding="utf-8")
    assert "worker started" in log and "install exit=0" in log


def test_external_env_still_upgrades_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """外部环境（解释器不在 uv tool / pipx venv 里）：保持原有就地强制安装。"""

    monkeypatch.delenv("UV_TOOL_DIR", raising=False)
    monkeypatch.delenv("PIPX_HOME", raising=False)
    monkeypatch.setattr(
        cli.sys, "executable", str(tmp_path / "external" / "venv" / "Scripts" / "python.exe")
    )
    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("uv", "uv（测试）"))
    _accept_pipx_and_uv(monkeypatch)
    wheel = _wheel(tmp_path, "9.9.9")
    calls = _install_fake_popen(monkeypatch)
    monkeypatch.setattr(cli, "_download_latest_cli_wheel", lambda _work: wheel)
    monkeypatch.setattr(cli, "_installed_cli_version", lambda: "1.0.0")

    ok, reason = cli._run_cli_upgrade("uv", home=tmp_path)

    assert ok is True, reason
    assert calls, "外部环境必须就地安装"
    argv = calls[0]
    assert argv[0].endswith("uv.exe") or argv[0].endswith("uv")
    assert argv[1:4] == ["tool", "install", "--force"]
    assert str(wheel) in argv
    assert not _helper_path(tmp_path).exists()


def test_queue_failure_reports_reason_and_leaves_env_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """排队失败（PATH 里没有 uv）：返回真实原因，不写脚本、不碰环境。"""

    monkeypatch.setattr(cli.shutil, "which", lambda *a, **k: None)
    wheel = _wheel(tmp_path, "9.9.9")
    target_home = tmp_path / "home"

    ok, reason = cli._queue_cli_upgrade_after_exit("uv", wheel, target_home)

    assert ok is False
    assert "PATH 里找不到 uv" in reason
    assert not _helper_path(target_home).exists()


def test_update_prefers_managed_uv_over_path(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """自管 uv 在 <home>/runtime/uv：升级命令必须用它，而不是 PATH 上那份。"""

    local = home / "runtime" / "uv" / ("uv.exe" if os.name == "nt" else "uv")
    local.parent.mkdir(parents=True)
    local.write_bytes(b"fake uv")
    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("uv", "uv（测试）"))
    _accept_pipx_and_uv(monkeypatch)
    calls = _install_fake_popen(monkeypatch, code=0, lines=["Updated koven-agent"])
    monkeypatch.setattr(cli, "_installed_cli_version", lambda: cli.__version__)
    monkeypatch.setattr(cli, "_install_managed_uv", lambda _home: "")

    ok, reason = cli._run_cli_upgrade("uv", home=home)

    assert ok is True, reason
    assert calls and calls[0][0] == str(local), calls


def test_update_migrates_uv_into_home_when_missing(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """升级时 <home> 里没有 uv：先迁移（失败只降级），不阻断 CLI 段。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("uv", "uv（测试）"))
    _accept_pipx_and_uv(monkeypatch)
    _install_fake_popen(monkeypatch, code=0, lines=["Updated koven-agent"])
    migrated: list[Path] = []

    def _migrate(target: Path) -> str:
        migrated.append(target)
        return str(target / "runtime" / "uv" / "uv.exe")

    monkeypatch.setattr(cli, "_install_managed_uv", _migrate)
    monkeypatch.setattr(cli, "_installed_cli_version", lambda: cli.__version__)

    ok, reason = cli._run_cli_upgrade("uv", home=home)

    assert ok is True, reason
    assert migrated == [home]


def test_update_check_never_migrates(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--check`` 零副作用：即使 <home> 没有 uv，也不能触发迁移/下载。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("uv", "uv（测试）"))

    def _forbidden(_home: Path) -> str:  # pragma: no cover - 不该被调用
        raise AssertionError("--check 不得迁移 uv")

    monkeypatch.setattr(cli, "_install_managed_uv", _forbidden)

    code = cli.main(["update", "--check"])
    out = capsys.readouterr().out

    assert code == 0
    assert "up to date" in out
    assert not (home / "runtime").exists()


def test_compare_versions_orders_semver_numerically() -> None:
    """0.2.9 < 0.2.10（字符串比较会把 0.2.9 当成更新，从而降级用户）。"""

    assert cli._compare_versions("0.2.9", "0.2.10") == -1
    assert cli._compare_versions("0.2.10", "0.2.10") == 0
    assert cli._compare_versions("0.2.11", "0.2.10") == 1
    assert cli._compare_versions("v0.2.9", "0.2.10") == -1
    assert cli._compare_versions("0.2.10-rc1", "0.2.10") == 0
    assert cli._compare_versions("", "0.2.10") is None
    assert cli._compare_versions("unknown", "0.2.10") is None


def test_update_never_downgrades_cli_when_release_is_older(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Release 只有 0.2.9、本机已是 0.2.10：必须跳过 CLI 安装，不许降级。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("uv", "uv（测试）"))
    _accept_pipx_and_uv(monkeypatch)
    calls = _install_fake_popen(monkeypatch, code=0)
    monkeypatch.setattr(cli, "_installed_cli_version", lambda: "0.2.10")
    older = tmp_path / "koven_agent-0.2.9-py3-none-any.whl"
    older.write_bytes(b"")
    monkeypatch.setattr(cli, "_download_latest_cli_wheel", lambda _work: older)

    installed = _make_unpacked(tmp_path / "old" / "win-unpacked", "0.2.10", marker="old")
    assert cli.main(["desktop", "install", "--from", str(installed), "--no-shortcut"]) == 0
    new = _make_unpacked(tmp_path / "new" / "win-unpacked", "0.2.10", marker="new")
    capsys.readouterr()
    code = cli.main(["update", "--from", str(new), "--no-shortcut"])
    out = capsys.readouterr().out

    assert code == 0
    assert "up to date" in out
    assert all("0.2.9" not in " ".join(argv) for argv in calls), calls


def test_current_cli_version_prefers_newer_of_metadata_and_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """开发环境 dist-info 停在 0.1.0、代码已是 0.2.10：不能拿旧元数据去比 Release。"""

    monkeypatch.setattr(cli, "_installed_cli_version", lambda: "0.1.0")
    monkeypatch.setattr(cli, "__version__", "0.2.10")
    assert cli._current_cli_version() == "0.2.10"

    monkeypatch.setattr(cli, "_installed_cli_version", lambda: "0.3.0")
    assert cli._current_cli_version() == "0.3.0"

    monkeypatch.setattr(cli, "_installed_cli_version", lambda: "")
    assert cli._current_cli_version() == "0.2.10"


def test_update_cli_from_local_wheel_uses_that_wheel(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--cli-from`` 指向本地 wheel：不查 Release，直接按该文件安装。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("uv", "uv（测试）"))
    _accept_pipx_and_uv(monkeypatch)
    calls = _install_fake_popen(monkeypatch, code=0)
    monkeypatch.setattr(cli, "_installed_cli_version", lambda: "0.2.10")
    monkeypatch.setattr(cli, "__version__", "0.2.10")
    wheel = tmp_path / "koven_agent-0.2.11-py3-none-any.whl"
    wheel.write_bytes(b"")

    def _boom(_work: Path) -> None:  # pragma: no cover - 本地来源不该联网
        raise AssertionError("--cli-from 不应再去下载 Release")

    monkeypatch.setattr(cli, "_download_latest_cli_wheel", _boom)

    new = _make_unpacked(tmp_path / "new" / "win-unpacked", "0.2.10", marker="new")
    installed = _make_unpacked(tmp_path / "old" / "win-unpacked", "0.2.10", marker="old")
    assert cli.main(["desktop", "install", "--from", str(installed), "--no-shortcut"]) == 0
    capsys.readouterr()

    code = cli.main(
        ["update", "--cli-from", str(wheel), "--from", str(new), "--no-shortcut"]
    )
    out = capsys.readouterr().out

    assert code == 0
    assert "installed" in out
    joined = [" ".join(argv) for argv in calls]
    assert any("--from" in item and "0.2.11" in item for item in joined), calls


def test_update_cli_from_missing_wheel_fails_loudly(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--cli-from`` 指向不存在的文件：明确失败，不回退去下载 Release。"""

    monkeypatch.setattr(cli, "_install_managed_uv", lambda _home: "")
    monkeypatch.setattr(cli.shutil, "which", lambda name, *a, **k: "C:/fake/bin/uv.exe")

    def _boom(_work: Path) -> None:  # pragma: no cover - 不该联网
        raise AssertionError("传入无效 --cli-from 时不应回退下载")

    monkeypatch.setattr(cli, "_download_latest_cli_wheel", _boom)
    status, reason = cli._run_cli_upgrade_flow(
        "uv", home, wheel_path=tmp_path / "nope.whl"
    )
    assert status == "failed"
    assert "needs an existing .whl" in reason


def test_cli_from_same_version_still_installs(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--cli-from`` 与当前同版本也要装（显式指定的重装意图，不能被“已是最新”吞掉）。"""

    monkeypatch.setattr(cli, "_install_managed_uv", lambda _home: "")
    monkeypatch.setattr(cli.shutil, "which", lambda name, *a, **k: "C:/fake/bin/uv.exe")
    calls = _install_fake_popen(monkeypatch, code=0)
    monkeypatch.setattr(cli, "_installed_cli_version", lambda: "0.2.10")
    monkeypatch.setattr(cli, "__version__", "0.2.10")
    monkeypatch.setattr(cli, "_download_latest_cli_wheel", lambda _work: None)
    monkeypatch.setattr(cli, "_in_managed_cli_env", lambda *a, **k: False)

    wheel = tmp_path / "koven_agent-0.2.10-py3-none-any.whl"
    wheel.write_bytes(b"")
    status, reason = cli._run_cli_upgrade_flow("uv", home, wheel_path=wheel)

    assert status == "done", reason
    joined = [" ".join(argv) for argv in calls]
    assert any("install" in item and "--force" in item and "0.2.10" in item for item in joined), calls


def test_local_update_dir_picks_newest_wheel_and_zip(tmp_path: Path) -> None:
    """无参数 update 的本地更新源：分别挑版本最高的 wheel 与桌面 zip。"""

    root = tmp_path / "updates"
    (root / "old").mkdir(parents=True)
    (root / "koven_agent-0.2.9-py3-none-any.whl").write_bytes(b"")
    (root / "koven_agent-0.2.11-py3-none-any.whl").write_bytes(b"")
    (root / "old" / "koven-desktop-0.2.10-win-x64-unpacked.zip").write_bytes(b"")
    (root / "koven-desktop-0.2.11-win-x64-unpacked.zip").write_bytes(b"")
    (root / "notes.txt").write_text("ignore me", encoding="utf-8")

    wheel, desktop, desc = cli._latest_local_update_artifacts(tmp_path)

    assert wheel is not None and wheel.name == "koven_agent-0.2.11-py3-none-any.whl"
    assert desktop is not None and desktop.name == "koven-desktop-0.2.11-win-x64-unpacked.zip"
    assert "CLI 0.2.11" in desc and "桌面 0.2.11" in desc


def test_update_without_args_uses_local_updates_dir(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`koven update` 不带参数：发现 <home>/updates 里的产物就直接用，不查 Release。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("uv", "uv（测试）"))
    _accept_pipx_and_uv(monkeypatch)
    calls = _install_fake_popen(monkeypatch, code=0)
    monkeypatch.setattr(cli, "_installed_cli_version", lambda: "0.2.10")
    monkeypatch.setattr(cli, "__version__", "0.2.10")

    def _no_release(_work: Path) -> None:  # pragma: no cover - 本地有产物就不该联网
        raise AssertionError("本地更新目录有产物时不应再查 GitHub Release")

    monkeypatch.setattr(cli, "_download_latest_cli_wheel", _no_release)

    installed = _make_unpacked(tmp_path / "old" / "win-unpacked", "0.2.10", marker="old")
    assert cli.main(["desktop", "install", "--from", str(installed), "--no-shortcut"]) == 0

    updates = home / "updates"
    updates.mkdir(parents=True, exist_ok=True)
    (updates / "koven_agent-0.2.11-py3-none-any.whl").write_bytes(b"")
    new_zip = tmp_path / "new" / "win-unpacked"
    _make_unpacked(new_zip, "0.2.11", marker="new")
    # 桌面 zip 用 L_latest 能识别的文件名放进去
    import shutil as _shutil
    import zipfile as _zipfile

    zip_path = updates / "koven-desktop-0.2.11-win-x64-unpacked.zip"
    with _zipfile.ZipFile(zip_path, "w") as zf:
        for item in new_zip.rglob("*"):
            if item.is_file():
                zf.write(item, f"win-unpacked/{item.relative_to(new_zip)}")

    capsys.readouterr()
    code = cli.main(["update", "--no-shortcut"])
    out = capsys.readouterr().out

    assert code == 0, out
    assert "Local package" in out
    assert "0.2.11" in out
    joined = [" ".join(argv) for argv in calls]
    assert any("0.2.11" in item for item in joined), calls


def test_queue_writes_worker_pid_not_own_pid(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """锁里必须是 **worker 的** PID：写自己的 PID 等于写个马上作废的值。"""

    class _Proc:
        pid = 777

        def __init__(self, argv, **_kwargs):
            self.argv = list(argv)

    monkeypatch.setattr(cli.subprocess, "Popen", _Proc)
    monkeypatch.setattr(cli, "_resolve_cli_tool", lambda name, home_: "C:/fake/uv.exe")
    wheel = _wheel(tmp_path, "9.9.9")

    ok, reason = cli._queue_cli_upgrade_after_exit("uv", wheel, home)

    assert ok is True, reason
    assert cli._cli_upgrade_lock_path(home).read_text(encoding="utf-8").strip() == "777"


def test_queue_is_idempotent_while_worker_alive(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """已经排过一个活着的 worker：不许再排第二个（两个 uv 同时改同一个 venv）。"""

    lock = cli._cli_upgrade_lock_path(home)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(str(os.getpid()), encoding="utf-8")

    def _forbid(*_a, **_k):  # pragma: no cover - 不该起第二个 worker
        raise AssertionError("不该排第二个 worker")

    monkeypatch.setattr(cli.subprocess, "Popen", _forbid)
    monkeypatch.setattr(cli, "_resolve_cli_tool", lambda name, home_: "C:/fake/uv.exe")

    ok, reason = cli._queue_cli_upgrade_after_exit("uv", _wheel(tmp_path, "9.9.9"), home)

    out = capsys.readouterr().out
    assert ok is True and reason == ""
    assert "upgrade already in progress" in out


def test_stale_lock_is_dropped(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """worker 崩了留下的锁要当残留清掉，不能永久挡住后续升级。"""

    lock = cli._cli_upgrade_lock_path(home)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("999999", encoding="utf-8")
    monkeypatch.setattr(cli, "_process_alive", lambda pid: False)

    assert cli._read_upgrade_lock(home) is None
    assert not lock.exists()


def test_resolve_upgrade_worker_python_avoids_uv_tools_and_standalone_worker_runs(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Worker interpreter must sit outside runtime/uv-tools so Windows does not lock Scripts/python.exe."""

    tools_py = home / "runtime" / "uv-tools" / "koven-agent" / "Scripts" / "python.exe"
    tools_py.parent.mkdir(parents=True, exist_ok=True)
    tools_py.write_bytes(b"")

    managed_py = (
        home
        / "runtime"
        / "python"
        / "cpython-3.12-windows"
        / ("python.exe" if os.name == "nt" else "bin/python3")
    )
    managed_py.parent.mkdir(parents=True, exist_ok=True)
    managed_py.write_bytes(b"")

    import subprocess as sp
    import sys as _sys

    real_py = _sys._base_executable or _sys.executable
    monkeypatch.setattr(cli.sys, "executable", str(tools_py))
    monkeypatch.setattr(cli.sys, "_base_executable", str(tools_py), raising=False)

    chosen = cli._resolve_upgrade_worker_python(home)
    assert Path(chosen).resolve() == managed_py.resolve()

    worker = cli._write_standalone_upgrade_worker(home / "cache" / "cli-upgrade")
    log = tmp_path / "worker.log"
    res = tmp_path / "result.json"
    lock = tmp_path / "upgrade.lock"
    lock.write_text("123", encoding="utf-8")

    # Execute standalone worker in real Python subprocess with zero koven imports.
    done = sp.run(
        [
            real_py,
            str(worker),
            "--parent-pid",
            "0",
            "--desktop-wait",
            "0",
            "--log",
            str(log),
            "--result",
            str(res),
            "--lock",
            str(lock),
            "--",
            real_py,
            "-c",
            "print('standalone-ok')",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    assert '"ok": true' in res.read_text(encoding="utf-8")
    assert "standalone-ok" in log.read_text(encoding="utf-8")
    assert not lock.exists()


def test_legacy_helper_is_reaped_on_startup(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """旧版本 .cmd helper 的残留：启动时删脚本，Windows 上还要杀掉卡住的 cmd 进程。"""

    work = cli._cli_upgrade_cache_dir(home)
    work.mkdir(parents=True, exist_ok=True)
    script = work / "koven-cli-upgrade.cmd"
    script.write_text("@echo off\r\n", encoding="utf-8")
    killed: list[str] = []
    monkeypatch.setattr(
        cli, "_kill_windows_processes_matching", lambda needle: killed.append(needle) or True
    )

    cli._report_upgrade_outcome(home)

    assert not script.exists()
    if os.name == "nt":
        assert killed == ["koven-cli-upgrade.cmd"]


def test_update_warns_when_path_koven_is_not_the_managed_one(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    r"""PATH 上若是另一份 koven（e2e 沙箱 / 旧安装），update 必须明说。

    真机事故：PATH 残留 `E:\tmp\koven-e2e-0217\bin` 排在 `<home>\bin` 之前，
    `koven update` 跑的是 0.2.17 的测试副本，装法被判 external、升级被拒。
    """

    home.mkdir(parents=True, exist_ok=True)
    managed = home / "bin" / ("koven.exe" if os.name == "nt" else "koven")
    managed.parent.mkdir(parents=True, exist_ok=True)
    managed.write_bytes(b"stub")
    stale = home.parent / "e2e-tmp" / "bin" / "koven.exe"
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_bytes(b"stale")
    monkeypatch.setattr(cli.shutil, "which", lambda name, *a, **k: str(stale))

    found = cli._path_cli_mismatch(home)

    assert found is not None
    assert found[0] == str(stale.resolve())
    assert found[1] == str(managed)

    monkeypatch.setattr(cli.shutil, "which", lambda name, *a, **k: str(managed))
    assert cli._path_cli_mismatch(home) is None


def test_desktop_update_skips_download_when_release_is_same_version(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """桌面已是 Release 同版本时，`koven update` 不该再下载那 150MB。

    真机反馈（2026-12-05）：Desktop 0.2.21 仍触发重新下载——版本比较发生在下载之后。
    这里把比较提前：只要 Release tag 与已装版本相同就直接跳过。
    """

    app_dir = home / "desktop" / "app"
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "Koven.exe").write_bytes(b"MZ stub")
    (app_dir / "koven-version.json").write_text('{"version": "9.9.9"}', encoding="utf-8")

    monkeypatch.setattr(
        cli, "_resolve_github_desktop_release", lambda token, requested: ("v9.9.9", {"name": "x.zip"})
    )

    def _forbid_download(*_a, **_k):  # pragma: no cover - 同版本不该下载
        raise AssertionError("同版本时不允许下载桌面包")

    monkeypatch.setattr(cli, "_prepare_desktop_payload", _forbid_download)

    args = cli.argparse.Namespace(force=False, from_source="", build=False, version="", json=False)
    code = cli._install_or_update_desktop(args, home, updating=True)

    out = capsys.readouterr().out
    assert code == 0
    assert "up to date" in out


def test_upgrade_refused_while_desktop_is_running(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """桌面壳在跑时不许动这个 venv：否则 uv 删不掉 Scripts，koven.exe 会变残废。"""

    monkeypatch.setattr(cli, "_desktop_app_running", lambda: True)

    status, reason = cli._run_cli_upgrade_flow("uv", home)

    assert status == "failed"
    assert "桌面正在运行" in reason


def test_upgrade_worker_refuses_while_desktop_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """桌面在跑时 worker 不许动 venv：宁可失败也不要把 koven.exe 装残。"""

    home = tmp_path / "h"
    (home / "cache" / "cli-upgrade").mkdir(parents=True)
    wheel = _wheel(tmp_path, "9.9.9")
    monkeypatch.setattr(cli, "_wait_for_process_exit", lambda pid, timeout: True)
    monkeypatch.setattr(cli, "_resolve_cli_tool", lambda name, home_: "uv")
    monkeypatch.setattr(cli, "_desktop_app_running", lambda: True)
    monkeypatch.setattr(cli, "_UPGRADE_DESKTOP_WAIT_SECONDS", 0)
    ran: list[tuple] = []
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: ran.append(a) or _Done())

    args = cli.argparse.Namespace(
        kind="uv", wheel=str(wheel), home=str(home), parent_pid=1, wait_seconds=0
    )

    assert cli._run_upgrade_worker(args) == 1
    assert ran == []  # 一个安装命令都没跑
    payload = json.loads(cli._cli_upgrade_result_path(home).read_text(encoding="utf-8"))
    assert payload["ok"] is False
    assert "桌面" in payload["reason"]


def test_update_skips_desktop_download_when_shell_compatible(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Plan A: shell >= MIN_DESKTOP_SHELL_VERSION skips desktop re-download during plain `koven update`."""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("source", "source"))
    app_dir = home / "desktop" / "app"
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "Koven.exe").write_bytes(b"MZ stub")
    (app_dir / "koven-version.json").write_text(
        json.dumps({"version": cli.MIN_DESKTOP_SHELL_VERSION}), encoding="utf-8"
    )

    def _forbid_desktop(*_a: object, **_k: object) -> int:  # pragma: no cover
        raise AssertionError("compatible shell must skip _install_or_update_desktop")

    monkeypatch.setattr(cli, "_install_or_update_desktop", _forbid_desktop)

    code = cli.main(["update", "--no-shortcut"])
    out = capsys.readouterr().out

    assert code == 0
    assert "shell compatible" in out
    assert "✓ Update complete" in out


def test_update_desktop_flag_forces_shell_reinstall(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Passing `--desktop` still invokes `_install_or_update_desktop` on a compatible shell."""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("source", "source"))
    app_dir = home / "desktop" / "app"
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "Koven.exe").write_bytes(b"MZ stub")
    (app_dir / "koven-version.json").write_text(
        json.dumps({"version": cli.MIN_DESKTOP_SHELL_VERSION}), encoding="utf-8"
    )

    called: list[bool] = []

    def _fake_desktop(_args: object, _home: Path, *, updating: bool = False) -> int:
        called.append(updating)
        return 0

    monkeypatch.setattr(cli, "_install_or_update_desktop", _fake_desktop)

    code = cli.main(["update", "--desktop", "--no-shortcut"])
    out = capsys.readouterr().out

    assert code == 0, out
    assert called == [True]


def test_update_upgrades_legacy_pre_plan_a_shell(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Pre-Plan-A shells (< 0.2.30) must still run `_install_or_update_desktop` without `--desktop`."""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("source", "source"))
    app_dir = home / "desktop" / "app"
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "Koven.exe").write_bytes(b"MZ stub")
    (app_dir / "koven-version.json").write_text('{"version": "0.2.29"}', encoding="utf-8")

    called: list[bool] = []

    def _fake_desktop(_args: object, _home: Path, *, updating: bool = False) -> int:
        called.append(updating)
        return 0

    monkeypatch.setattr(cli, "_install_or_update_desktop", _fake_desktop)

    code = cli.main(["update", "--no-shortcut"])
    out = capsys.readouterr().out

    assert code == 0, out
    assert called == [True]


class _Done:
    returncode = 0


def test_desktop_app_running_detects_case_insensitive_and_ignores_self(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_desktop_app_running must catch both Koven.exe and other koven.exe processes without flagging self/parent."""

    monkeypatch.setattr(cli, "_desktop_app_running", _REAL_DESKTOP_APP_RUNNING)
    monkeypatch.setattr(cli.os, "name", "nt")
    monkeypatch.setattr(cli.os, "getpid", lambda: 1000)
    monkeypatch.setattr(cli.os, "getppid", lambda: 900)

    class _Proc:
        def __init__(self, stdout: str) -> None:
            self.stdout = stdout

    # Only self/parent koven.exe launcher -> not blocked.
    monkeypatch.setattr(
        cli.subprocess,
        "run",
        lambda *_a, **_k: _Proc('"koven.exe","900","Console","1","10,000 K"\n'),
    )
    assert cli._desktop_app_running() is False

    # Lowercase koven.exe (e.g. koven serve) with another PID -> blocked.
    monkeypatch.setattr(
        cli.subprocess,
        "run",
        lambda *_a, **_k: _Proc('"koven.exe","900","Console","1","10,000 K"\n"koven.exe","2222","Console","1","15,000 K"\n'),
    )
    assert cli._desktop_app_running() is True

    # Capitalized Koven.exe -> blocked even if not matching parent.
    monkeypatch.setattr(
        cli.subprocess,
        "run",
        lambda *_a, **_k: _Proc('"Koven.exe","3333","Console","1","90,000 K"\n'),
    )
    assert cli._desktop_app_running() is True

    # Localized no-tasks message -> not blocked.
    monkeypatch.setattr(
        cli.subprocess,
        "run",
        lambda *_a, **_k: _Proc("INFO: No tasks are running which match the specified criteria.\n"),
    )
    assert cli._desktop_app_running() is False


def test_standalone_worker_detects_lowercase_koven_exe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Standalone upgrade worker must detect lowercase koven.exe as well as Koven.exe."""

    import importlib.util

    worker = cli._write_standalone_upgrade_worker(tmp_path)
    spec = importlib.util.spec_from_file_location("test_upgrade_worker", worker)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    monkeypatch.setattr(mod.os, "name", "nt")
    monkeypatch.setattr(mod.os, "getpid", lambda: 1000)

    class _Proc:
        def __init__(self, stdout: str) -> None:
            self.stdout = stdout

    monkeypatch.setattr(
        mod.subprocess,
        "run",
        lambda *_a, **_k: _Proc('"koven.exe","4444","Console","1","12,000 K"\n'),
    )
    assert mod._desktop_running() is True

    monkeypatch.setattr(
        mod.subprocess,
        "run",
        lambda *_a, **_k: _Proc('"Koven.exe","5555","Console","1","80,000 K"\n'),
    )
    assert mod._desktop_running() is True

    monkeypatch.setattr(
        mod.subprocess,
        "run",
        lambda *_a, **_k: _Proc("INFO: No tasks are running which match the specified criteria.\n"),
    )
    assert mod._desktop_running() is False
