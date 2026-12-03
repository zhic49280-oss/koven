"""P5-04：一条命令打出 Windows NSIS 安装包 + 便携版。

流水线：``electron-vite build``（renderer/main/preload）→ ``scripts/build_runtime.py``
（PyInstaller ``--onedir`` sidecar + 内置 rg）→ ``electron-builder --win``（nsis + portable）。

铁律：

* 所有产物只写仓库 ``.tmp/``：``.tmp/release/``（安装包）、``.tmp/dist-runtime/``
  （sidecar）、``.tmp/electron-builder-cache/``、``.tmp/npm-cache/``、``.tmp/tmp/``
  （TEMP/TMP/TMPDIR）。绝不把大文件丢到 ``%LOCALAPPDATA%\\Temp``。
* 构建前自检 sidecar 布局：``sidecar.exe`` + ``bin/rg.exe`` 必须存在，否则不进入
  electron-builder（避免打出缺后端的空壳包）。
* 输出 ``installer-manifest.json``（产物路径 / 字节 / sha256 / sidecar 版本与文件数）。

用法::

    python scripts/build_installer.py
    python scripts/build_installer.py --skip-runtime     # 复用 .tmp/dist-runtime
    python scripts/build_installer.py --skip-renderer    # 复用 out/
    python scripts/build_installer.py --no-clean         # 保留 .tmp/release 旧产物

退出码：``0`` 成功；``2`` 工具链/依赖缺失；``3`` sidecar 产物不完整；``4`` 构建失败。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
# Windows 控制台/CI 默认 cp1252，中文日志会直接 UnicodeEncodeError。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except Exception:  # pragma: no cover - 非常规流（如 pytest 捕获）
        pass

import time
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
APPS_DESKTOP: Final[Path] = REPO_ROOT / "apps" / "desktop"
TMP_DIR: Final[Path] = REPO_ROOT / ".tmp"
RELEASE_DIR: Final[Path] = TMP_DIR / "release"
BUILD_VENV: Final[Path] = TMP_DIR / "build-venv"
VENV_PYTHON: Final[Path] = BUILD_VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
SIDECAR_DIR: Final[Path] = TMP_DIR / "dist-runtime" / "sidecar"
SIDECAR_EXE: Final[Path] = SIDECAR_DIR / ("sidecar.exe" if os.name == "nt" else "sidecar")
BUNDLED_RG: Final[Path] = SIDECAR_DIR / "bin" / "rg.exe"
NODE_MODULES: Final[Path] = APPS_DESKTOP / "node_modules"
ELECTRON_BUILDER_CLI: Final[Path] = NODE_MODULES / "electron-builder" / "out" / "cli" / "cli.js"
BUILDER_CONFIG: Final[Path] = APPS_DESKTOP / "electron-builder.yml"
ICON_PATH: Final[Path] = APPS_DESKTOP / "build" / "icon.ico"
CLI_TEMPLATE: Final[Path] = APPS_DESKTOP / "build" / "koven.cmd.in"
CLI_RENDERED: Final[Path] = TMP_DIR / "cli" / "koven.cmd"


def log(message: str) -> None:
    print(f"[installer] {message}", flush=True)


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
        raise SystemExit(f"[installer] {label} 失败（exit {completed.returncode}）")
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
        raise SystemExit(f"[installer] 找不到 {name}，请先安装并加入 PATH")
    return path


def ensure_build_venv() -> None:
    uv = require_tool("uv")
    if not VENV_PYTHON.exists():
        log(f"构建 venv 不存在，创建 {BUILD_VENV}（Python 3.11）")
        run([uv, "venv", str(BUILD_VENV), "--python", "3.11"], cwd=REPO_ROOT, label="uv venv")
    probe = subprocess.run(
        [str(VENV_PYTHON), "-c", "import PyInstaller, dev_swarm; print(PyInstaller.__version__)"],
        cwd=str(REPO_ROOT),
        env=build_env(),
        capture_output=True,
        text=True,
    )
    if probe.returncode != 0:
        log("构建 venv 缺 PyInstaller/dev_swarm，安装（editable backend）")
        run(
            [
                uv,
                "pip",
                "install",
                "--python",
                str(VENV_PYTHON),
                "-e",
                str(REPO_ROOT / "backend"),
                "pyinstaller>=6.10,<7",
            ],
            cwd=REPO_ROOT,
            label="uv pip install",
        )


def ensure_node_modules() -> None:
    missing = [
        path
        for path in (ELECTRON_BUILDER_CLI, NODE_MODULES / ".bin" / "electron-vite.cmd")
        if not path.exists()
    ]
    if missing:
        log(f"node_modules 不完整（缺 {len(missing)} 项），执行 npm ci")
        run([*npm_argv(), "ci", "--no-audit", "--no-fund"], cwd=APPS_DESKTOP, label="npm ci")


def build_renderer() -> None:
    run([*npm_argv(), "run", "build"], cwd=APPS_DESKTOP, label="electron-vite build")


def build_runtime() -> None:
    run(
        [str(VENV_PYTHON), str(REPO_ROOT / "scripts" / "build_runtime.py")],
        cwd=REPO_ROOT,
        label="build_runtime.py（PyInstaller --onedir + rg）",
    )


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


def render_cli_shim() -> None:
    """把 package.json 版本号渲染进 koven.cmd 模板（安装到 <dir>/bin）。"""
    if not CLI_TEMPLATE.is_file():
        raise SystemExit(f"[installer] 缺少 CLI shim 模板：{CLI_TEMPLATE}")
    package = json.loads((APPS_DESKTOP / "package.json").read_text(encoding="utf-8"))
    version = str(package.get("version", "0.0.0"))
    text = CLI_TEMPLATE.read_text(encoding="utf-8").replace("@DEVSWARM_VERSION@", version)
    CLI_RENDERED.parent.mkdir(parents=True, exist_ok=True)
    # cmd 在 Windows 上最稳的是 CRLF。
    CLI_RENDERED.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    log(f"CLI shim：{CLI_RENDERED}（koven {version}）")


def assert_sidecar_ready() -> None:
    missing = [str(path) for path in (SIDECAR_EXE, BUNDLED_RG) if not path.is_file()]
    if missing:
        raise SystemExit(
            "[installer] sidecar 产物不完整，缺少：\n  " + "\n  ".join(missing) +
            "\n先跑 scripts/build_runtime.py（或去掉 --skip-runtime）"
        )
    log(
        f"sidecar 就绪：{dir_bytes(SIDECAR_DIR)} bytes / "
        f"{sum(1 for p in SIDECAR_DIR.rglob('*') if p.is_file())} files"
    )


def run_electron_builder() -> None:
    node = require_tool("node")
    if not BUILDER_CONFIG.is_file():
        raise SystemExit(f"[installer] 缺少 electron-builder 配置：{BUILDER_CONFIG}")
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
        label="electron-builder（nsis + portable）",
    )


def collect_artifacts() -> list[dict[str, Any]]:
    artifacts: list[dict[str, Any]] = []
    for path in sorted(RELEASE_DIR.rglob("*.exe")):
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


def write_manifest(artifacts: list[dict[str, Any]], started_at: float) -> None:
    runtime_manifest = TMP_DIR / "dist-runtime" / "runtime-manifest.json"
    sidecar_manifest: dict[str, Any] = {}
    if runtime_manifest.is_file():
        try:
            sidecar_manifest = json.loads(runtime_manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            sidecar_manifest = {}
    manifest = {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "build_seconds": round(time.perf_counter() - started_at, 1),
        "platform": sys.platform,
        "artifacts": artifacts,
        "sidecar": {
            "dir": str(SIDECAR_DIR.relative_to(REPO_ROOT)),
            "files": sum(1 for p in SIDECAR_DIR.rglob("*") if p.is_file()),
            "bytes": dir_bytes(SIDECAR_DIR),
            "backend_version": sidecar_manifest.get("backend_version"),
            "python": sidecar_manifest.get("python"),
            "pyinstaller": sidecar_manifest.get("pyinstaller"),
            "rg": sidecar_manifest.get("ripgrep"),
        },
        "builder_config": str(BUILDER_CONFIG.relative_to(REPO_ROOT)),
    }
    target = RELEASE_DIR / "installer-manifest.json"
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(f"manifest：{target}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P5-04 Windows 安装包构建")
    parser.add_argument("--skip-runtime", action="store_true", help="复用 .tmp/dist-runtime")
    parser.add_argument("--skip-renderer", action="store_true", help="复用 apps/desktop/out")
    parser.add_argument("--no-clean", action="store_true", help="不清空 .tmp/release")
    parser.add_argument("--skip-node-install", action="store_true", help="不自动 npm ci")
    args = parser.parse_args(argv)

    started_at = time.perf_counter()

    if not args.no_clean:
        shutil.rmtree(RELEASE_DIR, ignore_errors=True)
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)

    ensure_build_venv()
    if not args.skip_node_install:
        ensure_node_modules()
    ensure_icon()
    render_cli_shim()

    if args.skip_renderer:
        log("跳过 electron-vite build（--skip-renderer）")
        if not (APPS_DESKTOP / "out" / "main" / "main.js").is_file():
            raise SystemExit("[installer] apps/desktop/out/main/main.js 不存在，不能跳过 renderer 构建")
    else:
        build_renderer()

    if args.skip_runtime:
        log("跳过 build_runtime.py（--skip-runtime）")
    else:
        build_runtime()
    assert_sidecar_ready()

    run_electron_builder()

    artifacts = collect_artifacts()
    if len(artifacts) < 2:
        raise SystemExit(f"[installer] 期望 2 个 .exe（nsis + portable），实际 {len(artifacts)}")
    write_manifest(artifacts, started_at)

    print("\n[installer] 产物：")
    print(f"{'name':<52}{'MiB':>8}  sha256")
    for item in artifacts:
        print(f"{item['name']:<52}{item['mib']:>8.2f}  {item['sha256'][:16]}…")
    total = sum(item["bytes"] for item in artifacts)
    log(f"完成：{len(artifacts)} 个安装包 / {total} bytes / {time.perf_counter() - started_at:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
