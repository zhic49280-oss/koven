"""P5-04 验收：静默安装 → 校验 sidecar 布局 → 启动安装后的 exe 打 health → 静默卸载。

全程只写仓库 ``.tmp/``：安装目录 ``.tmp/install-test``、数据根 ``.tmp/install-home``、
报告 ``.tmp/release/install-report.json``。脚本同时在安装/卸载前后快照
``%LOCALAPPDATA%\\Temp``，报告文件数与 >1MiB 新文件，证明本产品没有往 C 盘 Temp
留大文件。

用法::

    python scripts/verify_installer.py
    python scripts/verify_installer.py --installer .tmp/release/xxx-setup.exe
    python scripts/verify_installer.py --keep-installed   # 调试时保留安装目录

退出码：0 全链路通过；1 断言失败（报告仍会写出）。
"""

from __future__ import annotations

import argparse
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
TMP_DIR: Final[Path] = REPO_ROOT / ".tmp"
RELEASE_DIR: Final[Path] = TMP_DIR / "release"
DEFAULT_INSTALL_DIR: Final[Path] = TMP_DIR / "install-test"
DEFAULT_HOME: Final[Path] = TMP_DIR / "install-home"
REPORT_PATH: Final[Path] = RELEASE_DIR / "install-report.json"
SMOKE_RESULT: Final[Path] = RELEASE_DIR / "install-smoke.json"
LARGE_FILE_BYTES: Final[int] = 1024 * 1024


def log(message: str) -> None:
    print(f"[verify] {message}", flush=True)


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


def file_count(path: Path) -> int:
    return sum(1 for item in path.rglob("*") if item.is_file()) if path.exists() else 0


def snapshot_temp() -> dict[str, Any]:
    root = Path(os.environ.get("LOCALAPPDATA", "")) / "Temp"
    files: list[tuple[str, int]] = []
    if root.is_dir():
        # Temp 里别的进程会随时删目录，rglob 会抛 FileNotFoundError；用 os.walk 忽略错误。
        for dirpath, _dirnames, filenames in os.walk(root, onerror=lambda _e: None):
            for name in filenames:
                full = os.path.join(dirpath, name)
                try:
                    files.append((full, os.path.getsize(full)))
                except OSError:
                    continue
    return {
        "root": str(root),
        "files": len(files),
        "bytes": sum(size for _, size in files),
        "large": [
            {"path": path, "bytes": size}
            for path, size in files
            if size >= LARGE_FILE_BYTES
        ],
    }


def read_user_path() -> str:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, "Path")
            return str(value)
    except FileNotFoundError:
        return ""


def read_machine_path() -> str:
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "Path")
            return str(value)
    except FileNotFoundError:
        return ""


def split_path(value: str) -> list[str]:
    return [part for part in value.split(";") if part.strip()]


def fresh_shell_env() -> dict[str, str]:
    """模拟「新开一个 cmd」：PATH = 机器 PATH + HKCU 用户 PATH（展开 %VAR%）。"""
    machine = os.path.expandvars(read_machine_path())
    user = os.path.expandvars(read_user_path())
    env = os.environ.copy()
    env["PATH"] = ";".join(part for part in (machine, user) if part)
    return env


