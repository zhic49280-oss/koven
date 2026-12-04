"""测量 Koven 基线：CLI 冷启动耗时 / 桌面壳安装体积 / CLI wheel 体积。

只依赖标准库（不新增依赖），数字全部来自真实子进程与真实产物文件，测不到就
如实打印「未测到」而不是补 0。

测量口径：

1. **CLI 冷启动**：每次测量都是独立的新进程（``subprocess.run``），各跑
   ``--runs`` 次（默认 5）取**中位数**；同时给出全量样本与 min/max。
   * ``python -m dev_swarm.cli --version``：argparse `version` 分支，
     但会完整 import ``dev_swarm.cli``（含 orchestrator/providers 等）。
   * ``koven status``：优先用真正的 console script（PATH 或 ``<python>/Scripts/koven``）；
     环境里没装 ``koven`` 时退回 ``python -m dev_swarm.cli status`` 并在输出里
     明确标注 fallback（两者入口同为 ``dev_swarm.cli:main``，只差一个 ~几 ms
     的脚本壳）。
   * 说明：不清理 OS 文件缓存，所以这是「新进程启动耗时」，第一次样本可能偏冷；
     中位数就是为了压掉单次抖动。**不要**把这里的数字当成「引擎就绪时间」。
   * ``status`` 用临时 ``DEV_SWARM_HOME``（``.tmp/measure-home``），不写用户真实
     数据根；没有 ``gateway/state.json`` 时 ``status`` 正常 exit 0 并打印「未运行」。

2. **桌面壳安装体积**：从 ``.tmp/release`` 找 ``*-unpacked.zip``，**真解压**到
   临时目录后按文件字节数累加（跟用户 ``koven desktop install`` 解包后的占用一
   致），并顺带读 zip 里 ``win-unpacked/koven-version.json`` 记录产物来源版本/commit。

3. **CLI wheel 体积**：``.tmp/release/wheel/*.whl`` 的文件字节数（用户 pipx/uv
   tool 装的 CLI 发行包）。

用法::

    python scripts/measure_baseline.py
    python scripts/measure_baseline.py --runs 10
    python scripts/measure_baseline.py --release-dir E:/vscode/dev-swarm-desktop/.tmp/release
    python scripts/measure_baseline.py --json .tmp/baseline.json --no-desktop

退出码：``0`` 有完整测量；``1`` 一项都没测到；``2`` 参数/环境错误。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Final

# Windows 控制台默认 cp1252，中文输出会 UnicodeEncodeError。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except Exception:  # pragma: no cover - pytest 捕获等非常规流
        pass

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
BACKEND_DIR: Final[Path] = REPO_ROOT / "backend"
TMP_DIR: Final[Path] = REPO_ROOT / ".tmp"
DEFAULT_RELEASE_DIR: Final[Path] = TMP_DIR / "release"
DEFAULT_HOME: Final[Path] = TMP_DIR / "measure-home"
#: 单次 CLI 运行的超时（秒）：冷启动正常 1-3s，给足余量但不无限等。
RUN_TIMEOUT: Final[float] = 120.0


def log(message: str = "") -> None:
    print(message, flush=True)


def human_bytes(size: int) -> str:
    return f"{size:,} B（{size / (1024 * 1024):.2f} MiB）"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def median_ms(samples: list[float]) -> float:
    return statistics.median(samples)


def total_ram_bytes() -> int | None:
    """总内存：Windows 用 kernel32（ctypes 属标准库），其他平台读 /proc/meminfo。"""
    if os.name == "nt":
        try:
            import ctypes

            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MemoryStatusEx()
            status.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullTotalPhys)
        except Exception:  # pragma: no cover - 非常规 Windows
            return None
        return None
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError):
        return None
    return None


def machine_info(python_exe: str, python_version: str) -> dict[str, Any]:
    ram = total_ram_bytes()
    return {
        "os": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "processor": platform.processor() or "未知",
        "cpu_count": os.cpu_count(),
        "ram_bytes": ram,
        "ram_text": f"{ram / (1024**3):.1f} GiB" if ram else "未知",
        "python": python_exe,
        "python_version": python_version,
    }


def resolve_python(explicit: str) -> str:
    if explicit:
        return explicit
    venv_python = BACKEND_DIR / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if venv_python.is_file():
        return str(venv_python)
    return sys.executable


def python_version_of(python_exe: str) -> str:
    try:
        completed = subprocess.run(
            [python_exe, "-c", "import platform;print(platform.python_version())"],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return "未知"
    return completed.stdout.strip() or "未知"


def resolve_koven(python_exe: str) -> str | None:
    """找真正的 ``koven`` console script：PATH → ``<python>/Scripts`` → ``<python>/bin``。"""
    found = shutil.which("koven")
    if found:
        return found
    exe_dir = Path(python_exe).resolve().parent
    names = ("koven.exe", "koven.cmd", "koven.bat", "koven") if os.name == "nt" else ("koven",)
    for name in names:
        candidate = exe_dir / name
        if candidate.is_file():
            return str(candidate)
    return None


def time_runs(argv: list[str], runs: int, env: dict[str, str]) -> tuple[list[float], int, str]:
    """跑 ``runs`` 次，返回（每次耗时 ms 列表、最后一次 exit code、最后一次输出摘要）。"""
    samples: list[float] = []
    last_code = 0
    last_text = ""
    for _ in range(runs):
        started = time.perf_counter()
        try:
            completed = subprocess.run(
                argv,
                cwd=str(BACKEND_DIR),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=RUN_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            samples.append(float("nan"))
            last_code = -1
            last_text = f"超时（>{RUN_TIMEOUT:.0f}s）"
            continue
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        samples.append(elapsed_ms)
        last_code = completed.returncode
        lines = (completed.stdout or completed.stderr or "").strip().splitlines()
        last_text = lines[0] if lines else ""
    return samples, last_code, last_text


def measure_cli(python_exe: str, runs: int, home: Path) -> list[dict[str, Any]]:
    env = os.environ.copy()
    env["DEV_SWARM_HOME"] = str(home)
    env["PYTHONUTF8"] = "1"
    # 宿主 Hermes venv 的 PYTHONPATH 会污染被测解释器的 import 解析。
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)

    koven = resolve_koven(python_exe)
    targets: list[dict[str, Any]] = [
        {
            "name": "python -m dev_swarm.cli --version",
            "argv": [python_exe, "-m", "dev_swarm.cli", "--version"],
            "note": "",
        },
        {
            "name": "koven status",
            "argv": [koven, "status"] if koven else [python_exe, "-m", "dev_swarm.cli", "status"],
            "note": "" if koven else "fallback: 环境未安装 koven console script，改用等价的模块入口",
        },
    ]

    results: list[dict[str, Any]] = []
    for target in targets:
        samples, code, text = time_runs(target["argv"], runs, env)
        valid = [s for s in samples if s == s]  # 去掉 NaN
        results.append(
            {
                "name": target["name"],
                "argv": target["argv"],
                "note": target["note"],
                "runs": runs,
                "samples_ms": [round(s, 1) for s in samples],
                "median_ms": round(median_ms(valid), 1) if valid else None,
                "min_ms": round(min(valid), 1) if valid else None,
                "max_ms": round(max(valid), 1) if valid else None,
                "exit_code": code,
                "output": text,
            }
        )
    return results


def find_desktop_zip(release_dir: Path) -> Path | None:
    zips = sorted(
        release_dir.glob("*-unpacked.zip"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return zips[0] if zips else None


def read_zip_version_file(archive: Path) -> dict[str, Any] | None:
    with zipfile.ZipFile(archive) as bundle:
        name = next(
            (n for n in bundle.namelist() if n.replace("\\", "/").endswith("/koven-version.json")),
            None,
        )
        if name is None:
            return None
        try:
            return json.loads(bundle.read(name).decode("utf-8", "replace"))
        except (json.JSONDecodeError, OSError):
            return None


def measure_desktop(archive: Path, workdir: Path) -> dict[str, Any]:
    """真解压 zip → 目录字节数（文件条目累加）与文件数。"""
    extract_root = Path(tempfile.mkdtemp(prefix="desktop-", dir=str(workdir)))
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(extract_root)

    total = 0
    files = 0
    exe_found = False
    for item in extract_root.rglob("*"):
        if not item.is_file():
            continue
        try:
            total += item.stat().st_size
        except OSError:
            continue
        files += 1
        if item.name.lower() == "koven.exe":
            exe_found = True

    record: dict[str, Any] = {
        "zip": str(archive),
        "zip_bytes": archive.stat().st_size,
        "extracted_bytes": total,
        "extracted_files": files,
        "exe_found": exe_found,
        "version_file": read_zip_version_file(archive),
        "sha256": sha256_file(archive),
    }
    shutil.rmtree(extract_root, ignore_errors=True)
    return record


def measure_wheel(release_dir: Path) -> dict[str, Any] | None:
    wheels = sorted((release_dir / "wheel").glob("*.whl"))
    if not wheels:
        return None
    wheel = wheels[0]
    scripts: list[str] = []
    try:
        with zipfile.ZipFile(wheel) as bundle:
            entry = next(
                (n for n in bundle.namelist() if n.endswith(".dist-info/entry_points.txt")), ""
            )
            if entry:
                for line in bundle.read(entry).decode("utf-8", "replace").splitlines():
                    text = line.strip()
                    if "=" in text and not text.startswith("["):
                        scripts.append(text.split("=")[0].strip())
    except (OSError, zipfile.BadZipFile):
        scripts = []
    return {
        "path": str(wheel),
        "name": wheel.name,
        "bytes": wheel.stat().st_size,
        "sha256": sha256_file(wheel),
        "console_scripts": scripts,
    }


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="测量 Koven 基线（CLI 冷启动 / 桌面体积 / wheel 体积）")
    parser.add_argument("--runs", type=int, default=5, help="每个 CLI 目标跑几次（默认 5，取中位数）")
    parser.add_argument("--python", default="", help="被测解释器（默认 backend/.venv，其次当前解释器）")
    parser.add_argument(
        "--release-dir",
        default=str(DEFAULT_RELEASE_DIR),
        help="产物目录（默认 .tmp/release，找 *-unpacked.zip 与 wheel/*.whl）",
    )
    parser.add_argument(
        "--home",
        default=str(DEFAULT_HOME),
        help="测量 status 时用的临时数据根（默认 .tmp/measure-home，不碰真实家目录）",
    )
    parser.add_argument("--json", default="", help="把完整结果写到这个 JSON 文件（默认不写）")
    parser.add_argument("--no-desktop", action="store_true", help="跳过桌面体积（不解压大 zip）")
    parser.add_argument("--no-wheel", action="store_true", help="跳过 wheel 体积")
    parser.add_argument("--quiet", action="store_true", help="只打印结果表格，不打印机器信息")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs 必须 >= 1")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    measured_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    python_exe = resolve_python(args.python)
    py_version = python_version_of(python_exe)
    info = machine_info(python_exe, py_version)
    home = Path(args.home)
    home.mkdir(parents=True, exist_ok=True)
    release_dir = Path(args.release_dir)

    if not args.quiet:
        log("Koven 基线测量")
        log(f"测量时间：{measured_at}")
        log(
            f"机器：{info['os']} / {info['machine']} / {info['cpu_count']} 逻辑核 / "
            f"内存 {info['ram_text']}"
        )
        log(f"CPU：{info['processor']}")
        log(f"解释器：{info['python']}（Python {info['python_version']}）")
        log("")

    payload: dict[str, Any] = {
        "measured_at": measured_at,
        "repo_head": subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=str(REPO_ROOT), capture_output=True, text=True
        ).stdout.strip(),
        "machine": info,
        "cli": [],
        "desktop": None,
        "wheel": None,
    }

    log(f"[1] CLI 冷启动（每次独立新进程，runs={args.runs}，取中位数）")
    cli_results = measure_cli(python_exe, args.runs, home)
    payload["cli"] = cli_results
    for item in cli_results:
        log(f"  $ {' '.join(item['argv'])}")
        if item["note"]:
            log(f"    {item['note']}")
        if item["median_ms"] is None:
            log("    未测到（全部超时）")
            continue
        samples = " ".join(f"{s:.0f}" for s in item["samples_ms"])
        log(
            f"    {item['runs']} 次（ms）：{samples} → 中位数 {item['median_ms']:.0f} ms"
            f"（min {item['min_ms']:.0f} / max {item['max_ms']:.0f}）"
        )
        log(f"    exit={item['exit_code']} 输出：{item['output']}")
    log("")

    if not args.no_desktop:
        log("[2] 桌面壳安装体积（解 zip 后目录字节数）")
        archive = find_desktop_zip(release_dir)
        if archive is None:
            log(f"  未测到：{release_dir} 下没有 *-unpacked.zip（先跑 scripts/build_installer.py）")
        else:
            record = measure_desktop(archive, TMP_DIR)
            payload["desktop"] = record
            log(f"  zip：{archive.name}")
            log(f"    zip 体积 {human_bytes(record['zip_bytes'])}")
            log(
                f"    解压后 {human_bytes(record['extracted_bytes'])} / "
                f"{record['extracted_files']} 个文件（Koven.exe {'在' if record['exe_found'] else '缺失'}）"
            )
            version = record["version_file"] or {}
            if version:
                log(
                    f"    产物版本：{version.get('version') or '未知'}"
                    f"（git {version.get('git_short') or '未知'}，"
                    f"built {version.get('build_time') or '未知'}，"
                    f"dirty={version.get('git_dirty')}）"
                )
            else:
                log("    产物版本：zip 里没有 koven-version.json（未知）")
            log(f"    sha256 {record['sha256']}")
        log("")

    if not args.no_wheel:
        log("[3] CLI wheel 体积")
        wheel = measure_wheel(release_dir)
        if wheel is None:
            log(f"  未测到：{release_dir / 'wheel'} 下没有 *.whl")
        else:
            payload["wheel"] = wheel
            log(f"  {wheel['name']}：{human_bytes(wheel['bytes'])}")
            scripts = wheel.get("console_scripts") or []
            log(f"    console_scripts：{','.join(scripts) if scripts else '无（不是可装的 CLI 发行包）'}")
            log(f"    sha256 {wheel['sha256']}")
        log("")

    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        log(f"JSON：{target}")

    if any(item["median_ms"] is not None for item in payload["cli"]):
        return 0
    if payload["desktop"] is not None or payload["wheel"] is not None:
        return 0
    log("未测到任何基线数据。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
