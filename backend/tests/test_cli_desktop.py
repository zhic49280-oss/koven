"""``koven desktop`` 验收：CLI 装桌面壳（不联网、不建真实快捷方式）。

覆盖（卡片要求的六项 + 两个安全边界）：

1. ``install --from <已解压目录>``：解到 ``<home>/desktop/app``，写 ``desktop.json``；
2. ``install --from <zip>``：zip 里带 ``win-unpacked/`` 一层也能定位；
3. 重复 ``install`` 同版本幂等：exit 0、``installed_at`` 不变、不产生多余目录；
4. ``update`` 失败保留旧版：新来源没有主程序 → exit 2，旧版本/旧主程序原样；
5. ``status`` 未安装时明确说「未安装」，``path`` 给脚本输出安装路径；
6. 无 ``GITHUB_TOKEN`` 且不带 ``--from`` 时报可读错误，且不发起网络请求（exit 2）；
7. ``install`` 拒绝用不同版本覆盖（提示改用 update）；``update`` 成功后记
   ``previous_version``；
8. zip 内的越界路径（``../evil.exe``）被拒绝，不落到数据根之外。

所有安装都带 ``--no-shortcut``：测试不碰真实桌面，也不起 powershell。
"""

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

import pytest

from dev_swarm import cli


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """隔离数据根；``status`` 必须保持只读，所以不预先创建。"""

    target = tmp_path / "koven-home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(target))
    return target


def _make_unpacked(root: Path, version: str, *, exe_name: str = "Koven.exe", marker: str = "v1") -> Path:
    """造一个最小的 electron win-unpacked 目录（主程序 + resources + 版本文件）。"""

    root.mkdir(parents=True, exist_ok=True)
    (root / exe_name).write_bytes(b"MZ fake electron main " + marker.encode("utf-8"))
    (root / "resources").mkdir(exist_ok=True)
    (root / "resources" / "app.asar").write_bytes(b"asar-" + marker.encode("utf-8"))
    (root / "version").write_text(version, encoding="utf-8")
    return root


def _make_zip(archive: Path, version: str, *, wrap: str = "win-unpacked") -> Path:
    """把 unpacked 目录打成 zip；``wrap`` 控制是否多一层目录。"""

    archive.parent.mkdir(parents=True, exist_ok=True)
    prefix = f"{wrap}/" if wrap else ""
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(f"{prefix}Koven.exe", b"MZ fake electron main zip")
        bundle.writestr(f"{prefix}resources/app.asar", b"asar-zip")
        bundle.writestr(f"{prefix}version", version)
        bundle.writestr(f"{prefix}locales/zh-CN.pak", b"pak")
    return archive


def _manifest(home: Path) -> dict:
    return json.loads((home / "desktop" / "desktop.json").read_text(encoding="utf-8"))


