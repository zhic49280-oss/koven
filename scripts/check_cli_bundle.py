#!/usr/bin/env python3
"""自检发布链路：CLI wheel 单独发布 + 桌面只发 win-unpacked 的 zip。

背景（2026-12-04 路线 2）：不再发 NSIS 安装器，也不再把后端/sidecar 塞进桌面包。

* **CLI**：backend wheel 作为 Release asset，用户 ``pipx install``；
* **桌面**：electron-builder ``target: dir`` 产出 ``win-unpacked/``，
  ``scripts/build_installer.py`` 压成 ``koven-desktop-<ver>-win-x64-unpacked.zip``，
  用户侧 ``koven desktop install`` 下载解包。

本脚本只读配置 +（必要时）真构建一个 wheel + 真跑 ``pip install --dry-run``，
几十秒内结束，CI（release.yml 的「自检」步骤）可跑。检查项：

1. ``backend/pyproject.toml``：有 version，有 ``[project.scripts] koven``；
2. ``scripts/build_installer.py``：产 wheel 到 ``.tmp/release/wheel``、打包前断言
   存在、写 ``cli-manifest.json``；wheel 在 electron-builder **之前**、
   zip 在 electron-builder **之后**；zip 名模板含 win/x64/unpacked 三个词；
3. ``apps/desktop/electron-builder.yml``：``win.target`` 只有 ``dir``；
   出现 ``nsis`` / ``portable`` / sidecar 或 CLI 的 ``extraResources`` / ``extraFiles``
   一律失败（那意味着又在出安装器或往包里塞后端）；
4. ``.github/workflows/release.yml``：仍有自检步骤（门禁没被删）、跑
   ``build_installer.py``、上传 ``*.zip`` 与 ``*.whl``、不再发 ``*.exe``；
5. wheel 本体：METADATA/WHEEL/RECORD 结构、版本 = pyproject、entry_points 里有
   ``koven``，并且能被 ``pip install --dry-run``（没有 pip 时退回 uv）识别；
6. 真调用 ``dev_swarm.cli._pick_desktop_asset``：给定本仓库会产出的 asset 名，
   必须挑中桌面 zip（而不是旧安装器/便携版）。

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
PACKAGE_JSON = APPS_DESKTOP / "package.json"
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"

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
    if 'RELEASE_DIR / "wheel"' not in text:
        problems.append("wheel 产物不在 .tmp/release/wheel")
    if "def build_backend_wheel" not in text:
        problems.append("缺 build_backend_wheel()")
    if "def assert_cli_wheel_ready" not in text:
        problems.append("缺打包前 wheel 存在性断言 assert_cli_wheel_ready()")
    if "cli-manifest.json" not in text:
        problems.append("没有写 cli-manifest.json（排障缺少版本线索）")
    if "def zip_unpacked" not in text:
        problems.append("缺 zip_unpacked()：桌面目录没有压成 Release asset")
    if "def assert_unpacked_ready" not in text:
        problems.append("缺 assert_unpacked_ready()：不校验 win-unpacked/Koven.exe")

    # zip 名必须带 CLI 打分认的词（win / x64 / unpacked），否则 koven desktop install
    # 会挑错 asset 或者直接报「找不到 win-unpacked 的 zip」。
    template = installer.ZIP_ARTIFACT_TEMPLATE.lower()
    for word in ("win", "x64", "unpacked"):
        if word not in template:
            problems.append(f"ZIP_ARTIFACT_TEMPLATE 缺 {word!r}：{installer.ZIP_ARTIFACT_TEMPLATE}")
    for bad in ("setup", "portable", "installer"):
        if bad in template:
            problems.append(
                f"ZIP_ARTIFACT_TEMPLATE 含减分词 {bad!r}：{installer.ZIP_ARTIFACT_TEMPLATE}"
            )

    # 顺序：wheel → electron-builder → zip。用 main() 函数体里的调用位置判断。
    main_body = text.split("def main(", 1)[-1]
    wheel_at = main_body.find("build_backend_wheel()")
    builder_at = main_body.find("run_electron_builder()")
    zip_at = main_body.find("zip_unpacked(")
    if wheel_at < 0 or builder_at < 0 or zip_at < 0:
        problems.append(
            "main() 里缺 build_backend_wheel() / run_electron_builder() / zip_unpacked() 调用"
        )
    elif not wheel_at < builder_at < zip_at:
        problems.append("main() 顺序不是 wheel → electron-builder → zip")

    if problems:
        record("build_installer", "fail", "；".join(problems))
    else:
        record(
            "build_installer",
            "ok",
            "wheel → electron-builder → zip 顺序正确，zip 名含 win/x64/unpacked",
        )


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
        win = config.get("win") or {}
        targets = win.get("target") or []
        if isinstance(targets, (str, dict)):
            targets = [targets]
        names = [
            str(item.get("target") if isinstance(item, dict) else item).lower() for item in targets
        ]
        if names != ["dir"]:
            problems.append(f"win.target 应该只有 dir（实际：{names or '空'}）")
        if config.get("nsis") is not None:
            problems.append("不该再有 nsis 配置（不发安装器）")
        if config.get("portable") is not None:
            problems.append("不该再有 portable 配置（只发 win-unpacked 的 zip）")
        extras = config.get("extraResources") or []
        for item in extras if isinstance(extras, list) else []:
            if not isinstance(item, dict):
                continue
            target = _normalise(item.get("to") or "").lower()
            if "sidecar" in target or "cli" in target:
                problems.append(f"extraResources 仍带 {target}（sidecar/CLI wheel 不再随包）")
        extra_files = config.get("extraFiles") or []
        for item in extra_files if isinstance(extra_files, list) else []:
            if not isinstance(item, dict):
                continue
            target = _normalise(item.get("to") or "").lower()
            if "koven.cmd" in target:
                problems.append("extraFiles 仍带 bin/koven.cmd（CLI shim 随包已废弃）")
    else:
        # 没有 PyYAML 时退回文本断言：够抓住回退到 nsis/portable 的情况。
        if "target: nsis" in text or "target: portable" in text:
            problems.append("文本里仍有 nsis/portable target")
        if re.search(r"^nsis:\s*$", text, re.MULTILINE):
            problems.append("文本里仍有 nsis: 段")
        if re.search(r"^portable:\s*$", text, re.MULTILINE):
            problems.append("文本里仍有 portable: 段")
        if "to: sidecar" in text:
            problems.append("文本里仍有 to: sidecar")
        if "to: cli" in text:
            problems.append("文本里仍有 to: cli")

    if problems:
        record("electron-builder.yml", "fail", "；".join(problems))
    else:
        record(
            "electron-builder.yml",
            "ok",
            "target 只有 dir；无 nsis/portable/extraResources/extraFiles",
        )


# ---------------------------------------------------------------------------
# 4. release.yml
# ---------------------------------------------------------------------------


def check_release_workflow() -> None:
    if not RELEASE_WORKFLOW.is_file():
        record("release.yml", "fail", f"缺 {RELEASE_WORKFLOW}")
        return
    text = read_text(RELEASE_WORKFLOW)
    problems: list[str] = []
    if "check_cli_bundle.py" not in text:
        problems.append("自检门禁步骤被删了（必须保留 check_cli_bundle.py）")
    if "build_installer.py" not in text:
        problems.append("没有跑 scripts/build_installer.py")
    if "*.zip" not in text:
        problems.append("Release 上传没有 *.zip（桌面壳发不出去）")
    if "*.whl" not in text:
        problems.append("Release 上传没有 *.whl（CLI 发不出去，pipx 装不了）")
    if "*.exe" in text:
        problems.append("仍在发布 *.exe（NSIS/便携版已废弃）")
    if problems:
        record("release.yml", "fail", "；".join(problems))
    else:
        record("release.yml", "ok", "保留自检门禁；上传 *.zip + *.whl，不发 *.exe")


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
# 6. 真跑 CLI 的 asset 打分
# ---------------------------------------------------------------------------


def check_asset_picker() -> None:
    """用本仓库会产出的 asset 名喂给 ``_pick_desktop_asset``，必须挑中桌面 zip。"""
    try:
        if str(BACKEND_DIR) not in sys.path:
            sys.path.insert(0, str(BACKEND_DIR))
        from dev_swarm.cli import _pick_desktop_asset  # type: ignore[attr-defined]
    except Exception as exc:  # pragma: no cover - 依赖没装时跳过
        record("cli.asset-picker", "skip", f"import dev_swarm.cli 失败，跳过（{exc}）")
        return

    version = ""
    try:
        version = str(json.loads(read_text(PACKAGE_JSON)).get("version") or "")
    except (OSError, json.JSONDecodeError):
        pass
    version = version or "0.0.0"
    expected = installer.zip_artifact_name(version)
    release = {
        "tag_name": f"v{version}",
        "assets": [
            # 旧发布遗留：安装器和便携版还在，但不能被选中。
            {
                "name": f"Koven-{version}-x64-setup.exe",
                "browser_download_url": "https://example.invalid/a",
            },
            {
                "name": f"Koven-{version}-x64-portable.zip",
                "browser_download_url": "https://example.invalid/b",
            },
            {
                "name": f"dev_swarm_backend-{version}-py3-none-any.whl",
                "browser_download_url": "https://example.invalid/c",
            },
            {"name": expected, "browser_download_url": "https://example.invalid/d"},
        ],
    }
    try:
        picked = _pick_desktop_asset(release)
    except Exception as exc:  # CLI 抛 CliUsageError（不是 SystemExit）
        record("cli.asset-picker", "fail", f"打分报错：{exc}")
        return
    name = str(picked.get("name") or "")
    if name != expected:
        record("cli.asset-picker", "fail", f"挑中了 {name!r}，期望 {expected!r}")
        return
    record("cli.asset-picker", "ok", f"选中 {name}（不是旧 setup/portable）")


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
    parser = argparse.ArgumentParser(
        description="发布链路自检（CLI wheel + 桌面 win-unpacked zip）"
    )
    parser.add_argument(
        "--wheel", default="", help="直接检查指定 wheel（默认复用/构建 .tmp/release/wheel）"
    )
    parser.add_argument("--no-build", action="store_true", help="wheel 不存在时不构建，直接失败")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = parser.parse_args(argv)

    version = backend_version()
    check_pyproject(version)
    check_build_installer()
    check_builder_config()
    check_release_workflow()
    check_version_alignment(version)
    check_asset_picker()

    wheel = collect_wheel(args, version)
    if wheel is not None:
        check_wheel_structure(wheel, version)
        check_wheel_dry_run(wheel)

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
        counts = {
            status: sum(1 for item in RESULTS if item["status"] == status)
            for status in ("ok", "fail", "skip", "warn")
        }
        print(
            f"通过 {counts['ok']} / 失败 {counts['fail']} / 跳过 {counts['skip']} / 提示 {counts['warn']}"
        )
    if failures:
        print(f"\n[check] 失败：{len(failures)} 项（见上表）", file=sys.stderr)
        return 1
    print("\n[check] 发布链路自检通过（CLI wheel + 桌面 win-unpacked zip）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
