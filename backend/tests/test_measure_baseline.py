"""``scripts/measure_baseline.py`` 的测量口径：解压体积、产物识别、wheel 信息。

为什么单测这一层：B-B6 的基线数字一旦「测错口径」，后面所有回归判断都是错的。
这里只钉**可离线复现**的纯函数（合成 zip / 合成 wheel），不跑 electron、不联网、
不解 163 MB 真产物；真数字由人在机器上跑脚本产生并写进 ``docs/BASELINE.md``。
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import time
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "measure_baseline.py"


def _load_measure() -> ModuleType:
    """按文件路径加载脚本（``scripts/`` 不是包，不能 import）。"""
    spec = importlib.util.spec_from_file_location("measure_baseline_under_test", SCRIPT_PATH)
    assert spec and spec.loader, f"加载不到 {SCRIPT_PATH}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def measure() -> ModuleType:
    return _load_measure()


def _desktop_payload() -> dict[str, object]:
    return {
        "product": "koven-desktop",
        "version": "0.1.0",
        "build_time": "2026-12-04T00:51:24+0800",
        "git_short": "6c89209",
        "git_dirty": True,
    }


def _make_desktop_zip(target: Path, *, with_version: bool = True) -> Path:
    payload = _desktop_payload()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("win-unpacked/Koven.exe", b"MZ" + b"\x00" * 4096)
        bundle.writestr("win-unpacked/resources/app.asar", b"asar" * 1000)
        if with_version:
            bundle.writestr("win-unpacked/koven-version.json", json.dumps(payload))
    return target


def test_measure_desktop_counts_extracted_bytes_and_files(measure: ModuleType, tmp_path: Path) -> None:
    release = tmp_path / "release"
    release.mkdir()
    archive = _make_desktop_zip(release / "koven-desktop-0.1.0-win-x64-unpacked.zip")

    record = measure.measure_desktop(archive, tmp_path)

    assert record["zip_bytes"] == archive.stat().st_size
    # 只算文件字节：exe(2+4096) + asar(4000) + version json 原文长度。
    expected = 2 + 4096 + 4000 + len(json.dumps(_desktop_payload()))
    assert record["extracted_bytes"] == expected
    assert record["extracted_files"] == 3
    assert record["exe_found"] is True
    assert record["version_file"]["git_short"] == "6c89209"
    assert record["sha256"] == hashlib.sha256(archive.read_bytes()).hexdigest()
    # 解压用的临时目录必须清掉，不能把 300+ MB 留在 .tmp。
    assert not list(tmp_path.glob("desktop-*"))


def test_measure_desktop_without_version_file_reports_none(measure: ModuleType, tmp_path: Path) -> None:
    archive = _make_desktop_zip(tmp_path / "x-unpacked.zip", with_version=False)

    record = measure.measure_desktop(archive, tmp_path)

    # 没有 koven-version.json 就是 None（上层打印「未知」），不补默认值。
    assert record["version_file"] is None
    assert record["exe_found"] is True


def test_find_desktop_zip_picks_newest(measure: ModuleType, tmp_path: Path) -> None:
    old = _make_desktop_zip(tmp_path / "old-unpacked.zip")
    new = _make_desktop_zip(tmp_path / "new-unpacked.zip")
    now = time.time()
    os.utime(old, (now - 3600, now - 3600))
    os.utime(new, (now, now))

    assert measure.find_desktop_zip(tmp_path) == new
    assert measure.find_desktop_zip(tmp_path / "missing") is None


def test_measure_wheel_reads_console_scripts(measure: ModuleType, tmp_path: Path) -> None:
    wheel_dir = tmp_path / "wheel"
    wheel_dir.mkdir()
    wheel = wheel_dir / "dev_swarm_backend-0.1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(
            "dev_swarm_backend-0.1.0.dist-info/entry_points.txt",
            "[console_scripts]\nkoven = dev_swarm.cli:main\n",
        )
        bundle.writestr("dev_swarm/__init__.py", "__version__ = '0.1.0'\n")

    record = measure.measure_wheel(tmp_path)

    assert record is not None
    assert record["bytes"] == wheel.stat().st_size
    assert record["console_scripts"] == ["koven"]
    assert measure.measure_wheel(tmp_path) is not None
    assert measure.measure_wheel(tmp_path / "missing") is None


def test_median_ms_is_middle_of_samples(measure: ModuleType) -> None:
    assert measure.median_ms([300.0, 500.0, 100.0, 200.0, 900.0]) == 300.0
    assert measure.median_ms([10.0]) == 10.0


def test_human_bytes_reports_raw_and_mib(measure: ModuleType) -> None:
    text = measure.human_bytes(162969949)
    assert "162,969,949 B" in text
    assert "155.42 MiB" in text


@pytest.mark.parametrize("runs", ["0", "-3"])
def test_parse_args_rejects_non_positive_runs(measure: ModuleType, runs: str) -> None:
    with pytest.raises(SystemExit):
        measure.parse_args(["--runs", runs])


def test_machine_info_reports_python_and_cpu(measure: ModuleType) -> None:
    info = measure.machine_info("python", "3.11.15")

    assert info["python_version"] == "3.11.15"
    assert info["machine"]
    assert info["cpu_count"] == os.cpu_count()
    assert info["ram_text"]