def test_install_from_directory(home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = _make_unpacked(tmp_path / "build" / "win-unpacked", "1.2.3", marker="dir")

    code = cli.main(["desktop", "install", "--from", str(source), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "已安装" in captured.out and "1.2.3" in captured.out

    app_dir = home / "desktop" / "app"
    assert (app_dir / "Koven.exe").is_file()
    assert (app_dir / "resources" / "app.asar").read_bytes() == b"asar-dir"
    record = _manifest(home)
    assert record["version"] == "1.2.3"
    assert record["source_kind"] == "dir"
    assert record["source"] == f"dir:{source}"
    assert record["install_dir"] == str(app_dir)
    assert record["previous_version"] is None
    # 临时目录已清理，只剩下 app 与 desktop.json。
    assert sorted(p.name for p in (home / "desktop").iterdir()) == ["app", "desktop.json"]


def test_install_from_zip_with_nested_win_unpacked(home: Path, tmp_path: Path) -> None:
    archive = _make_zip(tmp_path / "dist" / "Koven-2.0.0-x64-unpacked.zip", "2.0.0")

    code = cli.main(["desktop", "install", "--from", str(archive), "--no-shortcut"])

    assert code == 0
    app_dir = home / "desktop" / "app"
    assert (app_dir / "Koven.exe").read_bytes() == b"MZ fake electron main zip"
    assert (app_dir / "locales" / "zh-CN.pak").is_file()
    assert not (app_dir / "win-unpacked").exists()  # 没有把外层目录一起搬进去
    record = _manifest(home)
    assert record["version"] == "2.0.0"
    assert record["source_kind"] == "zip"


def test_repeat_install_same_version_is_idempotent(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = _make_unpacked(tmp_path / "win-unpacked", "3.1.0")
    assert cli.main(["desktop", "install", "--from", str(source), "--no-shortcut"]) == 0
    first = _manifest(home)

    code = cli.main(["desktop", "install", "--from", str(source), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0
    assert "同一版本" in captured.out and "幂等" in captured.out
    second = _manifest(home)
    assert second["installed_at"] == first["installed_at"]  # 没有重装/重写
    assert sorted(p.name for p in (home / "desktop").iterdir()) == ["app", "desktop.json"]


def test_update_failure_keeps_old_version(home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    assert cli.main(["desktop", "install", "--from", str(old), "--no-shortcut"]) == 0
    before = _manifest(home)
    app_dir = home / "desktop" / "app"

    # 新来源里没有主程序：校验阶段就该失败，旧版本一点没动。
    broken = tmp_path / "broken" / "win-unpacked"
    (broken / "resources").mkdir(parents=True)
    (broken / "version").write_text("9.9.9", encoding="utf-8")

    code = cli.main(["desktop", "update", "--from", str(broken), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 2
    assert "主程序" in captured.err
    assert _manifest(home) == before
    assert (app_dir / "Koven.exe").read_bytes() == b"MZ fake electron main old"
    assert sorted(p.name for p in (home / "desktop").iterdir()) == ["app", "desktop.json"]


def test_status_and_path_when_not_installed(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["desktop", "status"]) == 0
    out = capsys.readouterr().out
    assert "未安装" in out
    assert str(home / "desktop" / "app") in out
    assert not home.exists()  # status 只读

    assert cli.main(["desktop", "status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["installed"] is False
    assert payload["version"] is None
    assert payload["path"] == str(home / "desktop" / "app")

    assert cli.main(["desktop", "path"]) == 0
    printed = capsys.readouterr().out.strip()
    assert printed == str(home / "desktop" / "app")


def test_status_reports_installed_version_and_source(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = _make_unpacked(tmp_path / "win-unpacked", "4.2.0")
    assert cli.main(["desktop", "install", "--from", str(source), "--no-shortcut"]) == 0
    capsys.readouterr()

    assert cli.main(["desktop", "status"]) == 0
    out = capsys.readouterr().out
    assert "已安装" in out and "4.2.0" in out
    assert str(home / "desktop" / "app") in out

    assert cli.main(["desktop", "status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["installed"] is True
    assert payload["version"] == "4.2.0"
    assert payload["source_kind"] == "dir"
    assert payload["exe"].endswith("Koven.exe")


def test_install_without_token_fails_readably(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    def _boom(*_args: object, **_kwargs: object) -> None:  # pragma: no cover - 不该被调用
        raise AssertionError("缺 token 时不应发起任何网络请求")

    monkeypatch.setattr(cli.urllib.request, "urlopen", _boom)

    code = cli.main(["desktop", "install", "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 2
    assert "GITHUB_TOKEN" in captured.err
    assert "--from" in captured.err
    assert "Traceback" not in captured.err
    assert not (home / "desktop").exists()  # 首次安装失败不留下空目录


def test_install_refuses_to_replace_other_version_then_update(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = _make_unpacked(tmp_path / "v1" / "win-unpacked", "1.0.0", marker="one")
    second = _make_unpacked(tmp_path / "v2" / "win-unpacked", "2.0.0", marker="two")
    assert cli.main(["desktop", "install", "--from", str(first), "--no-shortcut"]) == 0

    code = cli.main(["desktop", "install", "--from", str(second), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 2
    assert "update" in captured.err
    assert _manifest(home)["version"] == "1.0.0"

    code = cli.main(["desktop", "update", "--from", str(second), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0
    assert "已更新" in captured.out and "2.0.0" in captured.out
    record = _manifest(home)
    assert record["version"] == "2.0.0"
    assert record["previous_version"] == "1.0.0"
    app_dir = home / "desktop" / "app"
    assert (app_dir / "Koven.exe").read_bytes() == b"MZ fake electron main two"
    assert sorted(p.name for p in (home / "desktop").iterdir()) == ["app", "desktop.json"]


def test_swap_failure_rolls_back_to_old_version(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """目录替换本身失败（例如 exe 被占用）也必须把旧版本改回去。"""

    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    new = _make_unpacked(tmp_path / "new" / "win-unpacked", "2.0.0", marker="new")
    assert cli.main(["desktop", "install", "--from", str(old), "--no-shortcut"]) == 0
    before = _manifest(home)
    app_dir = (home / "desktop" / "app").resolve()

    real_replace = os.replace

    def flaky_replace(src, dst, *args, **kwargs):
        if Path(dst).resolve() == app_dir and Path(src).name == "payload":
            raise OSError("模拟 exe 被占用：新目录无法就位")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(cli.os, "replace", flaky_replace)

    code = cli.main(["desktop", "update", "--from", str(new), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 1
    assert "占用" in captured.err or "desktop" in captured.err
    assert _manifest(home) == before
    assert (app_dir / "Koven.exe").read_bytes() == b"MZ fake electron main old"
    leftovers = sorted(p.name for p in (home / "desktop").iterdir())
    assert leftovers == ["app", "desktop.json"]  # 没有 .app.old-* / .desktop-staging-*


def test_zip_slip_entry_is_rejected(home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("../evil.exe", b"MZ evil")
        bundle.writestr("win-unpacked/Koven.exe", b"MZ fake")

    code = cli.main(["desktop", "install", "--from", str(archive), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 2
    assert "越界" in captured.err
    assert not (home / "desktop" / "app").exists()
    assert not (home.parent / "evil.exe").exists()


def test_pick_desktop_asset_prefers_win_x64_unpacked_zip() -> None:
    """发布链路产出的 asset 名必须被打分选中（而不是旧 setup/portable）。

    名字与 scripts/build_installer.py 的 ZIP_ARTIFACT_TEMPLATE 一致：
    koven-desktop-<version>-win-x64-unpacked.zip（win +2 / unpacked +2 / x64 +1）。
    """

    release = {
        "tag_name": "v0.1.0",
        "assets": [
            {"name": "Koven-0.1.0-x64-setup.exe", "browser_download_url": "https://x/a"},
            {"name": "Koven-0.1.0-x64-portable.zip", "browser_download_url": "https://x/b"},
            {"name": "dev_swarm_backend-0.1.0-py3-none-any.whl", "browser_download_url": "https://x/c"},
            {"name": "koven-desktop-0.1.0-win-x64-unpacked.zip", "browser_download_url": "https://x/d"},
        ],
    }

    picked = cli._pick_desktop_asset(release)

    assert picked["name"] == "koven-desktop-0.1.0-win-x64-unpacked.zip"
    assert picked["browser_download_url"] == "https://x/d"

