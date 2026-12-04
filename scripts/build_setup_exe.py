"""把 ``apps/bootstrap-installer`` 打成 ``koven-setup.exe``（PyInstaller **onedir**）。

为什么是 onedir 而不是 onefile（别改回去）：

* onefile 每次启动都要解压到临时目录：双击后要等好几秒才出窗口，用户以为没反应；
* onefile 的自解压行为被杀软/EDR 当成可疑动作误报（实测反馈最多的一类）。

代价：onedir 天生**不是单文件**——产物是 ``.tmp/release/koven-setup/`` 目录
（``koven-setup.exe`` + ``_internal/``）。所以发布时压成
``.tmp/release/koven-setup-<version>-win-x64.zip`` 作为 Release asset，
用户解压后双击 ``koven-setup\\koven-setup.exe``。**不要**把 zip 改名成 .exe。

产物（全部在仓库 ``.tmp/`` 下，绝不落系统 temp）：

```
.tmp/
├── setup-build-venv/                     # 只装 PyInstaller 的构建 venv（不污染 backend/.venv）
├── pyinstaller/{build,spec}/             # PyInstaller 中间物
└── release/
    ├── koven-setup/                      # onedir 目录（exe + _internal）
    ├── koven-setup-<ver>-win-x64.zip     # Release asset
    └── setup-manifest.json               # 版本 / 字节 / sha256 / 构建时间
```

代码签名：本仓库**没有证书**，这里不做任何「假签名」步骤；产物是未签名 exe，
首次运行会触发 SmartScreen 提示（见 docs/desktop-installer.md）。

用法::

    python scripts/build_setup_exe.py
    python scripts/build_setup_exe.py --dry-run          # 只打印计划
    python scripts/build_setup_exe.py --python .tmp/setup-build-venv/Scripts/python.exe --skip-venv
    python scripts/build_setup_exe.py --no-smoke         # 跳过构建后的 --dry-run 冒烟

退出码：``0`` 成功；``2`` 工具链缺失；``4`` 构建/打包/冒烟失败。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except Exception:  # pragma: no cover - 非常规流
        pass

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "apps" / "bootstrap-installer"
ENTRY = SRC_DIR / "setup_main.py"
BACKEND_PYPROJECT = REPO_ROOT / "backend" / "pyproject.toml"
ICON = REPO_ROOT / "apps" / "desktop" / "build" / "icon.ico"

TMP_DIR = REPO_ROOT / ".tmp"
RELEASE_DIR = TMP_DIR / "release"
BUILD_VENV = TMP_DIR / "setup-build-venv"
VENV_PYTHON = BUILD_VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PYINSTALLER_WORK = TMP_DIR / "pyinstaller"
#: onedir 产物目录名（distpath 直接指 .tmp/release）。
APP_NAME = "koven-setup"
DIST_DIR = RELEASE_DIR / APP_NAME
EXE_NAME = "koven-setup.exe"
PYINSTALLER_SPEC = "pyinstaller>=6,<7"
MANIFEST_NAME = "setup-manifest.json"


def log(message: str) -> None:
    print(f"[setup-exe] {message}", flush=True)


class BuildError(SystemExit):
    def __init__(self, message: str, code: int = 4) -> None:
        super().__init__(message)
        self.code = code


def build_env() -> dict[str, str]:
    """子进程的 TEMP/缓存都钉在 ``.tmp/``，别写系统临时目录。"""
    tmp = TMP_DIR / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({"TMP": str(tmp), "TEMP": str(tmp), "TMPDIR": str(tmp), "PYTHONUTF8": "1"})
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    return env


def run(argv: list[str], *, cwd: Path, label: str) -> None:
    rendered = " ".join(argv)
    log(f"{label}：{rendered}")
    command = list(argv)
    use_shell = os.name == "nt" and command[0].lower().endswith((".cmd", ".bat"))
    completed = subprocess.run(
        subprocess.list2cmdline(command) if use_shell else command,
        cwd=str(cwd),
        env=build_env(),
        shell=use_shell,
    )
    if completed.returncode != 0:
        raise BuildError(f"{label} 失败（exit {completed.returncode}）")


def backend_version() -> str:
    text = BACKEND_PYPROJECT.read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise BuildError(f"{BACKEND_PYPROJECT} 缺少 [project] version", code=2)
    return match.group(1)


def require_uv() -> str:
    uv = shutil.which("uv")
    if uv is None:
        raise BuildError(
            "找不到 uv：先装 https://astral.sh/uv （或 --python 指定一个已装 PyInstaller 的解释器）",
            code=2,
        )
    return uv


def ensure_build_python(*, skip_venv: bool) -> Path:
    """准备一个只装 PyInstaller 的解释器（绝不装进 backend/.venv）。"""
    if skip_venv:
        if not VENV_PYTHON.is_file():
            raise BuildError(f"--skip-venv 但 {VENV_PYTHON} 不存在", code=2)
        return VENV_PYTHON
    uv = require_uv()
    if not VENV_PYTHON.is_file():
        run([uv, "venv", str(BUILD_VENV), "--python", "3.11"], cwd=REPO_ROOT, label="uv venv（构建用）")
    run(
        [uv, "pip", "install", "--python", str(VENV_PYTHON), PYINSTALLER_SPEC],
        cwd=REPO_ROOT,
        label=f"uv pip install {PYINSTALLER_SPEC}",
    )
    return VENV_PYTHON


def pyinstaller_argv(python: Path) -> list[str]:
    argv = [
        str(python),
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",  # 双击不弹控制台；--dry-run 走日志文件 + stdout（有控制台时）
        "--name",
        APP_NAME,
        "--paths",
        str(SRC_DIR),
        "--distpath",
        str(RELEASE_DIR),
        "--workpath",
        str(PYINSTALLER_WORK / "build"),
        "--specpath",
        str(PYINSTALLER_WORK / "spec"),
    ]
    if ICON.is_file():
        argv += ["--icon", str(ICON)]
    argv.append(str(ENTRY))
    return argv


def smoke_test(exe: Path, version: str) -> None:
    """真跑一次 ``--dry-run``：退出码必须 0，日志必须落盘。"""
    logs = TMP_DIR / "setup-smoke-logs"
    home = TMP_DIR / "setup-smoke-home"
    shutil.rmtree(logs, ignore_errors=True)
    shutil.rmtree(home, ignore_errors=True)
    argv = [str(exe), "--dry-run", "--prebuilt", "--home", str(home), "--logs-dir", str(logs)]
    log("冒烟：" + " ".join(argv))
    completed = subprocess.run(argv, cwd=str(REPO_ROOT), env=build_env())
    if completed.returncode != 0:
        raise BuildError(f"冒烟失败：--dry-run 退出码 {completed.returncode}")
    produced = sorted(logs.glob("setup-*.log"))
    if not produced:
        raise BuildError(f"冒烟失败：{logs} 里没有日志文件")
    body = produced[-1].read_text(encoding="utf-8", errors="replace")
    if "=== 1/6" not in body or "=== 6/6" not in body:
        raise BuildError(f"冒烟失败：日志里没有完整的六个阶段（{produced[-1]}）")
    log(f"冒烟通过：{produced[-1].name}（内部版本 {version}）")
    # 冒烟用过的临时家目录不该留在产物旁边。
    shutil.rmtree(home, ignore_errors=True)
    shutil.rmtree(logs, ignore_errors=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dir_stats(path: Path) -> tuple[int, int]:
    files = [item for item in path.rglob("*") if item.is_file()]
    return sum(item.stat().st_size for item in files), len(files)


def zip_dist(version: str) -> Path:
    """把 onedir 目录压成 Release asset：条目带一层 ``koven-setup/``。"""
    archive = RELEASE_DIR / f"{APP_NAME}-{version}-win-x64.zip"
    archive.unlink(missing_ok=True)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for item in sorted(DIST_DIR.rglob("*")):
            if not item.is_file():
                continue
            arcname = f"{DIST_DIR.name}/{item.relative_to(DIST_DIR).as_posix()}"
            bundle.write(item, arcname)
    if not archive.is_file() or archive.stat().st_size == 0:
        raise BuildError(f"zip 产物缺失或为空：{archive}")
    with zipfile.ZipFile(archive) as bundle:
        names = {name.replace("\\", "/") for name in bundle.namelist()}
    expected = f"{DIST_DIR.name}/{EXE_NAME}"
    if expected not in names:
        raise BuildError(f"zip 里没有 {expected}（解压后没法双击）：{archive}")
    return archive


def write_manifest(version: str, exe: Path, archive: Path, elapsed: float) -> Path:
    exe_bytes, exe_files = dir_stats(DIST_DIR)
    manifest = {
        "product": "koven-setup",
        "version": version,
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "build_seconds": round(elapsed, 1),
        "platform": sys.platform,
        "layout": "onedir",
        "signed": False,  # 没有证书：不伪造签名，文档里明说 SmartScreen 会提示
        "exe": str(exe.relative_to(REPO_ROOT)),
        "exe_dir_bytes": exe_bytes,
        "exe_dir_files": exe_files,
        "archive": archive.name,
        "archive_bytes": archive.stat().st_size,
        "archive_sha256": sha256_file(archive),
        "install_doc": "docs/desktop-installer.md",
    }
    target = RELEASE_DIR / MANIFEST_NAME
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(f"manifest：{target.relative_to(REPO_ROOT)}")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建 koven-setup.exe（PyInstaller onedir）")
    parser.add_argument("--python", default="", help="已装 PyInstaller 的解释器（默认建 .tmp/setup-build-venv）")
    parser.add_argument("--skip-venv", action="store_true", help="复用 .tmp/setup-build-venv，不重装 PyInstaller")
    parser.add_argument("--no-smoke", action="store_true", help="跳过构建后的 --dry-run 冒烟")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不建 venv、不打包")
    args = parser.parse_args(argv)

    started = time.perf_counter()
    version = backend_version()
    log(f"版本：{version}；入口：{ENTRY.relative_to(REPO_ROOT)}")

    if args.dry_run:
        python = Path(args.python) if args.python else VENV_PYTHON
        log("计划（dry-run）：")
        if not args.python:
            log(f"  uv venv {BUILD_VENV} --python 3.11")
            log(f"  uv pip install --python {VENV_PYTHON} {PYINSTALLER_SPEC}")
        log("  " + " ".join(pyinstaller_argv(python)))
        log(f"  → {DIST_DIR / EXE_NAME}")
        log(f"  → {RELEASE_DIR / f'{APP_NAME}-{version}-win-x64.zip'}")
        return 0

    if not ENTRY.is_file():
        raise BuildError(f"缺少入口文件：{ENTRY}", code=2)

    python = Path(args.python) if args.python else ensure_build_python(skip_venv=args.skip_venv)
    if args.python:
        log(f"使用指定解释器：{python}")

    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(DIST_DIR, ignore_errors=True)

    run(pyinstaller_argv(python), cwd=REPO_ROOT, label="PyInstaller（onedir）")

    exe = DIST_DIR / EXE_NAME
    if not exe.is_file():
        raise BuildError(f"PyInstaller 没产出 {exe}")
    exe_bytes, exe_files = dir_stats(DIST_DIR)
    log(f"onedir 就绪：{exe.relative_to(REPO_ROOT)}（{exe_bytes} bytes / {exe_files} files）")

    if not args.no_smoke:
        smoke_test(exe, version)

    archive = zip_dist(version)
    manifest_path = write_manifest(version, exe, archive, time.perf_counter() - started)

    print("")
    log("产物：")
    log(f"  {DIST_DIR.relative_to(REPO_ROOT)}/   （onedir，双击 {EXE_NAME}）")
    log(f"  {archive.relative_to(REPO_ROOT)}   （{archive.stat().st_size / 1024 / 1024:.1f} MiB）")
    log(f"  {manifest_path.relative_to(REPO_ROOT)}")
    log(
        "注意：产物未签名（无证书），首次运行会有 SmartScreen 提示；"
        "onedir 不是单文件，分发用上面的 zip。"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BuildError as exc:
        code = getattr(exc, "code", 4)
        print(f"[setup-exe] {exc}", file=sys.stderr)
        raise SystemExit(code)
