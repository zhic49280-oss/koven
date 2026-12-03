"""``scripts/build_installer.py`` 的版本文件契约：写进 win-unpacked 根、随 zip 一起发。

为什么单测这一层：``koven desktop install`` 优先读 ``win-unpacked/koven-version.json``，
产物里没有它时版本只能靠 zip 文件名猜（改名就是「未知」）。所以「写了没」「压进 zip
了没」「漏了会不会红」必须在打包脚本这一侧就被钉住。

测试只跑函数级：不跑 electron-vite / electron-builder，不联网，不产出真实包。
"""

from __future__ import annotations

import importlib.util
import json
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "build_installer.py"


def _load_builder() -> ModuleType:
    """按文件路径加载脚本（``scripts/`` 不是包，不能 import）。"""

    spec = importlib.util.spec_from_file_location("build_installer_under_test", SCRIPT_PATH)
    assert spec and spec.loader, f"加载不到 {SCRIPT_PATH}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def builder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, Path]:
    """把产物目录钉到 tmp，并把日志静音（``log`` 里会 relative_to 仓库根）。"""

    module = _load_builder()
    unpacked = tmp_path / "release" / "win-unpacked"
    unpacked.mkdir(parents=True)
    (unpacked / "Koven.exe").write_bytes(b"MZ fake electron main")
    (unpacked / "resources").mkdir()
    (unpacked / "resources" / "app.asar").write_bytes(b"asar")
    monkeypatch.setattr(module, "UNPACKED_DIR", unpacked)
    monkeypatch.setattr(module, "RELEASE_DIR", unpacked.parent)
    monkeypatch.setattr(module, "log", lambda _message: None)
    # 走 stdlib zipfile：测试不该依赖本机有没有 7z。
    monkeypatch.setattr(module, "find_seven_zip", lambda: None)
    return module, unpacked


def test_write_version_file_lands_at_unpacked_root(builder: tuple[ModuleType, Path]) -> None:
    module, unpacked = builder

    target = module.write_version_file("1.2.3")

    assert target == unpacked / "koven-version.json"
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["product"] == "koven-desktop"
    assert data["version"] == "1.2.3"
    assert data["build_time"]
    # git 信息来自真实仓库；没有 git 时必须是空串（不编造哈希）。
    assert data["git_sha"] == "" or len(data["git_sha"]) == 40


def test_zip_unpacked_carries_version_file(builder: tuple[ModuleType, Path]) -> None:
    module, _unpacked = builder
    module.write_version_file("2.0.0")

    archive = module.zip_unpacked("2.0.0")

    with zipfile.ZipFile(archive) as bundle:
        names = set(bundle.namelist())
        payload = json.loads(bundle.read("win-unpacked/koven-version.json"))
    assert "win-unpacked/Koven.exe" in names
    assert "win-unpacked/koven-version.json" in names
    assert payload["version"] == "2.0.0"


def test_zip_unpacked_rejects_artifact_without_version_file(
    builder: tuple[ModuleType, Path],
) -> None:
    """漏写版本文件时打 zip 必须红：否则发出去的包只能被记成「未知」。"""

    module, _unpacked = builder

    with pytest.raises(SystemExit) as excinfo:
        module.zip_unpacked("2.0.0")

    assert "koven-version.json" in str(excinfo.value)
