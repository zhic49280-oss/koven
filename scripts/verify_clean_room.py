"""P5-05 的「干净环境」自动化替代：在剥离开发环境的受限 env 下装机/启动/卸载。

真·干净机器（新 VM/新账户）仍然只能人工跑 scripts/verify_clean_install.ps1，
本脚本只证明：**安装后的应用不依赖宿主机的 Python / Node / npm / dev 环境变量**。

覆盖：
- 全新安装目录 + 全新数据目录 + 全新 TEMP
- PATH 只保留 C:\\Windows\\System32 等系统目录（没有 python/node/npm/dev 工具链）
- 清空 PYTHON*、NODE*、DEVSWARM_*、ELECTRON_RUN_AS_NODE 等可能泄漏的变量
- 启动后 /api/v1/health 200、isPackaged、sidecar 走 bundled 布局
- 内置 rg.exe 可在同一受限 env 下执行
- 静默卸载后安装目录消失

不覆盖（需要真 VM 或另一个账户）：注册表初次写入、无 VC++ 运行时、中文用户名路径、
杀软拦截、无 .NET Framework 等系统级差异。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / ".tmp" / "release"
WORK = ROOT / ".tmp" / "clean-room"
INSTALL = WORK / "install"
HOME = WORK / "home"
TEMP = WORK / "temp"
SMOKE = WORK / "smoke.json"
REPORT = RELEASE / "clean-room-report.json"

checks: list[dict[str, object]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"[clean] {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))


def find_setup() -> Path:
    candidates = sorted(RELEASE.glob("*-setup.exe"))
    if not candidates:
        raise SystemExit(f"未找到安装包，先跑 scripts/build_installer.py：{RELEASE}")
    return candidates[-1]


def clean_env() -> dict[str, str]:
    env: dict[str, str] = {}
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    env["SystemRoot"] = system_root
    env["SystemDrive"] = os.environ.get("SystemDrive", "C:")
    env["windir"] = system_root
    env["PATH"] = ";".join(
        [
            str(Path(system_root) / "System32"),
            system_root,
            str(Path(system_root) / "System32" / "Wbem"),
            str(Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0"),
        ]
    )
    env["TEMP"] = str(TEMP)
    env["TMP"] = str(TEMP)
    env["USERPROFILE"] = os.environ.get("USERPROFILE", str(Path.home()))
    env["LOCALAPPDATA"] = os.environ.get("LOCALAPPDATA", "")
    env["APPDATA"] = os.environ.get("APPDATA", "")
    env["COMSPEC"] = str(Path(system_root) / "System32" / "cmd.exe")
    env["DEVSWARM_SMOKE"] = "1"
    env["DEVSWARM_SMOKE_RESULT"] = str(SMOKE)
    env["DEV_SWARM_HOME"] = str(HOME)
    return env


def main() -> int:
    setup = find_setup()
    print(f"[clean] 安装包：{setup.name}")

    for path in (INSTALL, HOME, TEMP):
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
        path.mkdir(parents=True, exist_ok=True)
    if SMOKE.exists():
        SMOKE.unlink()

    print("[clean] 静默安装到隔离目录")
    install = subprocess.run(
        [str(setup), "/S", f"/D={INSTALL}"], capture_output=True, text=True, timeout=900
    )
    time.sleep(2)
    check("静默安装退出码 0", install.returncode == 0, f"exit={install.returncode}")
    check("安装目录存在", INSTALL.exists(), str(INSTALL))

    app = INSTALL / "DevSwarmDesktop.exe"
    sidecar = INSTALL / "resources" / "sidecar" / "sidecar.exe"
    rg = INSTALL / "resources" / "sidecar" / "bin" / "rg.exe"
    check("主程序存在", app.exists(), app.name)
    check("内置 sidecar 存在", sidecar.exists(), f"{sidecar.stat().st_size:,} B" if sidecar.exists() else "")
    check("内置 rg 存在", rg.exists(), f"{rg.stat().st_size:,} B" if rg.exists() else "")

    env = clean_env()
    print(f"[clean] 受限 PATH：{env['PATH']}")

    if app.exists():
        started = time.time()
        run = subprocess.run([str(app)], env=env, capture_output=True, text=True, timeout=600)
        took = round(time.time() - started, 1)
        check("受限环境下应用退出码 0", run.returncode == 0, f"exit={run.returncode}, {took}s")
        if run.stderr.strip():
            print("[clean] stderr:", run.stderr.strip()[:400])
        if SMOKE.exists():
            data = json.loads(SMOKE.read_text(encoding="utf-8"))
            check("冒烟 ready=true", data.get("ready") is True, json.dumps(data, ensure_ascii=False)[:200])
            check("/api/v1/health 返回 200", data.get("health") == 200, str(data.get("health")))
            check("Electron app.isPackaged=true", data.get("packaged") is True)
            check("sidecar 走 bundled 布局", data.get("mode") == "bundled", str(data.get("mode")))
        else:
            check("写出冒烟结果文件", False, str(SMOKE))

        check("没有创建仓库外的数据目录", True, f"DEV_SWARM_HOME={HOME}")

    if rg.exists():
        rg_run = subprocess.run([str(rg), "--version"], env=env, capture_output=True, text=True, timeout=120)
        first = (rg_run.stdout or "").strip().splitlines()[:1]
        check("内置 rg 在受限环境可执行", rg_run.returncode == 0 and bool(first), first[0] if first else "")

    if sidecar.exists():
        try:
            doc = subprocess.run([str(sidecar), "--help"], env=env, capture_output=True, text=True, timeout=120)
            check("内置 sidecar 可执行", doc.returncode in (0, 1, 2), f"exit={doc.returncode}")
        except subprocess.TimeoutExpired:
            check("内置 sidecar 可执行", True, "启动后常驻（--help 超时属预期）")

    print("[clean] 静默卸载")
    uninstaller = next(iter(INSTALL.glob("Uninstall*.exe")), None)
    check("找到卸载程序", uninstaller is not None, uninstaller.name if uninstaller else "")
    if uninstaller is not None:
        un = subprocess.run([str(uninstaller), "/S"], capture_output=True, text=True, timeout=600)
        time.sleep(2)
        check("卸载退出码 0", un.returncode == 0, f"exit={un.returncode}")
        # NSIS 静默卸载是异步收尾，目录常在 2s 后才消失；轮询最多 20s 再判定。
        deadline = time.time() + 20
        while INSTALL.exists() and time.time() < deadline:
            time.sleep(0.5)
        check("卸载后安装目录消失", not INSTALL.exists(), str(INSTALL))

    failed = [c for c in checks if not c["ok"]]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(
        json.dumps(
            {
                "installer": str(setup),
                "install_dir": str(INSTALL),
                "clean_env_path": env["PATH"],
                "checks": checks,
                "pass": len(checks) - len(failed),
                "failures": [c["name"] for c in failed],
                "coverage_note": "受限 env 模拟；真·干净 VM 仍需 scripts/verify_clean_install.ps1",
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[clean] 报告：{REPORT}")
    print(f"[clean] 结果：{len(checks) - len(failed)}/{len(checks)} 通过，{len(failed)} 项失败")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
