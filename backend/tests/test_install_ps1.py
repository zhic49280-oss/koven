"""``scripts/install.ps1`` 的行为验收：DryRun 计划、版本门、失败提示、幂等跳过。

这些测试真起 PowerShell 跑脚本（Windows CI 必过；没有 PowerShell 的环境 skip），
但**不联网、不装依赖**：DryRun 只探测；幂等用例用 PATH 上的假 pipx / 假 koven 观察调用。

覆盖：

1. ``-DryRun -WheelPath <本地 wheel>``：打印真实 pipx 命令与 ``koven setup --home``，且不建目录；
2. ``-Python`` 指向 3.10：第一步拒绝，退出码 1，并给可复制的手动命令；
3. ``-WheelPath`` 不存在：退出码 2（参数错误，不是安装失败）；
4. ``-Source git``：计划里是 git+ssh 子目录来源，不回退别的地址；
5. 已装同版本：跳过 pipx install，仍把 -Home 透传给 koven setup（幂等）。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "install.ps1"
GIT_SOURCE = "git+ssh://git@github.com/zhic49280-oss/koven.git@main#subdirectory=backend"


def _powershell() -> str:
    """找 PowerShell（Windows 自带 powershell.exe；有 pwsh 也行）。"""

    for name in ("powershell", "pwsh"):
        found = shutil.which(name)
        if found:
            return found
    pytest.skip("没有 PowerShell：install.ps1 只能在 Windows 上验收")
    raise AssertionError("unreachable：pytest.skip 不会返回")


def _run(args: list[str], *, env: dict[str, str] | None = None, timeout: int = 180) -> tuple[int, str]:
    """跑 install.ps1，按 UTF-8 解码（脚本自己会把 Console 输出设成 UTF-8）。"""

    if not SCRIPT_PATH.is_file():
        pytest.fail(f"缺少 {SCRIPT_PATH}")
    completed = subprocess.run(
        [
            _powershell(),
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(SCRIPT_PATH),
            *args,
        ],
        capture_output=True,
        timeout=timeout,
        env=env,
        cwd=str(REPO_ROOT),
    )
    output = completed.stdout.decode("utf-8", "replace") + completed.stderr.decode("utf-8", "replace")
    return completed.returncode, output


@pytest.fixture()
def fake_wheel(tmp_path: Path) -> Path:
    """DryRun 只校验「文件存在 + .whl 后缀 + 文件名里的版本」，不读内容。"""

    wheel = tmp_path / "dev_swarm_backend-0.1.0-py3-none-any.whl"
    wheel.write_bytes(b"")
    return wheel


def test_dry_run_with_local_wheel_prints_plan(tmp_path: Path, fake_wheel: Path) -> None:
    home = tmp_path / "koven-home"
    code, output = _run(
        [
            "-DryRun",
            "-Python",
            sys.executable,
            "-WheelPath",
            str(fake_wheel),
            "-Home",
            str(home),
            "-NoDesktop",
        ]
    )

    assert code == 0, output
    assert "来源：本地 wheel" in output
    assert "0.1.0" in output
    # 计划里必须有真实可执行的命令；已装同版本时脚本会打印跳过，也说明幂等生效。
    assert ("pipx install --python" in output) or ("跳过安装" in output)
    assert "koven setup" in output
    assert "--home" in output and str(home) in output
    # DryRun 不允许有副作用。
    assert not home.exists()


def test_python_310_is_rejected_with_manual_commands(tmp_path: Path) -> None:
    shim = tmp_path / "python.bat"
    # 假解释器：版本行 + exe 路径行，够 Get-PythonProbe 解析即可（不执行 Python 代码）。
    shim.write_text(
        "@echo off\r\necho 3.10.6\r\necho C:\\fake\\Python310\\python.exe\r\n",
        encoding="ascii",
    )

    code, output = _run(["-DryRun", "-Python", str(shim)])

    assert code == 1, output
    assert "3.10.6" in output
    assert "需要 3.11" in output
    assert "winget install" in output
    assert "pipx" in output


def test_missing_wheel_path_exits_2(tmp_path: Path) -> None:
    code, output = _run(
        ["-DryRun", "-Python", sys.executable, "-WheelPath", str(tmp_path / "nope.whl")]
    )

    assert code == 2, output
    assert "-WheelPath 不存在" in output


def test_git_source_plan_uses_subdirectory_url() -> None:
    code, output = _run(["-DryRun", "-Python", sys.executable, "-Source", "git"])

    assert code == 0, output
    assert GIT_SOURCE in output
    assert "来源：git 源码" in output
    # -Source git 不应再提「从 GitHub Release 取 wheel」。
    assert "从 GitHub Release 取 wheel" not in output


def test_installed_same_version_skips_install_and_passes_home(tmp_path: Path) -> None:
    """已装 0.1.0 + 本地 0.1.0 wheel：不跑 pipx install，但 koven setup 要带 -Home。"""

    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    pipx_log = tmp_path / "pipx.log"
    koven_log = tmp_path / "koven.log"
    pipx_list = tmp_path / "pipx-list.json"
    pipx_list.write_text(
        json.dumps(
            {
                "pipx_spec_version": "0.1",
                "venvs": {
                    "dev-swarm-backend": {
                        "main_package": {"package_version": "0.1.0"},
                        "metadata": {"main_package": {"apps": ["koven"]}},
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    (shim_dir / "pipx.bat").write_text(
        "@echo off\r\n"
        'if "%~1"=="--version" (\r\n'
        "  echo 1.19.2\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        'if "%~1"=="list" (\r\n'
        '  type "%FAKE_PIPX_LIST%"\r\n'
        "  exit /b 0\r\n"
        ")\r\n"
        'if "%~1"=="environment" (\r\n'
        '  echo %FAKE_PIPX_BIN%\r\n'
        "  exit /b 0\r\n"
        ")\r\n"
        'echo %*>>"%FAKE_PIPX_LOG%"\r\n'
        "exit /b 0\r\n",
        encoding="ascii",
    )
    (shim_dir / "koven.bat").write_text(
        "@echo off\r\n"
        'echo %*>>"%FAKE_KOVEN_LOG%"\r\n'
        'if "%~1"=="--version" (\r\n'
        "  echo koven 0.1.0\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "exit /b 0\r\n",
        encoding="ascii",
    )

    env = os.environ.copy()
    env["PATH"] = str(shim_dir) + os.pathsep + env.get("PATH", "")
    env["FAKE_PIPX_BIN"] = str(shim_dir)
    env["FAKE_PIPX_LIST"] = str(pipx_list)
    env["FAKE_PIPX_LOG"] = str(pipx_log)
    env["FAKE_KOVEN_LOG"] = str(koven_log)

    home = tmp_path / "koven-home"
    wheel = tmp_path / "dev_swarm_backend-0.1.0-py3-none-any.whl"
    wheel.write_bytes(b"")

    code, output = _run(
        ["-Python", sys.executable, "-WheelPath", str(wheel), "-Home", str(home), "-NoDesktop"],
        env=env,
    )

    assert code == 0, output
    assert "跳过安装" in output
    assert "koven --version" in output

    pipx_calls = pipx_log.read_text(encoding="utf-8", errors="replace") if pipx_log.exists() else ""
    assert "install" not in pipx_calls, f"不该再跑 pipx install，实际调用：{pipx_calls}"

    koven_calls = koven_log.read_text(encoding="utf-8", errors="replace")
    assert "setup" in koven_calls
    assert str(home) in koven_calls
    assert "--no-desktop" in koven_calls
