"""构建桌面包：``win-unpacked`` 目录 + ``koven-desktop-<ver>-win-x64-unpacked.zip``。

流水线（2026-12-04 起，路线 2：不再发 NSIS 安装器）::

    uv build --wheel（backend → .tmp/release/wheel）
      → electron-vite build（renderer/main/preload）
      → electron-builder --win（target: dir，产出 .tmp/release/win-unpacked/）
      → 在 win-unpacked 根写 koven-version.json（version/build_time/git_sha）
      → 把 win-unpacked 压成 .tmp/release/koven-desktop-<ver>-win-x64-unpacked.zip

产物形态：

* **桌面**：只有 ``win-unpacked/`` 目录和它的 zip。zip 里保留一层
  ``win-unpacked/``，与 electron-builder 原生产物一致；``koven desktop install``
  的 ``_locate_unpacked_root`` 能识别这层目录。
* **CLI**：backend wheel 单独作为 Release asset 发布（用户用 ``pipx`` / ``uv tool``
  安装），**不再**塞进桌面包。桌面壳只是 CLI 的客户端，本地引擎由用户装的
  ``koven`` 提供。
* 不随包 sidecar、不出 NSIS / portable。

铁律：

* 所有产物只写仓库 ``.tmp/``：``.tmp/release/``（目录 + zip + wheel）、
  ``.tmp/electron-builder-cache/``、``.tmp/npm-cache/``、``.tmp/tmp/``
  （TEMP/TMP/TMPDIR）。绝不把大文件丢到 ``%LOCALAPPDATA%\\Temp``。
* 打包前自检 CLI wheel：``.tmp/release/wheel/*.whl`` 必须存在且带 ``koven``
  console script（缺了就发不出可装的 CLI）。
* 打 zip 前自检 ``win-unpacked/Koven.exe``；打完回读 zip，确认里面真有它，
  且 ``win-unpacked/koven-version.json`` 也在（否则 CLI 只能把版本记成「未知」）。
* 输出 ``release-manifest.json``（产物路径 / 字节 / sha256 / 版本）。

用法::

    python scripts/build_installer.py
    python scripts/build_installer.py --skip-renderer    # 复用 out/
    python scripts/build_installer.py --skip-wheel       # 复用 .tmp/release/wheel
    python scripts/build_installer.py --no-clean         # 保留 .tmp/release 旧产物

退出码：``0`` 成功；``2`` 工具链/依赖缺失；``4`` 构建失败。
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
from typing import Any, Final

# Windows 控制台/CI 默认 cp1252，中文日志会直接 UnicodeEncodeError。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except Exception:  # pragma: no cover - 非常规流（如 pytest 捕获）
        pass

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
APPS_DESKTOP: Final[Path] = REPO_ROOT / "apps" / "desktop"
BACKEND_DIR: Final[Path] = REPO_ROOT / "backend"
TMP_DIR: Final[Path] = REPO_ROOT / ".tmp"
RELEASE_DIR: Final[Path] = TMP_DIR / "release"
#: CLI wheel 落点（Release 单独发这个 asset，不再进桌面包）。
WHEEL_DIR: Final[Path] = RELEASE_DIR / "wheel"
WHEEL_MANIFEST: Final[Path] = WHEEL_DIR / "cli-manifest.json"
WEB_OUT_DIR: Final[Path] = APPS_DESKTOP / "out" / "web"
BACKEND_WEB_DIST: Final[Path] = BACKEND_DIR / "koven" / "web_dist"

BUILD_VENV: Final[Path] = TMP_DIR / "build-venv"
VENV_PYTHON: Final[Path] = BUILD_VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
NODE_MODULES: Final[Path] = APPS_DESKTOP / "node_modules"
ELECTRON_BUILDER_CLI: Final[Path] = NODE_MODULES / "electron-builder" / "out" / "cli" / "cli.js"
BUILDER_CONFIG: Final[Path] = APPS_DESKTOP / "electron-builder.yml"
ICON_PATH: Final[Path] = APPS_DESKTOP / "build" / "icon.ico"
PACKAGE_JSON: Final[Path] = APPS_DESKTOP / "package.json"

#: electron-builder 的目录产物（target: dir）。
UNPACKED_DIR: Final[Path] = RELEASE_DIR / "win-unpacked"
UNPACKED_EXE_NAME: Final[str] = "Koven.exe"
#: 写在 ``win-unpacked`` 根的版本清单，随 zip 一起发。
#: ``koven desktop install`` 先读它、再退到 zip 文件名；没有就只能记「未知」。
VERSION_FILE_NAME: Final[str] = "koven-version.json"
#: Release asset 名。``koven desktop install`` 的加分规则依赖这几个词：
#: win(+2) / unpacked(+2) / x64(+1)，setup|installer|portable(-4)。
ZIP_ARTIFACT_TEMPLATE: Final[str] = "koven-desktop-{version}-win-x64-unpacked.zip"

MANIFEST_NAME: Final[str] = "release-manifest.json"


def log(message: str) -> None:
    print(f"[package] {message}", flush=True)


def build_env() -> dict[str, str]:
    """所有子进程的缓存/临时目录全部钉在 ``.tmp/``。"""
    tmp = TMP_DIR / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(
        {
            "TMP": str(tmp),
            "TEMP": str(tmp),
            "TMPDIR": str(tmp),
            "npm_config_tmp": str(tmp),
            "npm_config_cache": str(TMP_DIR / "npm-cache"),
            "ELECTRON_BUILDER_CACHE": str(TMP_DIR / "electron-builder-cache"),
            "ELECTRON_CACHE": str(TMP_DIR / "electron-cache"),
            "PYTHONUTF8": "1",
        }
    )
    # 宿主机 Python（如 Hermes venv）的环境变量会污染构建 venv。
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    return env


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


def run(argv: list[str], *, cwd: Path, label: str, timeout: int | None = None) -> None:
    """运行子进程；Windows 上 ``.cmd``/``.bat`` 必须经 cmd.exe 启动。"""
    rendered = " ".join(argv)
    log(f"{label}: {rendered}")
    command = list(argv)
    started = time.perf_counter()
    if os.name == "nt" and command and command[0].lower().endswith((".cmd", ".bat")):
        # shell=True 让 Python 用 cmd.exe /c 执行，避免手工嵌套引号把
        # "C:\Program Files\nodejs\npm.CMD" 拆坏。
        completed = subprocess.run(
            subprocess.list2cmdline(command),
            cwd=str(cwd),
            env=build_env(),
            timeout=timeout,
            shell=True,
        )
    else:
        completed = subprocess.run(command, cwd=str(cwd), env=build_env(), timeout=timeout)
    elapsed = time.perf_counter() - started
    if completed.returncode != 0:
        raise SystemExit(f"[package] {label} 失败（exit {completed.returncode}）")
    log(f"{label} 完成（{elapsed:.1f}s）")


def npm_argv() -> list[str]:
    """直接用 node 跑 npm-cli.js（绕开 npm.CMD 的 cmd.exe 引号坑）。"""
    node = require_tool("node")
    npm_cli = Path(node).resolve().parent / "node_modules" / "npm" / "bin" / "npm-cli.js"
    if npm_cli.is_file():
        return [node, str(npm_cli)]
    return [require_tool("npm")]


def require_tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise SystemExit(f"[package] 找不到 {name}，请先安装并加入 PATH")
    return path


def ensure_node_modules() -> None:
    missing = [
        path
        for path in (ELECTRON_BUILDER_CLI, NODE_MODULES / ".bin" / "electron-vite.cmd")
        if not path.exists()
    ]
    if missing:
        log(f"node_modules 不完整（缺 {len(missing)} 项），执行 npm ci")
        run(
            [*npm_argv(), "ci", "--no-audit", "--no-fund"],
            cwd=APPS_DESKTOP,
            label="npm ci",
        )


def build_renderer() -> None:
    run([*npm_argv(), "run", "build"], cwd=APPS_DESKTOP, label="electron-vite build")


def ensure_icon() -> None:
    if ICON_PATH.exists():
        log(f"图标就绪：{ICON_PATH} ({ICON_PATH.stat().st_size} bytes)")
        return
    log("仓库无图标，生成纯标准库 ICO（不联网）")
    run(
        [sys.executable, str(REPO_ROOT / "scripts" / "make_icon.py")],
        cwd=REPO_ROOT,
        label="make_icon.py",
    )


def desktop_version() -> str:
    """桌面产物版本：来自 ``apps/desktop/package.json``（zip 文件名用它）。"""
    try:
        package = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"[package] 读不到 {PACKAGE_JSON}：{exc}") from exc
    version = str(package.get("version") or "").strip()
    if not version:
        raise SystemExit("[package] apps/desktop/package.json 缺少 version")
    return version


def zip_artifact_name(version: str) -> str:
    return ZIP_ARTIFACT_TEMPLATE.format(version=version)


def backend_version() -> str:
    """从 ``backend/pyproject.toml`` 读版本（不 import 包）。"""
    text = (BACKEND_DIR / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise SystemExit("[package] backend/pyproject.toml 缺少 [project] version")
    return match.group(1)


def _inspect_wheel(wheel: Path, version: str) -> dict[str, Any]:
    """读 wheel 元数据：发行名/版本/是否带 ``koven`` console script。"""
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        metadata_name = next((n for n in names if n.endswith(".dist-info/METADATA")), "")
        entry_points_name = next((n for n in names if n.endswith(".dist-info/entry_points.txt")), "")
        if not metadata_name:
            raise SystemExit(f"[package] wheel 里没有 METADATA：{wheel}")
        metadata = archive.read(metadata_name).decode("utf-8", "replace")
        entry_points = (
            archive.read(entry_points_name).decode("utf-8", "replace") if entry_points_name else ""
        )
    meta_name = re.search(r"^Name:\s*(.+)$", metadata, re.MULTILINE)
    meta_version = re.search(r"^Version:\s*(.+)$", metadata, re.MULTILINE)
    info = {
        "name": (meta_name.group(1).strip() if meta_name else ""),
        "version": (meta_version.group(1).strip() if meta_version else ""),
        "console_scripts": [
            line.split("=")[0].strip()
            for line in entry_points.splitlines()
            if "=" in line and not line.strip().startswith("[")
        ],
    }
    if info["version"] != version:
        raise SystemExit(
            f"[package] wheel 版本 {info['version']!r} 与 backend/pyproject.toml 的 {version!r} 不一致：{wheel}"
        )
    if "koven" not in info["console_scripts"]:
        raise SystemExit(
            "[package] wheel 没有 koven console script（backend/pyproject.toml 需要 "
            '[project.scripts] koven = "koven.cli:main"）；用户 pipx 装完不会有 koven 命令'
        )
    return info


def build_web_bundle(*, skip_web: bool = False) -> bool:
    """Build browser SPA assets (``out/web``) and stage into ``backend/koven/web_dist``."""
    if skip_web:
        log("skipping web SPA build (--skip-web)")
        if BACKEND_WEB_DIST.exists():
            shutil.rmtree(BACKEND_WEB_DIST, ignore_errors=True)
        return False

    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise SystemExit("[package] npm not found in PATH")
    run([npm, "run", "build:web"], cwd=APPS_DESKTOP, label="vite build web")
    if not (WEB_OUT_DIR / "index.html").is_file():
        raise SystemExit(f"[package] web build missing index.html: {WEB_OUT_DIR}")

    if BACKEND_WEB_DIST.exists():
        shutil.rmtree(BACKEND_WEB_DIST, ignore_errors=True)
    shutil.copytree(WEB_OUT_DIR, BACKEND_WEB_DIST)
    log(f"staged web_dist -> {BACKEND_WEB_DIST}")
    return True


def build_backend_wheel() -> Path:
    """构建后端 wheel，作为 Release 的 CLI asset（用户 pipx 安装用）。

    * 构建 venv 由 ``uv venv`` 创建，通常**没有 pip**，所以优先 ``uv build --wheel``；
      没有 uv 时才退回 ``<venv python> -m pip wheel --no-deps``。
    * 产物固定落 ``.tmp/release/wheel/``，每次先清空：旧版本的 wheel 一起发出去
      会让用户装错版本。
    * 文件名保持 PEP 427 原样（``koven_agent-<ver>-py3-none-any.whl``）。
      **不要**改名成 ``koven-<ver>-py3-none-any.whl``：pip/uv 会校验 dist-info
      目录前缀与文件名是否一致，改名后直接拒装。
    """
    if WHEEL_DIR.exists():
        shutil.rmtree(WHEEL_DIR, ignore_errors=True)
    WHEEL_DIR.mkdir(parents=True, exist_ok=True)
    uv = shutil.which("uv")
    try:
        if uv:
            run(
                [uv, "build", "--wheel", "--out-dir", str(WHEEL_DIR), str(BACKEND_DIR)],
                cwd=REPO_ROOT,
                label="uv build --wheel（backend）",
            )
        else:
            if not VENV_PYTHON.exists():
                raise SystemExit(
                    "[package] 既没有 uv 也没有构建 venv，无法产出 CLI wheel；"
                    "先跑 scripts/ensure（uv venv .tmp/build-venv）"
                )
            run(
                [
                    str(VENV_PYTHON),
                    "-m",
                    "pip",
                    "wheel",
                    "--no-deps",
                    "--wheel-dir",
                    str(WHEEL_DIR),
                    str(BACKEND_DIR),
                ],
                cwd=REPO_ROOT,
                label="pip wheel --no-deps（backend）",
            )
    finally:
        if BACKEND_WEB_DIST.exists():
            shutil.rmtree(BACKEND_WEB_DIST, ignore_errors=True)

    wheels = sorted(WHEEL_DIR.glob("*.whl"))
    if len(wheels) != 1:
        raise SystemExit(
            f"[package] 期望 {WHEEL_DIR} 里恰好 1 个 wheel，实际 {len(wheels)} 个：{wheels}"
        )
    wheel = wheels[0]
    version = backend_version()
    info = _inspect_wheel(wheel, version)
    record = {
        "product": "koven-cli",
        "backend_version": version,
        "wheel": wheel.name,
        "dist_name": info["name"],
        "console_scripts": info["console_scripts"],
        "bytes": wheel.stat().st_size,
        "sha256": sha256_file(wheel),
    }
    WHEEL_MANIFEST.write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    log(
        f"CLI wheel：{wheel.name}（{wheel.stat().st_size} bytes，"
        f"console_scripts={','.join(info['console_scripts'])}）"
    )
    return wheel


def assert_cli_wheel_ready() -> Path:
    wheels = sorted(WHEEL_DIR.glob("*.whl"))
    if not wheels:
        raise SystemExit(
            f"[package] 缺少 CLI wheel：{WHEEL_DIR} 为空\n"
            "先跑 scripts/build_installer.py（去掉 --skip-wheel）或 uv build --wheel ./backend"
        )
    wheel = wheels[-1]
    _inspect_wheel(wheel, backend_version())
    log(f"CLI wheel 就绪：{wheel.name}")
    return wheel


def run_electron_builder() -> None:
    node = require_tool("node")
    if not BUILDER_CONFIG.is_file():
        raise SystemExit(f"[package] 缺少 electron-builder 配置：{BUILDER_CONFIG}")
    run(
        [
            node,
            str(ELECTRON_BUILDER_CLI),
            "--win",
            "--config",
            str(BUILDER_CONFIG),
            "--publish",
            "never",
        ],
        cwd=APPS_DESKTOP,
        label="electron-builder（target: dir → win-unpacked）",
    )


def assert_unpacked_ready() -> Path:
    """electron-builder 的目录产物必须在、且带主程序。"""
    exe = UNPACKED_DIR / UNPACKED_EXE_NAME
    if not exe.is_file():
        raise SystemExit(
            f"[package] 没有目录产物：{exe} 不存在；"
            "electron-builder.yml 的 win.target 应该是 dir（不是 nsis/portable）"
        )
    files = sum(1 for p in UNPACKED_DIR.rglob("*") if p.is_file())
    log(f"win-unpacked 就绪：{dir_bytes(UNPACKED_DIR)} bytes / {files} files")
    return UNPACKED_DIR


def git_metadata() -> dict[str, Any]:
    """读仓库 HEAD 的 commit 信息；不是 git 仓库/没有 git 时留空（绝不编造哈希）。"""

    record: dict[str, Any] = {
        "git_sha": "",
        "git_short": "",
        "git_branch": "",
        "git_dirty": None,
    }

    def _git(*args: str) -> str:
        completed = subprocess.run(
            ["git", *args],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
        return completed.stdout.strip() if completed.returncode == 0 else ""

    try:
        record["git_sha"] = _git("rev-parse", "HEAD")
        record["git_short"] = _git("rev-parse", "--short", "HEAD")
        record["git_branch"] = _git("rev-parse", "--abbrev-ref", "HEAD")
        if record["git_sha"]:
            record["git_dirty"] = bool(_git("status", "--porcelain"))
    except (OSError, subprocess.SubprocessError):
        # git 缺失或超时：保留空字符串，让产物如实表示「不知道」。
        pass
    return record


def display_path(path: Path) -> str:
    """仓库内文件给相对路径，仓库外（测试临时目录）给绝对路径。"""

    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def write_version_file(version: str) -> Path:
    """在 ``win-unpacked`` 根写 ``koven-version.json``，压缩前先落地。

    ``koven desktop install/status/update`` 都优先读这个文件：它是「装着的到底是
    哪个版本」的最直接证据，比 zip 文件名更可靠（用户可以把 zip 改名）。
    """

    target = UNPACKED_DIR / VERSION_FILE_NAME
    record: dict[str, Any] = {
        "product": "koven-desktop",
        "version": version,
        "build_time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    record.update(git_metadata())
    target.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(
        f"版本文件：{display_path(target)}（version={version}，"
        f"git={record['git_short'] or '未识别'}）"
    )
    return target


def find_seven_zip() -> str | None:
    """找 7z：PATH 优先，再试 Windows 默认安装位置。找不到返回 ``None``。"""
    found = shutil.which("7z") or shutil.which("7za")
    if found:
        return found
    for candidate in (
        Path(r"C:\Program Files\7-Zip\7z.exe"),
        Path(r"C:\Program Files (x86)\7-Zip\7z.exe"),
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def _write_zip_stdlib(archive: Path) -> None:
    """没有 7z 时的兜底：stdlib zipfile，条目名统一 ``win-unpacked/...``。"""
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for item in sorted(UNPACKED_DIR.rglob("*")):
            if not item.is_file():
                continue
            arcname = f"{UNPACKED_DIR.name}/{item.relative_to(UNPACKED_DIR).as_posix()}"
            bundle.write(item, arcname)


def zip_unpacked(version: str) -> Path:
    """把 ``win-unpacked/`` 压成 Release asset，并回读校验。

    压缩工具优先 7z（CI/开发机常自带，保留属性位）；没有 7z 就退回 stdlib
    zipfile（内容一致，只是压缩率略低，且能保证本地也能复现这条链路）。
    zip 里保留一层 ``win-unpacked/``，与 electron-builder 原生产物一致。
    """
    if not (UNPACKED_DIR / UNPACKED_EXE_NAME).is_file():
        raise SystemExit(f"[package] 打 zip 前缺少主程序：{UNPACKED_DIR / UNPACKED_EXE_NAME}")
    archive = RELEASE_DIR / zip_artifact_name(version)
    archive.unlink(missing_ok=True)
    seven = find_seven_zip()
    if seven:
        # cwd=RELEASE_DIR + 相对路径，zip 里的条目就是 win-unpacked/xxx。
        try:
            run(
                [seven, "a", "-tzip", "-mx=5", "-y", str(archive), UNPACKED_DIR.name],
                cwd=RELEASE_DIR,
                label="7z a -tzip（win-unpacked）",
            )
        except SystemExit as exc:
            # 7z 失败（版本/权限/参数）不该让整条发布链路红：清掉半成品，退回 stdlib。
            archive.unlink(missing_ok=True)
            log(f"7z 压缩失败（{exc}），改用 stdlib zipfile")
            _write_zip_stdlib(archive)
    else:
        log("没有 7z，用 stdlib zipfile 压缩 win-unpacked（内容一致）")
        _write_zip_stdlib(archive)
    if not archive.is_file() or archive.stat().st_size == 0:
        raise SystemExit(f"[package] zip 产物缺失或为空：{archive}")
    with zipfile.ZipFile(archive) as bundle:
        names = {name.replace("\\", "/") for name in bundle.namelist()}
    expected = f"{UNPACKED_DIR.name}/{UNPACKED_EXE_NAME}"
    if expected not in names:
        raise SystemExit(f"[package] zip 里没有 {expected}（koven desktop install 会认不出）：{archive}")
    expected_version = f"{UNPACKED_DIR.name}/{VERSION_FILE_NAME}"
    if expected_version not in names:
        raise SystemExit(
            f"[package] zip 里没有 {expected_version}（koven desktop install 会把版本记成「未知」）：{archive}"
        )
    log(
        f"桌面 zip：{archive.name}（{archive.stat().st_size} bytes，"
        f"{len(names)} entries）"
    )
    return archive


def collect_artifacts(archive: Path, wheel: Path | None) -> list[dict[str, Any]]:
    """Release 上的文件资产：桌面 zip + CLI wheel。"""
    paths = [archive]
    if wheel is not None and wheel.is_file():
        paths.append(wheel)
    artifacts: list[dict[str, Any]] = []
    for path in paths:
        artifacts.append(
            {
                "name": path.name,
                "path": str(path.relative_to(REPO_ROOT)),
                "bytes": path.stat().st_size,
                "mib": round(path.stat().st_size / (1024 * 1024), 2),
                "sha256": sha256_file(path),
            }
        )
    return artifacts


def write_manifest(
    artifacts: list[dict[str, Any]],
    archive: Path,
    started_at: float,
    wheel: Path | None,
) -> None:
    cli_record: dict[str, Any] | None = None
    if wheel is not None and wheel.is_file():
        cli_record = {
            "wheel": wheel.name,
            "path": str(wheel.relative_to(REPO_ROOT)),
            "backend_version": backend_version(),
            "install": "pipx install <wheel>（或 uv tool install）",
        }
    manifest = {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "build_seconds": round(time.perf_counter() - started_at, 1),
        "platform": sys.platform,
        "desktop": {
            "version": desktop_version(),
            "version_file": VERSION_FILE_NAME,
            "unpacked_dir": str(UNPACKED_DIR.relative_to(REPO_ROOT)),
            "unpacked_bytes": dir_bytes(UNPACKED_DIR),
            "unpacked_files": sum(1 for p in UNPACKED_DIR.rglob("*") if p.is_file()),
            "zip": archive.name,
            "install": "koven desktop install（下载并解包这个 zip）",
        },
        "artifacts": artifacts,
        "cli": cli_record,
        "builder_config": str(BUILDER_CONFIG.relative_to(REPO_ROOT)),
    }
    target = RELEASE_DIR / MANIFEST_NAME
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(f"manifest：{target}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建 Windows 桌面包（win-unpacked 目录 + zip）")
    parser.add_argument("--skip-renderer", action="store_true", help="复用 apps/desktop/out")
    parser.add_argument("--skip-web", action="store_true", help="skip bundling Web SPA into wheel")
    parser.add_argument("--skip-wheel", action="store_true", help="复用 .tmp/release/wheel 里的 CLI wheel")
    parser.add_argument("--no-clean", action="store_true", help="不清空 .tmp/release")
    parser.add_argument("--skip-node-install", action="store_true", help="不自动 npm ci")
    args = parser.parse_args(argv)

    started_at = time.perf_counter()

    if not args.no_clean:
        shutil.rmtree(RELEASE_DIR, ignore_errors=True)
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)

    if not args.skip_node_install:
        ensure_node_modules()
    ensure_icon()

    # 注意：wheel 必须在 --no-clean 清空 RELEASE_DIR *之后* 构建/断言，
    # 否则 --no-clean 会把上一轮的 wheel 留在产物里。
    if args.skip_wheel:
        log("跳过 wheel 构建（--skip-wheel）")
        wheel: Path | None = assert_cli_wheel_ready()
    else:
        build_web_bundle(skip_web=args.skip_web)
        wheel = build_backend_wheel()

    if args.skip_renderer:
        log("跳过 electron-vite build（--skip-renderer）")
        if not (APPS_DESKTOP / "out" / "main" / "main.js").is_file():
            raise SystemExit("[package] apps/desktop/out/main/main.js 不存在，不能跳过 renderer 构建")
    else:
        build_renderer()

    run_electron_builder()
    assert_unpacked_ready()
    # 版本文件必须在打 zip 之前写：zip 里带上它，install 才不会把版本记成「未知」。
    write_version_file(desktop_version())
    archive = zip_unpacked(desktop_version())

    artifacts = collect_artifacts(archive, wheel)
    write_manifest(artifacts, archive, started_at, wheel)

    print("\n[package] 产物：")
    print(f"{'name':<52}{'MiB':>8}  sha256")
    for item in artifacts:
        print(f"{item['name']:<52}{item['mib']:>8.2f}  {item['sha256'][:16]}…")
    log(
        f"完成：{len(artifacts)} 个 Release asset / "
        f"win-unpacked {dir_bytes(UNPACKED_DIR)} bytes / {time.perf_counter() - started_at:.1f}s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
