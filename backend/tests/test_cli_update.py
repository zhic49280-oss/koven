"""``koven update`` 验收：三段输出、``--check`` 只读、桌面壳失败降级。

覆盖卡片要求的四类场景：

1. 正常：CLI 段给建议命令 → 复用 ``desktop update`` 换版 → 数据/备份段；
2. 检查模式：只读、不起子进程、不创建任何目录，桌面壳未装/已装都只报状态；
3. 未安装桌面壳：exit 2，但 CLI 段与数据段照常输出，并提示 ``desktop install``；
4. 失败降级：坏来源不换版、旧版本原样保留、exit 2，数据段仍然打印。

另外两个低成本断言：``--desktop-only`` 跳过 CLI 段；安装方式识别（pipx/uv/pip）。
所有测试都带 ``--no-shortcut``，且 ``--from`` 指向本地目录，绝不联网。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dev_swarm import cli


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """隔离数据根；``--check`` 必须保持只读，所以不预先创建。"""

    target = tmp_path / "koven-home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(target))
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


def test_check_reports_three_sections_without_touching_disk(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--check``：三段都要有，pipx 建议命令要准，且零副作用。"""

    monkeypatch.setattr(
        cli.sys,
        "executable",
        "C:/Users/demo/.local/pipx/venvs/dev-swarm-backend/Scripts/python.exe",
    )

    def _no_spawn(*_args: object, **_kwargs: object) -> None:  # pragma: no cover - 不该被调用
        raise AssertionError("update --check 不得起子进程（更不得自动执行安装）")

    monkeypatch.setattr(cli.subprocess, "run", _no_spawn)

    code = cli.main(["update", "--check"])

    out = capsys.readouterr().out
    assert code == 0
    assert "Koven 更新检查" in out and "--check" in out
    assert "CLI" in out and cli.__version__ in out
    assert f"pipx upgrade {cli.CLI_DIST_NAME}" in out
    assert "不自动执行" in out
    assert "桌面壳" in out and "未安装" in out
    assert "数据与配置" in out
    assert str(home / "config.yaml") in out
    assert str(home / "config.yaml.bak") in out
    assert str(home / "config" / "secrets.dpapi.bak") in out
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
        "C:/Users/demo/AppData/Roaming/uv/tools/dev-swarm-backend/Scripts/python.exe",
    )

    code = cli.main(["update", "--check"])

    out = capsys.readouterr().out
    assert code == 0
    assert f"uv tool upgrade {cli.CLI_DIST_NAME}" in out
    assert "已安装版本: 1.0.0" in out
    assert _manifest(home) == before  # check 不换版


def test_update_normal_updates_desktop_and_prints_three_sections(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """正常路径：CLI 提示 → 桌面壳 1.0.0 → 2.0.0 → 数据段顺序不乱。"""

    monkeypatch.setattr(cli, "_detect_cli_install", lambda *a, **k: ("pipx", "pipx（测试）"))
    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    new = _make_unpacked(tmp_path / "new" / "win-unpacked", "2.0.0", marker="new")
    assert cli.main(["desktop", "install", "--from", str(old), "--no-shortcut"]) == 0
    capsys.readouterr()

    code = cli.main(["update", "--from", str(new), "--no-shortcut"])

    out = capsys.readouterr().out
    assert code == 0
    assert out.index("CLI") < out.index("桌面壳") < out.index("数据与配置")
    assert f"pipx upgrade {cli.CLI_DIST_NAME}" in out
    assert "已更新" in out and "2.0.0" in out
    record = _manifest(home)
    assert record["version"] == "2.0.0"
    assert record["previous_version"] == "1.0.0"
    app_dir = home / "desktop" / "app"
    assert (app_dir / "Koven.exe").read_bytes() == b"MZ fake electron main new"


def test_update_without_desktop_degrades_but_prints_all_sections(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """未装桌面壳：exit 2，但三段输出完整，并给出 install 命令。"""

    source = _make_unpacked(tmp_path / "win-unpacked", "9.0.0")

    code = cli.main(["update", "--from", str(source), "--no-shortcut"])

    out = capsys.readouterr().out
    assert code == 2
    assert "尚未安装" in out and "desktop install" in out
    assert "数据与配置" in out
    assert str(home / "config.yaml.bak") in out
    assert not (home / "desktop" / "app").exists()


def test_update_failure_keeps_old_desktop_and_other_sections(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """坏来源：旧版本一点不动、exit 2，数据段照常输出（失败不吞后续）。"""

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
    assert "未更新" in out and "主程序" in out
    assert "数据与配置" in out
    assert _manifest(home) == before
    assert (home / "desktop" / "app" / "Koven.exe").read_bytes() == b"MZ fake electron main old"


def test_desktop_only_skips_cli_section(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--desktop-only``：CLI 段只留跳过说明，不再打印任何安装命令。"""

    code = cli.main(["update", "--check", "--desktop-only"])

    out = capsys.readouterr().out
    assert code == 0
    assert "已跳过" in out and "--desktop-only" in out
    assert "pipx upgrade" not in out
    assert "pip install" not in out


def test_detect_cli_install_kinds(tmp_path: Path) -> None:
    """安装方式识别只看解释器路径：pipx / uv / 普通 pip 环境。"""

    pipx_python = tmp_path / "pipx" / "venvs" / "dev-swarm-backend" / "Scripts" / "python.exe"
    uv_python = tmp_path / "uv" / "tools" / "dev-swarm-backend" / "Scripts" / "python.exe"
    pip_python = tmp_path / "venv" / "Lib" / "site-packages" / "dev_swarm" / "python.exe"

    assert cli._detect_cli_install(str(pipx_python), environ={})[0] == "pipx"
    assert cli._detect_cli_install(str(uv_python), environ={})[0] == "uv"
    assert cli._detect_cli_install(str(pip_python), environ={})[0] == "pip"
