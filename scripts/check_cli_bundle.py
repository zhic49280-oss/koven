#!/usr/bin/env python3
"""P5-04 自检：安装包真的带上了 CLI wheel 吗？（不需要跑完整打包）

背景（用户 2026-12-03 定的安装形态）：CLI 是主产物，桌面包只是壳；机器上没有
``koven`` 时要能装一个。因此构建链必须做到：产出 wheel → 随包进 ``resources/cli``
→ 安装器检测不到 ``koven`` 时静默装到 ``%LOCALAPPDATA%\\Koven\\cli``。

本脚本只读配置 +（必要时）真构建一个 wheel + 真跑 ``pip install --dry-run``，
几十秒内结束，CI 可跑。检查项：

1. ``backend/pyproject.toml``：有 version，有 ``[project.scripts] koven``；
2. ``scripts/build_installer.py``：产出 wheel 到 ``.tmp/release/wheel``、打包前断言
   存在、写 ``cli-manifest.json``，且构建 wheel 发生在 electron-builder 之前；
3. ``apps/desktop/electron-builder.yml``：``extraResources`` 有
   ``from: .tmp/release/wheel`` → ``to: cli``，filter 含 ``*.whl``；nsis.include 指向
   ``build/installer.nsh``；
4. ``apps/desktop/build/installer.nsh``：有 ``where koven`` 检测、venv 建在
   ``%LOCALAPPDATA%\\Koven\\cli``、``pip install`` 随包 wheel、失败只写提示文件
   （全文不允许 ``Abort``）；
5. wheel 本体：METADATA/WHEEL/RECORD 结构、版本 = pyproject、entry_points 里有
   ``koven``，并且能被 ``pip install --dry-run``（没有 pip 时退回 uv）识别；
6. ``scripts/build_runtime.py``：把 pyproject version 写进 runtime-manifest
   （``.tmp/dist-runtime/runtime-manifest.json`` 存在时再核对数值）；
7. 有 makensis（electron-builder 缓存里通常有）时：真编译 installer.nsh 的安装/卸载
   分支，并真跑一遍 CLI 安装宏（wheel 目录故意留空 → 应静默写提示文件、退出 0）。

用法::

    python scripts/check_cli_bundle.py
    python scripts/check_cli_bundle.py --no-build     # wheel 不存在就失败，不构建
    python scripts/check_cli_bundle.py --wheel .tmp/release/wheel/xxx.whl
    python scripts/check_cli_bundle.py --json

退出码：``0`` 通过（skip/warn 不算失败）；``1`` 断言失败；``2`` 环境/文件缺失。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
BACKEND_DIR = REPO_ROOT / "backend"
APPS_DESKTOP = REPO_ROOT / "apps" / "desktop"
BUILDER_CONFIG = APPS_DESKTOP / "electron-builder.yml"
NSH_PATH = APPS_DESKTOP / "build" / "installer.nsh"
PACKAGE_JSON = APPS_DESKTOP / "package.json"
TMP_DIR = REPO_ROOT / ".tmp"
PROBE_DIR = TMP_DIR / "nsis-probe"

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except Exception:  # pragma: no cover - 非常规流（如 pytest 捕获）
        pass

# 复用构建脚本里的常量/函数，保证自检跑的就是打包那条路径（不是另一份拷贝）。
sys.path.insert(0, str(SCRIPTS_DIR))
import build_installer as installer  # noqa: E402

RESULTS: list[dict[str, str]] = []


def record(name: str, status: str, detail: str = "") -> None:
    """status: ok / fail / skip / warn。"""
    RESULTS.append({"check": name, "status": status, "detail": detail})


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SystemExit(f"[check] 读不到 {path}：{exc}")


def backend_version() -> str:
    text = read_text(BACKEND_DIR / "pyproject.toml")
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        record("pyproject.version", "fail", "backend/pyproject.toml 没有 [project] version")
        return ""
    record("pyproject.version", "ok", match.group(1))
    return match.group(1)


# ---------------------------------------------------------------------------
# 1. pyproject
# ---------------------------------------------------------------------------


def check_pyproject(version: str) -> None:
    text = read_text(BACKEND_DIR / "pyproject.toml")
    scripts = re.search(r"^\[project\.scripts\]\s*$", text, re.MULTILINE)
    entry = re.search(r'^koven\s*=\s*"([^"]+)"\s*$', text, re.MULTILINE)
    if not scripts or not entry:
        record(
            "pyproject.scripts",
            "fail",
            '缺 [project.scripts] koven = "dev_swarm.cli:main"（wheel 装进 venv 后不会有 koven 命令）',
        )
        return
    target = entry.group(1)
    module, _, _attr = target.partition(":")
    module_path = BACKEND_DIR / Path(*module.split("."))
    exists = module_path.with_suffix(".py").is_file() or (module_path / "__init__.py").is_file()
    if not exists:
        record("pyproject.scripts", "fail", f"entry point 指向不存在的模块：{target}")
        return
    record("pyproject.scripts", "ok", f"koven = {target}")


# ---------------------------------------------------------------------------
# 2. build_installer.py
# ---------------------------------------------------------------------------


def check_build_installer() -> None:
    text = read_text(SCRIPTS_DIR / "build_installer.py")
    problems: list[str] = []
    if "uv build" not in text or "--wheel" not in text:
        problems.append("没有调用 uv build --wheel（或等价 pip wheel）产出 wheel")
    if "pip wheel" not in text and "uv build" not in text:
        problems.append("既没有 uv build 也没有 pip wheel 回退")
    if ".tmp/release/wheel" not in text.replace("\\\\", "/") and "RELEASE_DIR / \"wheel\"" not in text:
        problems.append("wheel 产物不在 .tmp/release/wheel")
    if "def build_backend_wheel" not in text:
        problems.append("缺 build_backend_wheel()")
    if "def assert_cli_wheel_ready" not in text:
        problems.append("缺打包前 wheel 存在性断言 assert_cli_wheel_ready()")
    if "cli-manifest.json" not in text:
        problems.append("没有写 cli-manifest.json（安装器/排障缺少版本线索）")

    # 顺序：先 wheel 再 electron-builder。用 main() 函数体里的调用位置判断。
    main_body = text.split("def main(", 1)[-1]
    wheel_at = main_body.find("build_backend_wheel()")
    builder_at = main_body.find("run_electron_builder()")
    if wheel_at < 0 or builder_at < 0 or wheel_at > builder_at:
        problems.append("main() 里构建 wheel 不在 electron-builder 之前")

    if problems:
        record("build_installer", "fail", "；".join(problems))
    else:
        record("build_installer", "ok", "wheel → 断言 → electron-builder 顺序正确")


# ---------------------------------------------------------------------------
# 3. electron-builder.yml
# ---------------------------------------------------------------------------


def _yaml_load(text: str) -> Any | None:
    try:
        import yaml  # type: ignore[import-not-found]
    except ImportError:
        return None
    return yaml.safe_load(text)


def _normalise(value: str) -> str:
    return str(value).replace("\\", "/").strip("/")


def check_builder_config() -> None:
    text = read_text(BUILDER_CONFIG)
    config = _yaml_load(text)
    problems: list[str] = []

    if config is not None:
        extras = config.get("extraResources") or []
        if not isinstance(extras, list):
            problems.append("extraResources 不是列表")
            extras = []
        matches = [
            item
            for item in extras
            if isinstance(item, dict) and _normalise(item.get("to", "")) == "cli"
        ]
        if not matches:
            problems.append("extraResources 里没有 to: cli 的 wheel 条目")
        else:
            entry = matches[0]
            source = _normalise(entry.get("from", ""))
            if not source.endswith(".tmp/release/wheel"):
                problems.append(f"wheel extraResource 的 from 不是 .tmp/release/wheel：{source!r}")
            filters = entry.get("filter") or []
            if not any("*.whl" in str(item) for item in filters):
                problems.append("wheel extraResource 的 filter 不含 *.whl")

        nsis = config.get("nsis") or {}
        include = _normalise(nsis.get("include", "")) if isinstance(nsis, dict) else ""
        if include != "build/installer.nsh":
            problems.append(f"nsis.include 不是 build/installer.nsh：{include!r}")
    else:
        # 没有 PyYAML（CI 精简环境）时的结构兜底：按行扫 extraResources 块。
        block = re.search(r"^extraResources:\n((?:[ \t]+.*\n)+)", text, re.MULTILINE)
        body = block.group(1) if block else ""
        if "to: cli" not in body:
            problems.append("extraResources 里没有 to: cli（且无 PyYAML，走文本兜底）")
        if "../../.tmp/release/wheel" not in body.replace("\\", "/"):
            problems.append("extraResources 缺 ../../.tmp/release/wheel 来源")
        if "*.whl" not in body:
            problems.append("extraResources 的 filter 不含 *.whl")
        if "include: build/installer.nsh" not in text:
            problems.append("nsis.include 不是 build/installer.nsh")

    if problems:
        record("electron-builder.yml", "fail", "；".join(problems))
    else:
        record(
            "electron-builder.yml",
            "ok",
            "extraResources: .tmp/release/wheel → cli (*.whl)"
            + ("" if config is not None else "（PyYAML 缺失，文本兜底）"),
        )


# ---------------------------------------------------------------------------
# 4. installer.nsh
# ---------------------------------------------------------------------------

NSH_REQUIRED_PATTERNS: tuple[tuple[str, str, str], ...] = (
    ("path-probe-exe", r'where\.exe"?\s+koven\.exe', "探测 PATH 上已有的 koven.exe（pipx/uv/pip 装的 console script）"),
    ("path-probe-cmd", r'where\.exe"?\s+koven\.cmd', "探测 PATH 上已有的 koven.cmd（旧安装器的 shim）"),
    ("wheel-dir", r'resources\\cli', "安装器从 <安装目录>\\resources\\cli 取 wheel"),
    ("venv-home", r'LOCALAPPDATA\\Koven\\cli', "独立 venv 落在 %LOCALAPPDATA%\\Koven\\cli"),
    ("venv-create", r'-m venv', "用 python -m venv 建独立环境"),
    ("py-version-gate", r'version_info', "选 Python 时校验 3.11–3.13（py 默认可能是 3.10）"),
    ("pip-install", r'-m pip install', "用 venv 里的 pip 装随包 wheel"),
    ("wheel-glob", r'FindFirst[^\n]*\*\.whl', "按 *.whl 通配找 wheel（不写死版本号）"),
    ("silent-exec", r'nsExec::ExecToStack', "用 nsExec 静默执行且能拿到退出码"),
    ("hint-file", r'CLI-INSTALL\.txt', "装不上时写提示文件而不是弹窗/中断"),
    ("exists-guard", r'Scripts\\koven\.exe', "幂等：已有 koven.exe 就不重装"),
    ("macro-inserted", r'!insertmacro\s+DEVSWARM_ENSURE_CLI', "customInstall 里真的调用了 CLI 安装宏"),
)


def check_installer_nsh() -> None:
    text = read_text(NSH_PATH)
    problems: list[str] = []
    for _name, pattern, description in NSH_REQUIRED_PATTERNS:
        if not re.search(pattern, text):
            problems.append(f"缺「{description}」")
    if re.search(r"^\s*Abort\b", text, re.MULTILINE):
        problems.append("installer.nsh 里出现 Abort：CLI 安装失败会把整个安装器中断")
    if "Quit" in text:
        problems.append("installer.nsh 里出现 Quit（会提前退出安装）")
    # 实测：Windows where.exe 不带扩展名时匹配不到 koven.exe/cmd（`where koven` 返回 1），
    # 所以命令行里不允许出现不带扩展名的探测。
    if re.search(r"nsExec::ExecToStack[^\n]*where\.exe\"?\s+koven(?![.\w-])", text):
        problems.append("where 探测没带扩展名（Windows 上 where koven 匹配不到 koven.exe/cmd）")
    # 失败路径必须落到提示函数，而不是 raise/中断。
    if text.count("Call DevSwarmWriteCliHint") < 2:
        problems.append("CLI 安装的失败分支没有（或只有一处）写提示文件")

    if problems:
        record("installer.nsh", "fail", "；".join(problems))
    else:
        record(
            "installer.nsh",
            "ok",
            f"{len(NSH_REQUIRED_PATTERNS)} 项检测/安装/兜底逻辑齐全，无 Abort/Quit",
        )


# ---------------------------------------------------------------------------
# 5. wheel 本体
# ---------------------------------------------------------------------------


def _wheel_entries(wheel: Path) -> tuple[dict[str, str], bool, list[str]]:
    """返回 (dist-info 内文本文件, 是否有 RECORD, 顶层文件名列表)。"""
    texts: dict[str, str] = {}
    with zipfile.ZipFile(wheel) as archive:
        bad = archive.testzip()
        if bad is not None:
            raise SystemExit(f"[check] wheel 损坏（CRC 错误）：{bad}")
        names = archive.namelist()
        for name in names:
            if name.endswith((".dist-info/METADATA", ".dist-info/WHEEL", ".dist-info/entry_points.txt", ".dist-info/RECORD")):
                texts[name.rsplit("/", 1)[-1]] = archive.read(name).decode("utf-8", "replace")
    return texts, "RECORD" in texts, names


def check_wheel_structure(wheel: Path, version: str) -> None:
    problems: list[str] = []
    try:
        texts, has_record, names = _wheel_entries(wheel)
    except (zipfile.BadZipFile, KeyError) as exc:
        record("wheel.structure", "fail", f"{wheel.name} 不是合法 wheel：{exc}")
        return
    if not has_record:
        problems.append("缺 RECORD")
    metadata = texts.get("METADATA", "")
    if not metadata:
        problems.append("缺 METADATA")
    name_match = re.search(r"^Name:\s*(.+)$", metadata, re.MULTILINE)
    version_match = re.search(r"^Version:\s*(.+)$", metadata, re.MULTILINE)
    if not name_match:
        problems.append("METADATA 没有 Name")
    if not version_match:
        problems.append("METADATA 没有 Version")
    elif version and version_match.group(1).strip() != version:
        problems.append(
            f"wheel 版本 {version_match.group(1).strip()} != backend/pyproject.toml {version}"
        )
    if "dev_swarm/__init__.py" not in names:
        problems.append("wheel 里没有 dev_swarm/__init__.py")
    entry_points = texts.get("entry_points.txt", "")
    if "dev_swarm.cli:main" not in entry_points:
        problems.append("entry_points.txt 里没有 dev_swarm.cli:main")
    console_names = [
        line.split("=")[0].strip()
        for line in entry_points.splitlines()
        if "=" in line and not line.strip().startswith("[")
    ]
    if "koven" not in console_names:
        problems.append(f"console_scripts 里没有 koven（实际：{console_names}）")

    if problems:
        record("wheel.structure", "fail", "；".join(problems))
    else:
        record(
            "wheel.structure",
            "ok",
            f"{wheel.name}：Name={name_match.group(1).strip()} Version={version_match.group(1).strip()} "
            f"console_scripts={console_names} 文件数={len(names)}",
        )


def check_wheel_dry_run(wheel: Path) -> None:
    """用 pip（没有 pip 时用 uv）做一次真正的 --dry-run 解析。"""
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.pop("PYTHONPATH", None)

    has_pip = (
        subprocess.run(
            [sys.executable, "-m", "pip", "--version"],
            capture_output=True,
            text=True,
            env=env,
        ).returncode
        == 0
    )
    if has_pip:
        argv = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--dry-run",
            "--no-deps",
            "--no-index",
            "--disable-pip-version-check",
            str(wheel),
        ]
        tool = "pip"
    else:
        uv = shutil.which("uv")
        if not uv:
            record("wheel.pip-dry-run", "skip", "本机既没有 pip 也没有 uv，无法做 dry-run（结构检查已通过）")
            return
        argv = [
            uv,
            "pip",
            "install",
            "--dry-run",
            "--no-deps",
            "--python",
            str(Path(sys.executable)),
            str(wheel),
        ]
        tool = "uv pip"

    completed = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    output = (completed.stdout or "") + (completed.stderr or "")
    if completed.returncode != 0 and tool.startswith("uv") and "virtual environment" in output.lower():
        # 目标解释器不是 venv：uv 需要 --system 才肯解析。
        completed = subprocess.run(
            [*argv, "--system"], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env
        )
        output = (completed.stdout or "") + (completed.stderr or "")
    if completed.returncode != 0:
        record("wheel.pip-dry-run", "fail", f"{tool} 识别失败（exit {completed.returncode}）：{output.strip()[-600:]}")
        return
    summary = next(
        (line.strip() for line in output.splitlines() if "Would install" in line or "Would uninstall" in line or "Audited" in line),
        "",
    )
    if not summary:
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        summary = lines[-1] if lines else "ok"
    record("wheel.pip-dry-run", "ok", f"{tool} --dry-run 通过：{summary}")


# ---------------------------------------------------------------------------
# 6. runtime manifest
# ---------------------------------------------------------------------------


def check_runtime_manifest(version: str) -> None:
    source = read_text(SCRIPTS_DIR / "build_runtime.py")
    if '"backend_version": backend_version()' not in source:
        record("runtime-manifest", "fail", "build_runtime.py 没把 pyproject version 写进 manifest")
        return
    manifest_path = TMP_DIR / "dist-runtime" / "runtime-manifest.json"
    if not manifest_path.is_file():
        record("runtime-manifest", "ok", "build_runtime.py 写入 backend_version（尚无 manifest 产物，跳过数值核对）")
        return
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        record("runtime-manifest", "fail", f"runtime-manifest.json 解析失败：{exc}")
        return
    actual = manifest.get("backend_version")
    if not actual:
        record("runtime-manifest", "fail", "runtime-manifest.json 没有 backend_version")
    elif version and actual != version:
        record("runtime-manifest", "fail", f"manifest backend_version={actual} != pyproject {version}")
    else:
        record("runtime-manifest", "ok", f"backend_version={actual}（与 pyproject 一致）")


# ---------------------------------------------------------------------------
# 7. NSIS 语法门禁（有 makensis 才跑）
# ---------------------------------------------------------------------------


def find_makensis() -> Path | None:
    candidate = shutil.which("makensis")
    if candidate:
        return Path(candidate)
    search_roots = [TMP_DIR / "electron-builder-cache"]
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        search_roots.append(Path(local_appdata) / "electron-builder" / "Cache")
    for root in search_roots:
        if not root.is_dir():
            continue
        for path in sorted(root.glob("nsis-*/nsis-*/Bin/makensis.exe")):
            return path
    return None


PROBE_TEMPLATE = """Unicode true
RequestExecutionLevel user
Name "koven-nsh-probe"
OutFile "probe.exe"
InstallDir "$LOCALAPPDATA\\koven-nsh-probe"
{define}
!include "${{NSH_PATH}}"
{body}
"""

RUNTIME_PROBE_TEMPLATE = """Unicode true
RequestExecutionLevel user
Name "koven-cli-runtime-probe"
OutFile "probe-runtime.exe"
InstallDir "$LOCALAPPDATA\\koven-nsh-probe"
SilentInstall silent
ShowInstDetails show