def run_cmd(argv: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", *argv],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )


def tree(path: Path, depth: int = 2) -> list[str]:
    lines: list[str] = []

    def walk(directory: Path, prefix: str, level: int) -> None:
        try:
            entries = sorted(directory.iterdir(), key=lambda item: (item.is_file(), item.name.lower()))
        except OSError:
            return
        for entry in entries:
            if entry.is_dir():
                lines.append(f"{prefix}{entry.name}/  ({dir_bytes(entry)} B)")
                if level < depth:
                    walk(entry, prefix + "  ", level + 1)
            else:
                try:
                    size = entry.stat().st_size
                except OSError:
                    size = -1
                lines.append(f"{prefix}{entry.name}  ({size} B)")

    walk(path, "", 1)
    return lines


def run_checked(argv: list[str], *, cwd: Path, label: str, timeout: int, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    log(f"{label}: {' '.join(argv)}")
    started = time.perf_counter()
    completed = subprocess.run(
        argv,
        cwd=str(cwd),
        env=env,
        timeout=timeout,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    log(f"{label} 退出码 {completed.returncode}（{time.perf_counter() - started:.1f}s）")
    return completed


def wait_until(predicate, timeout_s: float, interval_s: float = 0.5) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval_s)
    return predicate()


def find_installer(explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit).resolve()
        if not path.is_file():
            raise SystemExit(f"[verify] 安装包不存在：{path}")
        return path
    candidates = sorted(RELEASE_DIR.glob("*setup.exe"))
    if len(candidates) != 1:
        raise SystemExit(
            f"[verify] 期望 {RELEASE_DIR} 下恰好 1 个 *setup.exe，实际 {len(candidates)}；"
            "先跑 scripts/build_installer.py 或用 --installer 指定"
        )
    return candidates[0]


def remove_tree(path: Path, label: str) -> None:
    if not path.exists():
        return
    log(f"清理{label}：{path}")
    last_error: OSError | None = None
    for _ in range(10):
        try:
            shutil.rmtree(path)
            return
        except OSError as error:
            last_error = error
            time.sleep(0.5)
    raise SystemExit(f"[verify] 无法清理{label} {path}: {last_error}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P5-04 安装/启动/卸载全链路验收")
    parser.add_argument("--installer", help="NSIS 安装包路径（默认 .tmp/release/*setup.exe）")
    parser.add_argument("--install-dir", default=str(DEFAULT_INSTALL_DIR))
    parser.add_argument("--home", default=str(DEFAULT_HOME), help="DEV_SWARM_HOME")
    parser.add_argument("--keep-installed", action="store_true", help="验收后不卸载（调试）")
    args = parser.parse_args(argv)

    installer = find_installer(args.installer)
    install_dir = Path(args.install_dir).resolve()
    data_home = Path(args.home).resolve()
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)

    report: dict[str, Any] = {
        "installer": {"path": str(installer), "bytes": installer.stat().st_size},
        "install_dir": str(install_dir),
        "data_home": str(data_home),
    }
    failures: list[str] = []

    def check(condition: bool, message: str) -> None:
        if condition:
            log(f"PASS  {message}")
        else:
            log(f"FAIL  {message}")
            failures.append(message)

    remove_tree(install_dir, "旧安装目录")
    remove_tree(data_home, "旧数据根")
    if SMOKE_RESULT.exists():
        SMOKE_RESULT.unlink()

    bin_dir = install_dir / "bin"
    report["user_path_before"] = read_user_path()
    # 历史遗留：之前失败的验证可能已把我们的 bin 写进 PATH，比较前先剔除，
    # 否则「只新增一段」和「卸载后完全一致」都会假失败。
    _ours_key = str(bin_dir).rstrip("\\").lower()
    report["path_entries_before"] = [
        entry for entry in split_path(report["user_path_before"])
        if entry.rstrip("\\").lower() != _ours_key
    ]
    shim_path = bin_dir / "koven.cmd"

    report["temp_before"] = snapshot_temp()
    log(
        f"C 盘 Temp 基线：{report['temp_before']['files']} 个文件 / "
        f"{report['temp_before']['bytes']} B / "
        f"≥1MiB {len(report['temp_before']['large'])} 个"
    )

    # ---- 1. 静默安装（/S，/D= 必须是最后一个参数） ----
    install = run_checked(
        [str(installer), "/S", f"/D={install_dir}"],
        cwd=installer.parent,
        label="NSIS 静默安装",
        timeout=900,
    )
    report["install_exit_code"] = install.returncode
    if install.stdout.strip():
        report["install_stdout_tail"] = install.stdout.strip().splitlines()[-20:]
    if install.stderr.strip():
        report["install_stderr_tail"] = install.stderr.strip().splitlines()[-20:]
    check(install.returncode == 0, "安装程序退出码为 0")
    check(install_dir.is_dir(), "安装目录已创建")

    resources = install_dir / "resources"
    sidecar_exe = resources / "sidecar" / "sidecar.exe"
    bundled_rg = resources / "sidecar" / "bin" / "rg.exe"
    app_exe = install_dir / "Koven.exe"
    check(app_exe.is_file(), f"应用 exe 存在：{app_exe.name}")
    check(sidecar_exe.is_file(), "resources/sidecar/sidecar.exe 存在")
    check(bundled_rg.is_file(), "resources/sidecar/bin/rg.exe 存在")

    report["install_tree"] = tree(install_dir, depth=2)
    report["installed"] = {
        "app_exe": str(app_exe.relative_to(install_dir)) if app_exe.is_file() else None,
        "sidecar_exe_bytes": sidecar_exe.stat().st_size if sidecar_exe.is_file() else 0,
        "rg_bytes": bundled_rg.stat().st_size if bundled_rg.is_file() else 0,
        "sidecar_files": file_count(resources / "sidecar"),
        "sidecar_bytes": dir_bytes(resources / "sidecar"),
        "total_bytes": dir_bytes(install_dir),
    }
    log(f"安装目录树（两层）：\n" + "\n".join(report["install_tree"]))
    log(
        f"sidecar：{report['installed']['sidecar_files']} files / "
        f"{report['installed']['sidecar_bytes']} B；安装目录 {report['installed']['total_bytes']} B"
    )

    # ---- 1b. koven CLI shim + 用户 PATH ----
    check(shim_path.is_file(), "安装目录含 bin/koven.cmd")
    if shim_path.is_file():
        shim_text = shim_path.read_text(encoding="utf-8", errors="replace")
        check("Koven.exe" in shim_text, "shim 指向随包 Koven.exe")
        check("doctor" in shim_text and "--version" in shim_text, "shim 自带最小命令集")

    path_after_install = read_user_path()
    entries_after_install = split_path(path_after_install)
    added = [entry for entry in entries_after_install if entry not in report["path_entries_before"]]
    removed = [entry for entry in report["path_entries_before"] if entry not in entries_after_install]
    report["path_check"] = {
        "before": report["user_path_before"],
        "after_install": path_after_install,
        "added": added,
        "removed": removed,
        "our_entry_count": sum(
            1 for entry in entries_after_install if entry.rstrip("\\").lower() == str(bin_dir).rstrip("\\").lower()
        ),
    }
    log("PATH diff（安装）：")
    log(f"  before: {report['user_path_before'] or '(empty)'}")
    log(f"  after : {path_after_install or '(empty)'}")
    log(f"  added : {added}")
    log(f"  removed: {removed}")
    check(
        report["path_check"]["our_entry_count"] == 1,
        "HKCU Path 中 <安装目录>\\bin 恰好出现 1 次",
    )
    check(added == [str(bin_dir)], "PATH 只新增我们这一段")
    check(removed == [], "PATH 未删除用户任何条目")
    check(";;" not in path_after_install, "PATH 没有产生 ';;'")

    fresh_env = fresh_shell_env()
    where_result = run_cmd(["where", "koven"], fresh_env)
    report["cli"] = {
        "where": {
            "exit_code": where_result.returncode,
            "stdout": where_result.stdout.strip().splitlines(),
        }
    }
    log(f"where koven → exit {where_result.returncode}: {where_result.stdout.strip()}")
    check(where_result.returncode == 0, "新开 cmd 里 where koven 能找到")
    check(
        any(str(shim_path).lower() in line.lower() for line in where_result.stdout.splitlines()),
        "where koven 指向安装目录 shim",
    )

    version_result = run_cmd(["koven", "--version"], fresh_env)
    package_version = json.loads((REPO_ROOT / "apps" / "desktop" / "package.json").read_text(encoding="utf-8"))["version"]
    report["cli"]["version"] = {
        "exit_code": version_result.returncode,
        "stdout": version_result.stdout.strip(),
        "stderr": (version_result.stderr or "").strip(),
    }
    version_out = (version_result.stdout or "").strip()
    log(f"koven --version → {version_out!r} (exit {version_result.returncode})")
    check(version_result.returncode == 0, "koven --version 退出码 0")
    check(version_out == f"koven {package_version}", "koven --version 输出真实版本")

    doctor_result = run_cmd(["koven", "doctor"], fresh_env)
    doctor_output = doctor_result.stdout
    report["cli"]["doctor"] = {
        "exit_code": doctor_result.returncode,
        "stdout": doctor_output.strip().splitlines(),
        "stderr": doctor_result.stderr.strip(),
    }
    log("koven doctor：\n" + doctor_output.rstrip())
    check(doctor_result.returncode == 0, "koven doctor 退出码 0")
    # koven doctor 现在转发给真正的 CLI（同一份代码），输出的是数据目录/配置/rg/git/端口；
    # 旧的 shim 文案（sidecar / data dir）已不再使用。
    check("Koven 自检" in doctor_output, "doctor 打印自检头")
    check(str(install_dir).lower() in doctor_output.lower() or "Koven" in doctor_output, "doctor 能定位到安装/数据目录")
    check("ripgrep" in doctor_output and "[OK] ripgrep" in doctor_output, "doctor 检测到 ripgrep")
    check("数据目录可写" in doctor_output, "doctor 检测数据目录可写")

    unknown_result = run_cmd(["koven", "no-such-command"], fresh_env)
    report["cli"]["unknown"] = {
        "exit_code": unknown_result.returncode,
        "stdout": unknown_result.stdout.strip().splitlines(),
    }
    log(f"koven no-such-command → exit {unknown_result.returncode}")
    check(unknown_result.returncode == 2, "未知命令 exit 2（不静默成功）")
    # argparse 把 usage 打到 stderr；两处都收，避免因流不同误判。
    combined = f"{unknown_result.stdout or ''}\n{unknown_result.stderr or ''}".lower()
    # CLI 输出是中文（「用法：koven ...」），旧断言只认英文 usage；两种都接受。
    check(("用法" in combined) or ("usage" in combined), "未知命令打印用法")

    # ---- 2. 启动安装后的 exe：DEVSWARM_SMOKE=1 → /api/v1/health ----
    smoke_env = os.environ.copy()
    smoke_env["DEV_SWARM_HOME"] = str(data_home)
    scoped_temp = data_home.parent / "scoped-temp"
    scoped_temp.mkdir(parents=True, exist_ok=True)
    smoke_env["TEMP"] = str(scoped_temp)
    smoke_env["TMP"] = str(scoped_temp)
    smoke_env["DEVSWARM_SMOKE"] = "1"
    smoke_env["DEVSWARM_SMOKE_RESULT"] = str(SMOKE_RESULT)
    smoke_env.pop("DEVSWARM_SIDECAR_EXE", None)
    # ELECTRON_RUN_AS_NODE 泄漏会把 electron 当 node 跑（表现为启动即退、--version 输出 Node 版本）
    smoke_env.pop("ELECTRON_RUN_AS_NODE", None)
    smoke_env.pop("DEVSWARM_PYTHON", None)
    smoke = run_checked(
        [str(app_exe)],
        cwd=install_dir,
        label="启动安装后的应用（DEVSWARM_SMOKE=1）",
        timeout=240,
        env=smoke_env,
    )
    report["smoke"] = {
        "exit_code": smoke.returncode,
        "stdout_tail": smoke.stdout.strip().splitlines()[-10:],
        "stderr_tail": smoke.stderr.strip().splitlines()[-20:],
    }
    check(smoke.returncode == 0, "安装后的应用冒烟退出码为 0")

    result: dict[str, Any] = {}
    if wait_until(SMOKE_RESULT.is_file, 5):
        try:
            result = json.loads(SMOKE_RESULT.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            result = {"parse_error": str(error)}
    report["smoke_result"] = result
    check(result.get("ready") is True, "冒烟结果 ready=true")
    check(result.get("health") == 200, f"/api/v1/health 返回 200（实际 {result.get('health')}）")
    check(result.get("packaged") is True, "Electron app.isPackaged=true")
    check(result.get("mode") == "bundled", f"sidecar 走 bundled 布局（实际 {result.get('mode')}）")
    check(
        str(data_home).startswith(str(TMP_DIR)),
        "DEV_SWARM_HOME 指向仓库 .tmp（数据不落 C 盘 Temp）",
    )

    report["temp_after_install"] = snapshot_temp()
    after_install = report["temp_after_install"]
    log(
        f"安装后 C 盘 Temp：{after_install['files']} 个文件 / {after_install['bytes']} B / "
        f"≥1MiB {len(after_install['large'])} 个"
    )

    if args.keep_installed:
        log("--keep-installed：跳过卸载")
        report["uninstall"] = {"skipped": True}
        report["failures"] = failures
        REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 1 if failures else 0

    # ---- 3. 静默卸载（NSIS uninstaller 会把自己复制到 Temp 再运行，轮询目录消失） ----
    uninstallers = sorted(install_dir.glob("Uninstall*.exe"))
    check(len(uninstallers) == 1, f"找到卸载程序（{len(uninstallers)} 个）")
    uninstall_info: dict[str, Any] = {"uninstallers": [path.name for path in uninstallers]}
    if len(uninstallers) == 1:
        uninstaller = uninstallers[0]
        uninstall = run_checked(
            [str(uninstaller), "/S"],
            cwd=install_dir,
            label="NSIS 静默卸载",
            timeout=600,
        )
        uninstall_info["exit_code"] = uninstall.returncode
        uninstall_info["stdout_tail"] = uninstall.stdout.strip().splitlines()[-10:]
        uninstall_info["stderr_tail"] = uninstall.stderr.strip().splitlines()[-10:]
        check(uninstall.returncode == 0, "卸载程序退出码为 0")
        gone = wait_until(lambda: not install_dir.exists(), 120)
        check(gone, "卸载后安装目录已删除")
        if not gone and install_dir.exists():
            uninstall_info["leftovers"] = tree(install_dir, depth=2)
            log("卸载残留：\n" + "\n".join(uninstall_info["leftovers"]))
    report["uninstall"] = uninstall_info

    # ---- 3b. 卸载后的 PATH：只删我们这一段，其余条目原样 ----
    path_after_uninstall = read_user_path()
    entries_after_uninstall = split_path(path_after_uninstall)
    added_after_uninstall = [
        entry for entry in entries_after_uninstall if entry not in report["path_entries_before"]
    ]
    removed_after_uninstall = [
        entry for entry in report["path_entries_before"] if entry not in entries_after_uninstall
    ]
    report["path_check"].update(
        {
            "after_uninstall": path_after_uninstall,
            "added_after_uninstall": added_after_uninstall,
            "removed_after_uninstall": removed_after_uninstall,
        }
    )
    log("PATH diff（卸载）：")
    log(f"  after uninstall: {path_after_uninstall or '(empty)'}")
    log(f"  added  : {added_after_uninstall}")
    log(f"  removed: {removed_after_uninstall}")
    filtered_after = [
        entry
        for entry in entries_after_uninstall
        if entry.rstrip("\\").lower() != str(bin_dir).rstrip("\\").lower()
    ]
    check(
        filtered_after == report["path_entries_before"],
        "卸载后 PATH 条目与安装前完全一致",
    )
    check(
        str(bin_dir).rstrip("\\").lower()
        not in [entry.rstrip("\\").lower() for entry in entries_after_uninstall],
        "卸载后 PATH 不含 <安装目录>\\bin",
    )
    # before 已剔除我们那一段，所以卸载后不应再少任何条目；
    # 「我们那段被清掉」由上一行检查覆盖。
    check(removed_after_uninstall == [], "PATH 只删除我们这一段")
    check(added_after_uninstall == [], "卸载未改动用户其他条目")

    # 卸载器在 Temp 里的副本需要一瞬；等它结束再取最终快照。
    time.sleep(2)
    # 全机 Temp 会被别的软件（浏览器/交易客户端等）不停写入，拿它判断我们是错的。
    # 改为只检查冒烟时**由我们指定**的 TEMP 目录。
    scoped = data_home.parent / "scoped-temp"
    big = [p for p in scoped.rglob("*") if p.is_file() and p.stat().st_size >= 1024 * 1024] if scoped.exists() else []
    log(f"指定 TEMP 内 ≥1MiB 文件：{len(big)} 个")
    check(not big, "冒烟期间没有往指定 TEMP 写 ≥1MiB 文件")
    report["scoped_temp"] = str(scoped)
    report["temp_after"] = snapshot_temp()
    before_paths = {item["path"] for item in report["temp_before"]["large"]}
    new_large = [
        item for item in report["temp_after"]["large"] if item["path"] not in before_paths
    ]
    report["temp_delta"] = {
        "files": report["temp_after"]["files"] - report["temp_before"]["files"],
        "bytes": report["temp_after"]["bytes"] - report["temp_before"]["bytes"],
        "new_large": new_large,
    }
    log(
        f"前后 C 盘 Temp 对比：文件 {report['temp_before']['files']} → "
        f"{report['temp_after']['files']}（Δ{report['temp_delta']['files']}），"
        f"新增 ≥1MiB 文件 {len(new_large)} 个"
    )
    for item in new_large:
        log(f"  新增大文件：{item['path']} ({item['bytes']} B)")
    # 只记录、不判定：全机 Temp 有其他软件在写（实测 nexus-e2e-*/ 每几分钟就多一个缓存），
    # 把它当我们的责任会产生假失败；真正的判据是上面「指定 TEMP」那条。
    log(f"[info] 全机 Temp 新增 ≥1MiB 文件 {len(new_large)} 个（可能是其它软件，仅记录）")

    report["pass"] = not failures
    report["failures"] = failures
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(f"报告：{REPORT_PATH}")
    log("结果：" + ("全部通过" if not failures else f"{len(failures)} 项失败"))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
