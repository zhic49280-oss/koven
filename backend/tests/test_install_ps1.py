"""``scripts/install.ps1`` 的行为验收：uv-first 计划、参数错误退出码、真装调用。

这些测试真起 PowerShell 跑脚本（Windows CI 必过；没有 PowerShell 的环境 skip），
但**不联网、不装依赖**：DryRun 只探测；实装用例把假 ``uv`` / 假 ``koven`` 放进 PATH，
观察脚本到底调了什么命令。断言只盯「uv 自带 Python」这条主链路：

1. ``-DryRun -WheelPath <本地 wheel>``：计划里有 ``python install 3.12``、
   ``tool install --python ... --from ...``、``koven setup --home``，且不建目录、不提 pipx；
2. ``-WheelPath`` 不存在 / 不是 .whl / ``-Source`` 非法 / ``-Python 3.14``：退出码 2；
3. 真装：``uv tool install`` 带上 uv 托管解释器与 ``--from``，``koven setup`` 收到 --home；
4. 已装同版本：跳过 ``uv tool install``，仍把 --home 透传给 koven setup（幂等）。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "install.ps1"
FAKE_PYTHON = r"C:\fake\uv-python\python.exe"

#: 假 uv 的内容：记录调用；`tool dir --bin` 回 FAKE_UV_BIN；`python find` 回 FAKE_UV_PY。
#: 它是一个 .cmd，放进 <home>\runtime/uv\uv.cmd —— 安装器只认这个目录里的 uv。
FAKE_UV_BAT = (
    "@echo off\r\n"
    'if "%~1"=="--version" (\r\n'
    "  echo uv 0.9.0\r\n"
    "  exit /b 0\r\n"
    ")\r\n"
    'if "%~1"=="python" (\r\n'
    '  if "%~2"=="find" (\r\n'
    '    if "%FAKE_UV_NO_PYTHON%"=="1" exit /b 2\r\n'
    "    echo %FAKE_UV_PY%\r\n"
    "    exit /b 0\r\n"
    "  )\r\n"
    '  if "%~2"=="install" (\r\n'
    "    echo Downloading cpython-3.12.13-windows-x86_64-none\r\n"
    "    if not exist \"%UV_PYTHON_INSTALL_DIR%\\cpython-3.12.13-windows-x86_64-none\" mkdir \"%UV_PYTHON_INSTALL_DIR%\\cpython-3.12.13-windows-x86_64-none\"\r\n"
    "    echo fake> \"%UV_PYTHON_INSTALL_DIR%\\cpython-3.12.13-windows-x86_64-none\\python.exe\"\r\n"
    "    echo Installed Python 3.12.13\r\n"
    "    exit /b 0\r\n"
    "  )\r\n"
    ")\r\n"
    'if "%~1"=="tool" (\r\n'
    '  if "%~2"=="list" (\r\n'
    '    if exist "%FAKE_UV_LIST%" type "%FAKE_UV_LIST%"\r\n'
    "    exit /b 0\r\n"
    "  )\r\n"
    '  if "%~2"=="dir" (\r\n'
    "    echo %FAKE_UV_BIN%\r\n"
    "    exit /b 0\r\n"
    "  )\r\n"
    '  if "%~2"=="install" (\r\n'
    '    echo %*>>"%FAKE_UV_LOG%"\r\n'
    "    echo ENV=%UV_PYTHON_INSTALL_DIR%^|%UV_TOOL_DIR%^|%UV_TOOL_BIN_DIR%^|%UV_CACHE_DIR%>>\"%FAKE_UV_LOG%\"\r\n"
    "    exit /b 0\r\n"
    "  )\r\n"
    ")\r\n"
    'echo %*>>"%FAKE_UV_LOG%"\r\n'
    "exit /b 0\r\n"
)

FAKE_KOVEN_BAT = (
    "@echo off\r\n"
    'echo %*>>"%FAKE_KOVEN_LOG%"\r\n'
    'if "%~1"=="--version" (\r\n'
    "  echo koven 0.1.0\r\n"
    "  exit /b 0\r\n"
    ")\r\n"
    "exit /b 0\r\n"
)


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

    wheel = tmp_path / "koven_agent-0.1.0-py3-none-any.whl"
    wheel.write_bytes(b"")
    return wheel


@pytest.fixture()
def fake_uv_home(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """把假 uv / 假 koven 装进 **<home>**（runtime/uv、bin），PATH 里什么都不放。

    ``FAKE_UV_NO_PYTHON=1`` 让 ``uv python find`` 失败，用来验证 DryRun 会打印
    ``python install --no-bin 3.12`` 计划（真机上 3.12 装过时不会打印）。
    """

    home = tmp_path / "koven-home"
    uv_dir = home / "runtime" / "uv"
    uv_dir.mkdir(parents=True)
    (uv_dir / "uv.cmd").write_text(FAKE_UV_BAT, encoding="ascii")
    bin_dir = home / "bin"
    bin_dir.mkdir()
    (bin_dir / "koven.cmd").write_text(FAKE_KOVEN_BAT, encoding="ascii")

    uv_log = tmp_path / "uv.log"
    koven_log = tmp_path / "koven.log"
    uv_list = tmp_path / "uv-list.txt"
    uv_list.write_text("", encoding="utf-8")

    env = os.environ.copy()
    env["FAKE_UV_PY"] = FAKE_PYTHON
    env["FAKE_UV_BIN"] = str(bin_dir)
    env["FAKE_UV_LIST"] = str(uv_list)
    env["FAKE_UV_LOG"] = str(uv_log)
    env["FAKE_KOVEN_LOG"] = str(koven_log)
    env["FAKE_UV_NO_PYTHON"] = "0"
    # HKCU PATH 绝不能被测到真写：脚本认这个开关直接跳过。
    env["KOVEN_SKIP_USER_PATH"] = "1"
    return home, env


def _clean_path_env(env: dict[str, str]) -> dict[str, str]:
    """PATH 只剩 System32（没有 uv / python / node），模拟干净用户机器。"""

    system_root = env.get("SystemRoot") or r"C:\Windows"
    stripped = dict(env)
    stripped["PATH"] = system_root + r"\System32"
    return stripped


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def test_dry_run_with_local_wheel_prints_uv_plan(
    tmp_path: Path, fake_wheel: Path, fake_uv_home: tuple[Path, dict[str, str]]
) -> None:
    home, env = fake_uv_home
    env["FAKE_UV_NO_PYTHON"] = "1"

    code, output = _run(
        ["-DryRun", "-WheelPath", str(fake_wheel), "-Home", str(home), "-NoDesktop"],
        env=_clean_path_env(env),
    )

    assert code == 0, output
    assert "source: local wheel" in output
    assert "0.1.0" in output
    # uv 自带 Python：DryRun 必须把下载与安装命令都写出来。
    assert "python install --no-bin 3.12" in output
    assert "tool install --python" in output
    assert "--from" in output
    assert "koven-agent" in output
    assert "koven setup" in output
    assert "--home" in output and str(home) in output
    # 不再依赖 pipx / 系统 Python。
    assert "pipx" not in output.lower()
    # 不调 winget / astral 安装脚本（它们都会写用户级目录）。
    assert "winget install" not in output.lower()
    assert "astral.sh" not in output.lower()


def test_dry_run_without_home_uv_plans_self_download(
    tmp_path: Path, fake_wheel: Path
) -> None:
    """<home> 里没有 uv（PATH 里也没有）：计划必须是「自己下载到 runtime/uv」。"""

    home = tmp_path / "fresh-home"
    code, output = _run(
        ["-DryRun", "-WheelPath", str(fake_wheel), "-Home", str(home), "-NoDesktop"],
        env=_clean_path_env(os.environ.copy()),
    )

    assert code == 0, output
    assert "uv not installed" in output
    assert "uv-x86_64-pc-windows-msvc.zip" in output
    assert str(home / "runtime" / "uv") in output
    assert "winget install" not in output.lower()
    assert "astral.sh" not in output.lower()
    assert not home.exists()  # DryRun 零副作用


def test_missing_wheel_path_exits_2(tmp_path: Path) -> None:
    code, output = _run(["-DryRun", "-WheelPath", str(tmp_path / "nope.whl")])

    assert code == 2, output
    assert "-WheelPath not found" in output


def test_non_wheel_path_exits_2(tmp_path: Path) -> None:
    bad = tmp_path / "not-a-wheel.zip"
    bad.write_bytes(b"")

    code, output = _run(["-DryRun", "-WheelPath", str(bad)])

    assert code == 2, output
    assert "-WheelPath must be .whl" in output


def test_bad_source_exits_2() -> None:
    code, output = _run(["-DryRun", "-Source", "pipx"])

    assert code == 2, output
    assert "-Source must be" in output


def test_python_314_is_rejected_exit_2() -> None:
    code, output = _run(["-DryRun", "-Python", "3.14"])

    assert code == 2, output
    assert "3.11–3.13" in output


def test_install_calls_uv_tool_with_managed_python_and_setup(
    tmp_path: Path, fake_wheel: Path, fake_uv_home: tuple[Path, dict[str, str]]
) -> None:
    """真装（PATH 只剩 System32）：uv tool install 用 uv 解释器 + 全套 home 环境。"""

    home, env = fake_uv_home

    code, output = _run(
        ["-WheelPath", str(fake_wheel), "-Home", str(home), "-NoDesktop"],
        env=_clean_path_env(env),
    )

    assert code == 0, output
    assert "koven-agent" in output
    assert "koven --version" in output

    uv_calls = _read(Path(env["FAKE_UV_LOG"]))
    assert "tool install" in uv_calls, f"没调用 uv tool install：{uv_calls}"
    managed_python = (
        home / "runtime" / "python" / "cpython-3.12.13-windows-x86_64-none" / "python.exe"
    )
    assert str(managed_python) in uv_calls, f"--python 不是 <home> 里的解释器：{uv_calls}"
    assert "--from" in uv_calls and str(fake_wheel) in uv_calls, f"来源没走 --from：{uv_calls}"
    assert "koven-agent" in uv_calls
    # 四条 uv 变量全部指向 <home>（一个都不许写回用户级目录）。
    for expected in (
        home / "runtime" / "python",
        home / "runtime" / "uv-tools",
        home / "bin",
        home / "cache" / "uv",
    ):
        assert str(expected) in uv_calls, f"{expected} 不在 uv 环境里：{uv_calls}"

    koven_calls = _read(Path(env["FAKE_KOVEN_LOG"]))
    assert "setup" in koven_calls
    assert str(home) in koven_calls
    assert "--no-desktop" in koven_calls


def test_installed_same_version_skips_tool_install(
    tmp_path: Path, fake_wheel: Path, fake_uv_home: tuple[Path, dict[str, str]]
) -> None:
    """已装 0.1.0 + 本地 0.1.0 wheel：不跑 uv tool install，但 setup 要带 -Home。"""

    home, env = fake_uv_home
    Path(env["FAKE_UV_LIST"]).write_text("koven-agent v0.1.0\n- koven\n", encoding="utf-8")

    code, output = _run(
        ["-WheelPath", str(fake_wheel), "-Home", str(home), "-NoDesktop"],
        env=_clean_path_env(env),
    )

    assert code == 0, output
    assert "skipped" in output

    uv_calls = _read(Path(env["FAKE_UV_LOG"]))
    assert "tool install" not in uv_calls, f"不该再跑 uv tool install，实际调用：{uv_calls}"

    koven_calls = _read(Path(env["FAKE_KOVEN_LOG"]))
    assert "setup" in koven_calls
    assert str(home) in koven_calls
    assert "--no-desktop" in koven_calls


def test_finish_output_keeps_only_status_and_next_steps(
    tmp_path: Path, fake_wheel: Path, fake_uv_home: tuple[Path, dict[str, str]]
) -> None:
    """安装完成的收尾只留状态与下一步命令，不再有开发者旁白与工具链路径清单。"""

    home, env = fake_uv_home

    code, output = _run(
        ["-WheelPath", str(fake_wheel), "-Home", str(home), "-NoDesktop"],
        env=_clean_path_env(env),
    )

    assert code == 0, output
    assert "ready" in output
    tail = output[output.index("✓ Koven") :]
    assert "  koven serve" in tail
    assert "koven update" in tail
    # Toolchain details appear only when -Verbose is set.
    assert "Toolchain (" not in tail, tail
    assert "CLI 由自管 uv 托管" not in output


def test_verbose_finish_lists_toolchain_paths(
    tmp_path: Path, fake_wheel: Path, fake_uv_home: tuple[Path, dict[str, str]]
) -> None:
    """-Verbose 才打印工具链四条路径（面向排障，不是默认输出）。"""

    home, env = fake_uv_home

    code, output = _run(
        ["-WheelPath", str(fake_wheel), "-Home", str(home), "-NoDesktop", "-Verbose"],
        env=_clean_path_env(env),
    )

    assert code == 0, output
    assert "Toolchain (" in output
    assert str(home / "runtime" / "python") in output
    assert str(home / "bin") in output