!include "${NSH_PATH}"

Section "probe"
  ; 只跑 CLI 安装宏；PATH 追加那条线不跑（避免改注册表）。
  !insertmacro DEVSWARM_ENSURE_CLI
SectionEnd
"""


def compile_probe(makensis: Path, *, uninstaller: bool) -> tuple[bool, str]:
    PROBE_DIR.mkdir(parents=True, exist_ok=True)
    define = "!define BUILD_UNINSTALLER" if uninstaller else ""
    if uninstaller:
        body = 'Section "install"\nSectionEnd\n\nSection "Uninstall"\n  !insertmacro customUnInstall\nSectionEnd\n'
    else:
        body = 'Section "probe"\n  !insertmacro customInstall\nSectionEnd\n'
    script = PROBE_DIR / ("probe-uninstaller.nsi" if uninstaller else "probe-installer.nsi")
    script.write_text(
        PROBE_TEMPLATE.format(define=define, body=body), encoding="utf-8", newline="\n"
    )
    completed = subprocess.run(
        [
            str(makensis),
            "-V2",
            "-INPUTCHARSET",
            "UTF8",
            f"-DNSH_PATH={NSH_PATH}",
            str(script),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(PROBE_DIR),
    )
    output = ((completed.stdout or "") + (completed.stderr or "")).strip()
    return completed.returncode == 0, output[-800:]


def check_nsis_compile() -> None:
    makensis = find_makensis()
    if makensis is None:
        record("nsis.compile", "skip", "没找到 makensis（打包时 electron-builder 会自带，CI 里跳过语法门禁）")
        return
    for label, uninstaller in (("安装分支", False), ("卸载分支", True)):
        ok, output = compile_probe(makensis, uninstaller=uninstaller)
        if not ok:
            record("nsis.compile", "fail", f"{label}编译失败：{output}")
            return
    record("nsis.compile", "ok", f"installer.nsh 安装/卸载分支均编译通过（{makensis.name}）")


def _compatible_python() -> list[str] | None:
    """按 installer.nsh 的同一规则找一个 3.11–3.13 解释器（探针断言用）。"""
    win_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    launcher = win_dir / "py.exe"
    if not launcher.is_file():
        return None
    code = "import sys; sys.exit(0 if (3,11) <= sys.version_info < (3,14) else 1)"
    for version in ("-3.13", "-3.12", "-3.11"):
        completed = subprocess.run(
            [str(launcher), version, "-c", code], capture_output=True, text=True
        )
        if completed.returncode == 0:
            return [str(launcher), version]
    return None


def check_cli_runtime_probe() -> None:
    """真跑一遍 ``DEVSWARM_ENSURE_CLI`` 宏，证明它「装不上也不崩」。

    做法：wheel 目录故意留空 → 宏应走「没有 wheel」分支：能探测 PATH、找到/找不到
    Python、建 venv（找到了才建）、写 ``CLI-INSTALL.txt``，然后静默退出 0。
    所有路径都覆盖到 ``.tmp/nsis-probe/runtime``，不碰 ``%LOCALAPPDATA%``，也不写注册表。
    """
    makensis = find_makensis()
    if makensis is None:
        record("nsis.runtime-probe", "skip", "没有 makensis，无法编译运行时探针")
        return
    root = PROBE_DIR / "runtime"
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    (root / "cli").mkdir(parents=True, exist_ok=True)
    (root / "wheel").mkdir(parents=True, exist_ok=True)  # 故意空
    data_dir = root / "Koven"

    script = root / "probe-runtime.nsi"
    script.write_text(RUNTIME_PROBE_TEMPLATE, encoding="utf-8", newline="\n")
    defines = {
        "DEVSWARM_CLI_HOME": root / "cli",
        "DEVSWARM_WHEEL_DIR": root / "wheel",
        "DEVSWARM_DATA_DIR": data_dir,
    }
    compile_cmd = [str(makensis), "-V2", "-INPUTCHARSET", "UTF8", f"-DNSH_PATH={NSH_PATH}"]
    compile_cmd += [f"-D{key}={value}" for key, value in defines.items()]
    compile_cmd.append(str(script))
    compiled = subprocess.run(
        compile_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(root)
    )
    if compiled.returncode != 0:
        record("nsis.runtime-probe", "fail", f"探针编译失败：{((compiled.stdout or '') + (compiled.stderr or '')).strip()[-600:]}")
        return

    exe = root / "probe-runtime.exe"
    if not exe.is_file():
        record("nsis.runtime-probe", "fail", f"探针 exe 没生成：{exe}")
        return
    try:
        ran = subprocess.run(
            [str(exe)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            cwd=str(root),
        )
    except subprocess.TimeoutExpired:
        record("nsis.runtime-probe", "fail", "探针 300s 未退出（宏里可能有死循环/弹窗）")
        return
    if ran.returncode != 0:
        record("nsis.runtime-probe", "fail", f"探针退出码 {ran.returncode}（安装器不允许因 CLI 失败而失败）")
        return

    hint = data_dir / "CLI-INSTALL.txt"
    if not hint.is_file() or hint.stat().st_size == 0:
        record("nsis.runtime-probe", "fail", f"没写出提示文件：{hint}")
        return
    if (root / "cli" / "Scripts" / "koven.exe").exists():
        record("nsis.runtime-probe", "fail", "wheel 目录是空的却出现了 koven.exe（逻辑不对）")
        return
    # 有 3.11–3.13 时，宏应真的建出 venv（证明 py -3.1x -m venv 那段可用）；
    # 没有时（例如本机 py launcher 只有 3.10）就必须只剩提示文件。
    compatible = _compatible_python()
    venv_note = "无 3.11–3.13 解释器，走提示分支（符合预期）"
    venv_python = root / "cli" / "Scripts" / "python.exe"
    if compatible:
        if not venv_python.is_file():
            record(
                "nsis.runtime-probe",
                "fail",
                f"有 {compatible[-1]} 但没建出 venv（cli\\Scripts\\python.exe 缺失）",
            )
            return
        venv_note = f"{compatible[-1]} 建 venv 成功"
    elif venv_python.is_file():
        record("nsis.runtime-probe", "fail", "本机没有 3.11–3.13，却建出了 venv（版本门槛没生效）")
        return

    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            user_path, _ = winreg.QueryValueEx(key, "Path")
    except (OSError, ImportError):
        user_path = ""
    dirty = [
        entry
        for entry in str(user_path).split(";")
        if entry.strip() and "nsis-probe" in entry.strip().lower()
    ]
    if dirty:
        record(
            "nsis.runtime-probe",
            "fail",
            f"探针把 .tmp 路径写进了用户 PATH：{dirty}（宏在没有 wheel/没有 Python 时不应改 PATH）",
        )
        return

    record(
        "nsis.runtime-probe",
        "ok",
        f"无 wheel 时静默完成（exit 0，写 CLI-INSTALL.txt，{venv_note}，PATH 未改动）",
    )


# ---------------------------------------------------------------------------
# 版本一致性（提示，不判失败）
# ---------------------------------------------------------------------------


def check_version_alignment(version: str) -> None:
    try:
        package = json.loads(read_text(PACKAGE_JSON))
    except (OSError, json.JSONDecodeError) as exc:
        record("version.alignment", "warn", f"读不到 apps/desktop/package.json：{exc}")
        return
    app_version = str(package.get("version", ""))
    if not version or not app_version:
        record("version.alignment", "warn", f"app={app_version!r} backend={version!r}")
    elif app_version != version:
        record(
            "version.alignment",
            "warn",
            f"桌面 {app_version} != backend {version}：安装包名用桌面版本，wheel 是 backend 版本，建议对齐",
        )
    else:
        record("version.alignment", "ok", f"{app_version}")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def collect_wheel(args: argparse.Namespace, version: str) -> Path | None:
    if args.wheel:
        wheel = Path(args.wheel)
        if not wheel.is_absolute():
            wheel = (REPO_ROOT / wheel).resolve()
        if not wheel.is_file():
            record("wheel.file", "fail", f"指定 wheel 不存在：{wheel}")
            return None
        record("wheel.file", "ok", str(wheel.relative_to(REPO_ROOT)) if wheel.is_relative_to(REPO_ROOT) else str(wheel))
        return wheel

    wheels = sorted(installer.WHEEL_DIR.glob("*.whl"))
    if wheels:
        wheel = wheels[-1]
        record("wheel.file", "ok", f"复用 {wheel.relative_to(REPO_ROOT)}")
        return wheel
    if args.no_build:
        record("wheel.file", "fail", f"{installer.WHEEL_DIR} 里没有 wheel（--no-build 不允许现构建）")
        return None
    try:
        wheel = installer.build_backend_wheel()
    except SystemExit as exc:
        record("wheel.file", "fail", f"构建 wheel 失败：{exc}")
        return None
    record("wheel.file", "ok", f"现构建 {wheel.relative_to(REPO_ROOT)}")
    return wheel


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P5-04 安装包 CLI wheel 自检（不跑完整打包）")
    parser.add_argument("--wheel", default="", help="直接检查指定 wheel（默认复用/构建 .tmp/release/wheel）")
    parser.add_argument("--no-build", action="store_true", help="wheel 不存在时不构建，直接失败")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = parser.parse_args(argv)

    version = backend_version()
    check_pyproject(version)
    check_build_installer()
    check_builder_config()
    check_installer_nsh()
    check_runtime_manifest(version)
    check_version_alignment(version)

    wheel = collect_wheel(args, version)
    if wheel is not None:
        check_wheel_structure(wheel, version)
        check_wheel_dry_run(wheel)
    check_nsis_compile()
    check_cli_runtime_probe()

    failures = [item for item in RESULTS if item["status"] == "fail"]
    if args.json:
        print(json.dumps({"ok": not failures, "checks": RESULTS}, ensure_ascii=False, indent=2))
    else:
        print("")
        print(f"{'结果':<6}{'检查项':<26}说明")
        print("-" * 100)
        for item in RESULTS:
            mark = {"ok": "ok", "fail": "FAIL", "skip": "skip", "warn": "warn"}[item["status"]]
            print(f"{mark:<6}{item['check']:<26}{item['detail']}")
        print("-" * 100)
        counts = {status: sum(1 for item in RESULTS if item["status"] == status) for status in ("ok", "fail", "skip", "warn")}
        print(
            f"通过 {counts['ok']} / 失败 {counts['fail']} / 跳过 {counts['skip']} / 提示 {counts['warn']}"
        )
    if failures:
        print(f"\n[check] 失败：{len(failures)} 项（见上表）", file=sys.stderr)
        return 1
    print("\n[check] CLI wheel 随包链路自检通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
