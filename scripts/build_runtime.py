"""P5-03：把后端 sidecar 打成 ``--onedir`` 独立 Python 运行时（含内置 ripgrep）。

铁律（用户要求，脚本里逐条落实）：

* **必须 ``--onedir``**：目录形态启动快、无 onefile 解压延迟，也不会被 Defender
  当成自解压木马；脚本显式断言 ``--onefile`` 绝不出现在命令行。
* **构建中间物只写仓库 ``.tmp/``**：workpath / distpath / specpath / TMP / TEMP 全部
  指向 ``.tmp``，PyInstaller 不会往 ``%LOCALAPPDATA%\\Temp`` 丢大文件。
* **不把 ``node_modules`` / ``.venv`` / 缓存复制进产物**：产物只包含 PyInstaller
  收集的运行时 + 本包的数据文件 + ``bin/rg.exe``；构建后按黑名单扫描产物目录。
* **无僵尸进程**：构建完在干净环境里真启动一次 sidecar（stdin 握手 + ``READY``），
  打 ``/api/v1/health``、``/api/v1/roles`` 后关 stdin 等它自己退出，再用 ``tasklist``
  断言没有残留 ``sidecar.exe``。
* **可审计**：输出 ``runtime-manifest.json``（版本号、文件数、总字节、逐文件 sha256）
  与「剔除列表 + 每个包的体积」。

用法::

    python scripts/build_runtime.py                # 正式产物 + 冒烟 + manifest
    python scripts/build_runtime.py --baseline     # 不剔除任何模块的对照组（体积对比）
    python scripts/build_runtime.py --no-smoke     # 只构建（CI 上快速验证可编译）
    python scripts/build_runtime.py --skip-fetch   # 强制要求 .tmp/vendor/rg/rg.exe 已就绪

退出码：``0`` 成功；``2`` 构建环境不满足（缺 PyInstaller / ripgrep）；``3`` 产物
自检失败；``4`` 冒烟失败。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import marshal
import os
import queue
import re
import shutil
import subprocess
import sys
# Windows 控制台/CI 默认 cp1252，中文日志会直接 UnicodeEncodeError。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except Exception:  # pragma: no cover - 非常规流（如 pytest 捕获）
        pass

import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
BACKEND_DIR: Final[Path] = REPO_ROOT / "backend"
ENTRY_SCRIPT: Final[Path] = REPO_ROOT / "scripts" / "sidecar_entry.py"
TMP_DIR: Final[Path] = REPO_ROOT / ".tmp"

DIST_ROOT: Final[Path] = TMP_DIR / "dist-runtime"
APP_NAME: Final[str] = "sidecar"
APP_DIR: Final[Path] = DIST_ROOT / APP_NAME
MANIFEST_PATH: Final[Path] = DIST_ROOT / "runtime-manifest.json"

BASELINE_ROOT: Final[Path] = TMP_DIR / "dist-baseline"
BASELINE_DIR: Final[Path] = BASELINE_ROOT / APP_NAME

WORK_DIR: Final[Path] = TMP_DIR / "build" / "runtime"
SPEC_DIR: Final[Path] = TMP_DIR / "build" / "runtime-spec"
BASELINE_WORK_DIR: Final[Path] = TMP_DIR / "build" / "baseline"
BASELINE_SPEC_DIR: Final[Path] = TMP_DIR / "build" / "baseline-spec"

RG_EXE: Final[Path] = TMP_DIR / "vendor" / "rg" / "rg.exe"
RG_COPYING: Final[Path] = TMP_DIR / "vendor" / "rg" / "COPYING"
RG_MANIFEST: Final[Path] = TMP_DIR / "vendor" / "rg" / "rg-manifest.json"
RG_FETCH_SCRIPT: Final[Path] = REPO_ROOT / "scripts" / "fetch_ripgrep.py"

#: 产物体积红线（05 P5-03：内嵌 Python 运行时 <= 125MB）。
MAX_ARTIFACT_BYTES: Final[int] = 125 * 1024 * 1024

#: PyInstaller 必须收集的非 .py 数据（技能正文在运行期按路径读取）。
DATA_FILES: Final[tuple[tuple[str, str], ...]] = (
    ("dev_swarm/roles/role_skills", "dev_swarm/roles/role_skills"),
    ("dev_swarm/skills/dev_swarm", "dev_swarm/skills/dev_swarm"),
)

#: 仓库根下的静态配置（预设表 / 密钥目录）。打包版缺了它们，
#: 设置页会直接 500（实测：PRESET_CATALOG_INVALID / SECRETS_ERROR）。
EXTRA_DATA_DIRS: Final[tuple[tuple[Path, str], ...]] = (
    (REPO_ROOT / "config", "config"),
)

#: 产物自检必须能在 ``_internal/`` 下找到的文件（缺任一项即判失败）。
REQUIRED_BUNDLED_ASSETS: Final[tuple[str, ...]] = (
    "config/provider_presets.json",
    "config/secrets_catalog.json",
)

#: 产物里绝对不允许出现的目录/文件名（复制 `.venv`/`node_modules`/缓存即失败）。
FORBIDDEN_ARTIFACT_PARTS: Final[tuple[str, ...]] = (
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".git",
    "site-packages",
    "secrets.dpapi",
)


@dataclass(frozen=True)
class ExcludePackage:
    """一组被 ``--exclude-module`` 剔除的模块（同一发行包可能有多个顶层模块）。"""

    package: str
    modules: tuple[str, ...]
    reason: str


#: 剔除表：全部是**运行时不可能用到**的分析类/开发类/可选加速类包。
#: 体积在构建后由 :func:`measure_excludes` 从真实产物与 venv 现算，不写死数字。
EXCLUDES: Final[tuple[ExcludePackage, ...]] = (
    ExcludePackage("tkinter", ("tkinter", "_tkinter", "tcl", "tk"), "桌面 GUI 工具包；sidecar 是无窗口进程"),
    ExcludePackage("matplotlib", ("matplotlib", "mpl_toolkits"), "绘图库；后端只产出 JSON/文本"),
    ExcludePackage("pytest", ("pytest", "_pytest", "pytest_asyncio", "pluggy"), "测试运行器；产物里不允许带测试框架"),
    ExcludePackage("IPython", ("IPython", "ipykernel", "jupyter", "notebook", "nbconvert"), "交互式 REPL/Jupyter 全家桶"),
    ExcludePackage("numpy", ("numpy",), "科学计算；仅可选分析库会拖进来"),
    ExcludePackage("pandas", ("pandas",), "数据分析；同上"),
    ExcludePackage("scipy", ("scipy",), "科学计算；同上"),
    ExcludePackage("Pillow", ("PIL",), "图像处理；截图直接走 Electron 剪贴板，不经 Python"),
    ExcludePackage("torch", ("torch", "tensorflow", "transformers"), "深度学习框架（几百 MB，绝不允许误收集）"),
    ExcludePackage("setuptools", ("setuptools", "pkg_resources", "_distutils_hack"), "构建期工具；运行期无 pkg_resources 需求"),
    ExcludePackage("distutils", ("distutils",), "Python 3.12 起已移除；避免 setuptools 影子包被拖入"),
    ExcludePackage("pip", ("pip", "wheel"), "包管理器；最终用户机器不需要装包"),
    ExcludePackage("yaml", ("yaml", "ruamel"), "PyYAML；配置只读写 JSON"),
    ExcludePackage("pywin32", ("win32", "win32api", "win32con", "win32gui", "win32ui", "win32com", "win32comext", "pythonwin", "pywintypes", "pywin32_system32"), "进程/窗口管理用 ctypes 直调 Win32，不需要 pywin32"),
    ExcludePackage("Qt/wx", ("PyQt5", "PyQt6", "PySide2", "PySide6", "wx"), "GUI 绑定；sidecar 无窗口"),
    ExcludePackage("sphinx-docutils", ("sphinx", "docutils", "pydoc_data"), "文档生成；运行期只用 logging"),
    ExcludePackage("coverage-linters", ("coverage", "mypy", "black", "ruff", "flake8", "pylint"), "开发期静态检查/覆盖率工具"),
    ExcludePackage("boto-sqlalchemy", ("boto3", "botocore", "sqlalchemy", "alembic"), "云 SDK/ORM；本产品只用 sqlite3 标准库"),
)

#: 明确**不能**剔除的包（曾经试过、被冒烟打回）：
#: * ``opentelemetry``：fastapi>=0.165 的 ``fastapi/telemetry/_api.py`` 在 import
#:   ``fastapi`` 时就硬依赖它，剔除后 sidecar 直接 ModuleNotFoundError（退出码 1）。
#:   体积约 227KB，留着的代价远低于让应用起不来。
CORE_DEPENDENCY_NOTES: Final[tuple[str, ...]] = (
    "opentelemetry：fastapi.telemetry 硬依赖，不可剔除",
    "click：uvicorn 命令行/配置层依赖，保留",
    "asyncio/multiprocessing/email：stdlib，uvicorn/watchfiles/httpx 在用",
)


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def log(message: str) -> None:
    print(f"[build] {message}", flush=True)


def dir_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return total


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_pyinstaller_version() -> str:
    try:
        from PyInstaller import __version__ as version
    except ImportError as exc:  # pragma: no cover - 构建环境缺失
        raise SystemExit(
            "[build] 当前解释器没有 PyInstaller。请用独立构建 venv：\n"
            "  uv venv .tmp/build-venv --python 3.11\n"
            "  uv pip install --python .tmp/build-venv/Scripts/python.exe -e backend 'pyinstaller>=6.10,<7'\n"
            "  .tmp/build-venv/Scripts/python.exe scripts/build_runtime.py\n"
            f"（原始错误：{exc}）"
        )
    return str(version)


def backend_version() -> str:
    """从 pyproject 读版本（不 import 包，避免污染构建解释器）。

    这个值同时是「随包 CLI wheel 的版本」：安装包里的 wheel 由 build_installer.py
    用同一份 ``backend/pyproject.toml`` 构建，两边必须一致，所以 manifest 里显式
    记下来源文件，便于装机后核对 CLI 与 sidecar 是否同版本。
    """
    text = (BACKEND_DIR / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    return match.group(1) if match else "0.0.0"


def build_env() -> dict[str, str]:
    """把子进程的临时目录全部钉在 ``.tmp/tmp``，杜绝系统 Temp 大文件。"""
    tmp = TMP_DIR / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(
        {
            "TMP": str(tmp),
            "TEMP": str(tmp),
            "TMPDIR": str(tmp),
            "PYTHONUTF8": "1",
            "PYTHONPATH": str(BACKEND_DIR),
        }
    )
    return env


def ensure_ripgrep(skip_fetch: bool) -> dict[str, Any]:
    """确保 ``.tmp/vendor/rg/rg.exe`` 存在且通过 sha256 校验。"""
    if RG_EXE.is_file():
        record = {}
        try:
            record = json.loads(RG_MANIFEST.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            record = {}
        actual = sha256_file(RG_EXE)
        recorded = str(record.get("rg_exe_sha256") or "")
        if recorded and recorded != actual:
            raise SystemExit(
                f"[build] {RG_EXE} 的 sha256 与 rg-manifest.json 不一致（{actual} != {recorded}）；"
                "删除后重跑 scripts/fetch_ripgrep.py"
            )
        log(f"ripgrep 就绪：{RG_EXE} ({RG_EXE.stat().st_size} bytes, sha256={actual[:16]}…)")
        return {"path": str(RG_EXE), "bytes": RG_EXE.stat().st_size, "sha256": actual, "manifest": record}

    if skip_fetch:
        raise SystemExit(
            f"[build] 缺少内置 ripgrep：{RG_EXE}（--skip-fetch 已禁用自动下载）"
        )
    log("未找到 .tmp/vendor/rg/rg.exe，调用 scripts/fetch_ripgrep.py 下载并校验…")
    completed = subprocess.run(
        [sys.executable, str(RG_FETCH_SCRIPT)], cwd=str(REPO_ROOT), env=build_env()
    )
    if completed.returncode != 0 or not RG_EXE.is_file():
        raise SystemExit(f"[build] 获取 ripgrep 失败（exit {completed.returncode}）")
    record = json.loads(RG_MANIFEST.read_text(encoding="utf-8"))
    return {
        "path": str(RG_EXE),
        "bytes": RG_EXE.stat().st_size,
        "sha256": sha256_file(RG_EXE),
        "manifest": record,
    }


# ---------------------------------------------------------------------------
# 构建
# ---------------------------------------------------------------------------


def pyinstaller_command(*, dist_dir: Path, work_dir: Path, spec_dir: Path, excludes: bool) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onedir",  # 铁律：禁止 --onefile
        "--noconfirm",
        "--clean",
        "--name",
        APP_NAME,
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(spec_dir),
        "--paths",
        str(BACKEND_DIR),
        "--log-level",
        "WARN",
    ]
    for source, destination in DATA_FILES:
        command += ["--add-data", f"{BACKEND_DIR / source}{os.pathsep}{destination}"]
    for source, destination in EXTRA_DATA_DIRS:
        command += ["--add-data", f"{source}{os.pathsep}{destination}"]
    if excludes:
        seen: set[str] = set()
        for package in EXCLUDES:
            for module in package.modules:
                if module in seen:
                    continue
                seen.add(module)
                command += ["--exclude-module", module]
    command.append(str(ENTRY_SCRIPT))
    if "--onefile" in command:  # pragma: no cover - 防线，永远不该发生
        raise SystemExit("[build] 禁止 --onefile（P5-03 铁律）")
    return command


def run_pyinstaller(*, dist_dir: Path, work_dir: Path, spec_dir: Path, excludes: bool) -> float:
    command = pyinstaller_command(dist_dir=dist_dir, work_dir=work_dir, spec_dir=spec_dir, excludes=excludes)
    log(f"PyInstaller {'（含剔除）' if excludes else '（对照组：不剔除）'} → {dist_dir / APP_NAME}")
    started = time.perf_counter()
    completed = subprocess.run(command, cwd=str(REPO_ROOT), env=build_env())
    elapsed = time.perf_counter() - started
    if completed.returncode != 0:
        raise SystemExit(f"[build] PyInstaller 失败（exit {completed.returncode}）")
    return elapsed


def bundle_ripgrep() -> dict[str, Any]:
    """把 rg.exe + 许可证复制到产物 ``bin/``（后端 find_ripgrep 的首选位置）。"""
    target_dir = APP_DIR / "bin"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "rg.exe"
    shutil.copy2(RG_EXE, target)
    if RG_COPYING.is_file():
        shutil.copy2(RG_COPYING, target_dir / "COPYING")
    # 冒烟前先证明这个 exe 能跑（bare env 下 --version 必须输出 ripgrep 版本）。
    completed = subprocess.run(
        [str(target), "--version"], capture_output=True, text=True, encoding="utf-8", env=build_env()
    )
    if completed.returncode != 0:
        raise SystemExit(f"[build] 随包 rg.exe 无法运行：{completed.stderr.strip()[:400]}")
    version_line = (completed.stdout or "").strip().splitlines()[0]
    log(f"内置 rg 自检：{version_line}")
    return {"bundled_path": str(target), "version_line": version_line}


# ---------------------------------------------------------------------------
# 体积测量（剔除列表逐包大小）
# ---------------------------------------------------------------------------


def _pyz_sizes(pyz_path: Path) -> dict[str, int]:
    """读取 PyInstaller PYZ 归档里每个模块的字节大小（marshal 后长度）。"""
    try:
        from PyInstaller.archive.readers import ZlibArchiveReader

        archive = ZlibArchiveReader(str(pyz_path))
        sizes: dict[str, int] = {}
        for name in archive.toc:
            try:
                sizes[name] = len(marshal.dumps(archive.extract(name)))
            except Exception:  # noqa: BLE001 - 个别模块不可反序列化不影响统计
                continue
        return sizes
    except Exception:  # noqa: BLE001 - 没有对照组产物时静默跳过
        return {}


def measure_excludes(baseline_dir: Path, venv_site_packages: Path) -> list[dict[str, Any]]:
    """逐包统计「对照产物里的字节数」与「如果整包复制会有多大」。

    * ``artifact_bytes``：对照组（不剔除）产物中这些模块真实占用的字节（PYZ 内 +
      磁盘目录），这是剔除带来的**真实**收益；
    * ``source_bytes``：构建 venv 里该包的安装体积（未安装为 0），用来说明“为什么
      要预先剔除”——开发机上装了 matplotlib/pytest 时 PyInstaller 可能顺着可选导入
      把它们拖进去。

    PYZ 归档在 PyInstaller 6 里嵌在 exe 内，只有在 workpath 里才有独立的
    ``PYZ-00.pyz``，因此优先读 workpath。
    """
    internal = baseline_dir / "_internal"
    pyz_candidates = (
        BASELINE_WORK_DIR / APP_NAME / "PYZ-00.pyz",
        internal / "PYZ-00.pyz",
    )
    pyz_sizes: dict[str, int] = {}
    for candidate in pyz_candidates:
        if candidate.is_file():
            pyz_sizes = _pyz_sizes(candidate)
            if pyz_sizes:
                break
    report: list[dict[str, Any]] = []
    for package in EXCLUDES:
        artifact_bytes = 0
        for module in package.modules:
            prefix = module + "."
            artifact_bytes += sum(size for name, size in pyz_sizes.items() if name == module or name.startswith(prefix))
            artifact_bytes += dir_bytes(internal / module)
            artifact_bytes += dir_bytes(internal / f"{module}.pyc")
        source_bytes = 0
        for module in package.modules:
            source_bytes += dir_bytes(venv_site_packages / module)
        report.append(
            {
                "package": package.package,
                "modules": list(package.modules),
                "reason": package.reason,
                "artifact_bytes": artifact_bytes,
                "source_bytes": source_bytes,
            }
        )
    return sorted(report, key=lambda item: item["artifact_bytes"], reverse=True)


# ---------------------------------------------------------------------------
# 产物自检
# ---------------------------------------------------------------------------


def verify_artifact() -> dict[str, Any]:
    if not (APP_DIR / f"{APP_NAME}.exe").is_file():
        raise SystemExit(f"[build] 产物缺少 {APP_NAME}.exe：{APP_DIR}")
    problems: list[str] = []
    file_count = 0
    total_bytes = 0
    for item in APP_DIR.rglob("*"):
        relative = item.relative_to(APP_DIR).as_posix()
        parts = set(relative.split("/"))
        if parts & set(FORBIDDEN_ARTIFACT_PARTS):
            problems.append(f"产物包含禁止内容：{relative}")
        if item.is_file():
            file_count += 1
            total_bytes += item.stat().st_size
    if total_bytes > MAX_ARTIFACT_BYTES:
        problems.append(f"产物体积 {total_bytes / 1e6:.1f}MB 超过红线 {MAX_ARTIFACT_BYTES / 1e6:.0f}MB")
    if not (APP_DIR / "bin" / "rg.exe").is_file():
        problems.append("产物缺少 bin/rg.exe（内置 ripgrep 未随包）")
    # 配置必须随包：缺了它设置页直接 500（2026-12-03 真机装完即复现）
    for relative in REQUIRED_BUNDLED_ASSETS:
        candidate = APP_DIR / "_internal" / relative
        if not candidate.is_file():
            problems.append(f"产物缺少 {relative}（打包版设置页会直接报错）")
    if problems:
        raise SystemExit("[build] 产物自检失败：\n  - " + "\n  - ".join(problems))
    return {"file_count": file_count, "total_bytes": total_bytes}


# ---------------------------------------------------------------------------
# 冒烟（裸环境启动 + 真实 HTTP）
# ---------------------------------------------------------------------------


def bare_env(home: Path) -> dict[str, str]:
    """只保留 Windows 系统目录的 PATH：没有 venv、没有 Python、没有 PYTHONPATH。"""
    tmp = home / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    system_root = os.environ.get("SYSTEMROOT") or r"C:\Windows"
    return {
        "PATH": rf"{system_root}\system32;{system_root};{system_root}\System32\Wbem",
        "SYSTEMROOT": system_root,
        "WINDIR": system_root,
        "TEMP": str(tmp),
        "TMP": str(tmp),
        "DEV_SWARM_HOME": str(home),
        "PYTHONUTF8": "1",
    }


def smoke_test(timeout_s: float = 60.0) -> dict[str, Any]:
    home = TMP_DIR / "smoke-home"
    if home.exists():
        shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True, exist_ok=True)
    token = "b" * 64
    env = bare_env(home)
    exe = APP_DIR / f"{APP_NAME}.exe"

    started = time.perf_counter()
    proc = subprocess.Popen(
        [str(exe)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(home),
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    assert proc.stdin is not None and proc.stdout is not None
    lines: queue.Queue[str] = queue.Queue()

    def pump() -> None:
        for line in proc.stdout:  # type: ignore[union-attr]
            lines.put(line)

    threading.Thread(target=pump, daemon=True).start()
    proc.stdin.write(json.dumps({"token": token, "parent_pid": os.getpid()}) + "\n")
    proc.stdin.flush()

    ready: dict[str, Any] | None = None
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            line = lines.get(timeout=0.2).strip()
        except queue.Empty:
            if proc.poll() is not None:
                break
            continue
        if line.startswith("READY "):
            ready = json.loads(line[len("READY "):])
            break
    if ready is None:
        stderr = ""
        if proc.stderr is not None:
            try:
                stderr = proc.stderr.read()[-4000:]
            except OSError:
                stderr = ""
        proc.kill()
        raise SystemExit(f"[build] 冒烟失败：sidecar 未输出 READY（退出码 {proc.poll()}）\n{stderr}")
    ready_s = time.perf_counter() - started

    base = f"http://127.0.0.1:{ready['port']}"
    checks: dict[str, Any] = {}
    for path in ("/api/v1/health", "/api/v1/roles"):
        request = urllib.request.Request(base + path, headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                body = response.read()
                checks[path] = {"status": response.status, "bytes": len(body)}
                if path.endswith("/health"):
                    checks[path]["body"] = json.loads(body.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            checks[path] = {"status": exc.code, "bytes": len(exc.read())}

    proc.stdin.close()
    try:
        exit_code = proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise SystemExit("[build] 冒烟失败：关闭 stdin 后 sidecar 20s 未退出（僵尸风险）")
    if exit_code != 0:
        raise SystemExit(f"[build] 冒烟失败：sidecar 退出码 {exit_code}（期望 0）")

    for path, check in checks.items():
        if check["status"] != 200:
            raise SystemExit(f"[build] 冒烟失败：GET {path} → {check['status']}")

    # 无僵尸：按镜像名扫本机，产物名 sidecar.exe 不允许残留。
    listing = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {APP_NAME}.exe", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    leftover = [
        line for line in (listing.stdout or "").splitlines() if APP_NAME.lower() in line.lower()
    ]
    if leftover:
        raise SystemExit(f"[build] 冒烟失败：仍有残留进程 {leftover}")

    log(
        f"冒烟通过：READY {ready_s:.2f}s，health/roles 200，进程优雅退出（0），无残留 {APP_NAME}.exe"
    )
    return {
        "ready_seconds": round(ready_s, 2),
        "port": ready["port"],
        "checks": checks,
        "exit_code": exit_code,
        "env": sorted(env.keys()),
    }


# ---------------------------------------------------------------------------
# manifest
# ---------------------------------------------------------------------------


def build_manifest(
    *,
    pyinstaller_version: str,
    build_seconds: float,
    ripgrep: dict[str, Any],
    excludes: list[dict[str, Any]],
    smoke: dict[str, Any] | None,
    artifact: dict[str, Any],
    baseline_bytes: int | None,
    venv_bytes: int | None,
) -> dict[str, Any]:
    files: list[dict[str, Any]] = []
    for item in sorted(APP_DIR.rglob("*")):
        if item.is_file():
            files.append(
                {
                    "path": item.relative_to(APP_DIR).as_posix(),
                    "bytes": item.stat().st_size,
                    "sha256": sha256_file(item),
                }
            )
    total_bytes = sum(entry["bytes"] for entry in files)
    runtime_bytes = sum(entry["bytes"] for entry in files if not entry["path"].startswith("bin/"))
    rg_bytes = int(ripgrep.get("bytes") or 0)
    baseline_with_rg = baseline_bytes + rg_bytes if baseline_bytes else None
    saved_bytes = baseline_bytes - runtime_bytes if baseline_bytes else None
    manifest = {
        "schema_version": 1,
        "product": "dev-swarm-desktop-sidecar",
        "app": APP_NAME,
        "mode": "onedir",
        "backend_version": backend_version(),
        "backend_pyproject": "backend/pyproject.toml",
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "pyinstaller": pyinstaller_version,
        "platform": f"{sys.platform}-{os.environ.get('PROCESSOR_ARCHITECTURE', 'unknown').lower()}",
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "build_seconds": round(build_seconds, 1),
        "entry": str(ENTRY_SCRIPT.relative_to(REPO_ROOT)).replace("\\", "/"),
        "data_files": [{"source": source, "dest": destination} for source, destination in DATA_FILES],
        "file_count": len(files),
        "total_bytes": total_bytes,
        "sizes": {
            "artifact_bytes": total_bytes,
            "runtime_bytes": runtime_bytes,
            "bundled_rg_bytes": rg_bytes,
            "baseline_bytes": baseline_bytes,
            "baseline_with_bundled_rg_bytes": baseline_with_rg,
            "saved_bytes": saved_bytes,
            "venv_site_packages_bytes": venv_bytes,
            "max_allowed_bytes": MAX_ARTIFACT_BYTES,
        },
        "ripgrep": {
            "version": str((ripgrep.get("manifest") or {}).get("ripgrep_version") or ""),
            "path": "bin/rg.exe",
            "bytes": ripgrep.get("bytes"),
            "sha256": ripgrep.get("sha256"),
        },
        "excludes": excludes,
        "core_dependency_notes": list(CORE_DEPENDENCY_NOTES),
        "smoke": smoke,
        "artifact_check": artifact,
        "files": files,
    }
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建 --onedir 独立 Python 运行时（P5-03）")
    parser.add_argument("--baseline", action="store_true", help="构建不剔除模块的对照组（用于体积对比）")
    parser.add_argument("--no-smoke", action="store_true", help="跳过裸环境冒烟（仅验证可编译）")
    parser.add_argument("--skip-fetch", action="store_true", help="ripgrep 缺失时不自动下载，直接失败")
    args = parser.parse_args(argv)

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    pyinstaller_version = read_pyinstaller_version()
    log(f"Python {sys.version.split()[0]} / PyInstaller {pyinstaller_version} / backend {backend_version()}")

    if args.baseline:
        run_pyinstaller(
            dist_dir=BASELINE_ROOT,
            work_dir=BASELINE_WORK_DIR,
            spec_dir=BASELINE_SPEC_DIR,
            excludes=False,
        )
        size = dir_bytes(BASELINE_DIR)
        log(f"对照组（不剔除）体积：{size} bytes ({size / 1e6:.1f} MB) → {BASELINE_DIR}")
        return 0

    ripgrep = ensure_ripgrep(skip_fetch=args.skip_fetch)
    if DIST_ROOT.exists():
        shutil.rmtree(DIST_ROOT, ignore_errors=True)
    build_seconds = run_pyinstaller(
        dist_dir=DIST_ROOT, work_dir=WORK_DIR, spec_dir=SPEC_DIR, excludes=True
    )

    rg_bundle = bundle_ripgrep()
    artifact = verify_artifact()

    baseline_bytes = dir_bytes(BASELINE_DIR) if BASELINE_DIR.exists() else None
    venv_site_packages = Path(sys.prefix) / "Lib" / "site-packages"
    excludes_report = measure_excludes(BASELINE_DIR, venv_site_packages)

    smoke = None
    if args.no_smoke:
        log("已跳过冒烟（--no-smoke）")
    else:
        smoke = smoke_test()

    manifest = build_manifest(
        pyinstaller_version=pyinstaller_version,
        build_seconds=build_seconds,
        ripgrep=ripgrep,
        excludes=excludes_report,
        smoke=smoke,
        artifact=artifact,
        baseline_bytes=baseline_bytes,
        venv_bytes=dir_bytes(venv_site_packages) or None,
    )

    final_bytes = manifest["total_bytes"]
    sizes = manifest["sizes"]
    log("")
    log("=" * 72)
    log(f"产物目录：{APP_DIR}")
    log(f"文件数：{manifest['file_count']}    总字节：{final_bytes} ({final_bytes / 1e6:.1f} MB)")
    log(f"    其中内置 rg：{sizes['bundled_rg_bytes']} bytes；运行时本体：{sizes['runtime_bytes']} bytes")
    if baseline_bytes:
        log(
            f"裁剪前（不剔除，{baseline_bytes} bytes）→ 裁剪后运行时本体 "
            f"{sizes['runtime_bytes']} bytes；节省 {sizes['saved_bytes']} bytes "
            f"（{sizes['saved_bytes'] / baseline_bytes * 100:.1f}%）"
        )
        log(f"同口径含内置 rg 的对照组：{sizes['baseline_with_bundled_rg_bytes']} bytes")
    log(f"manifest：{MANIFEST_PATH}")
    log(f"随包 ripgrep：{rg_bundle['version_line']}")
    if excludes_report:
        log("剔除列表（对照产物中实测字节）：")
        for item in excludes_report:
            if item["artifact_bytes"] or item["source_bytes"]:
                log(
                    f"  - {item['package']:<20} artifact={item['artifact_bytes']:>9} B "
                    f"venv={item['source_bytes']:>9} B  {item['reason']}"
                )
    log("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
