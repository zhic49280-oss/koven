"""``scripts/install.sh`` 的行为验收：uv 自管到 <home>、DryRun 零副作用。

真跑要用 Linux/macOS（本仓 CI 是 Windows）：这里只做两件事——
1. ``bash -n`` 语法检查（防止改坏脚本）；
2. ``--dry-run --home <tmp>`` 必须把「自己下载 uv 到 <home>/runtime/uv」写进计划，
   且不建任何目录、不出现 astral 安装脚本。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "install.sh"


def _bash() -> str:
    found = shutil.which("bash")
    if os.name == "nt" and found and Path(found).parent.name.lower() == "system32":
        git_bash = Path("C:/Program Files/Git/bin/bash.exe")
        if git_bash.is_file():
            return str(git_bash)
    if not found:
        pytest.skip("没有 bash：install.sh 只能在 POSIX shell 里验收")
    assert found is not None  # pytest.skip 已保证；给类型检查器看
    return found


def test_install_sh_syntax_ok() -> None:
    completed = subprocess.run(
        [_bash(), "-n", str(SCRIPT_PATH)], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_install_sh_dry_run_plans_uv_download_into_home(tmp_path: Path) -> None:
    """<home> 里没有 uv：计划是下载官方 tar.gz 到 <home>/runtime/uv（不跑 astral）。"""

    home = tmp_path / "koven-home"
    env = os.environ.copy()
    env.pop("UV_PYTHON_INSTALL_DIR", None)
    env.pop("UV_TOOL_DIR", None)
    env.pop("UV_TOOL_BIN_DIR", None)
    env.pop("UV_CACHE_DIR", None)

    completed = subprocess.run(
        [_bash(), str(SCRIPT_PATH), "--dry-run", "--home", home.as_posix()],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )
    output = completed.stdout + completed.stderr

    assert completed.returncode == 0, output
    assert "uv not installed" in output
    assert "github.com/astral-sh/uv/releases/latest/download/uv-" in output
    assert "tar.gz" in output
    assert (home / "runtime" / "uv").as_posix() in output.replace("\\", "/")
    # 不再借 astral 安装脚本（那会写 ~/.local/bin）。
    assert "astral.sh/uv/install" not in output
    assert not home.exists()


def test_install_sh_uses_lf_line_endings() -> None:
    """POSIX shells reject CRLF (`$'\r': command not found`); install.sh must stay LF-only."""

    raw = SCRIPT_PATH.read_bytes()
    assert b"\r\n" not in raw


def test_install_sh_extracts_clean_wheel_url_and_propagates_step_failure() -> None:
    """Compact GitHub JSON ending in `"}]` must yield clean URL, and failed commands propagate rc."""

    bash = _bash()
    script_posix = SCRIPT_PATH.as_posix()

    json_probe = subprocess.run(
        [
            bash,
            "-c",
            (
                'payload=\'{"assets":[{"name":"other.zip","browser_download_url":"https://x/other.zip"},'
                '{"name":"koven_agent-0.2.28-py3-none-any.whl","browser_download_url":"https://github.com/zhic49280-oss/koven/releases/download/v0.2.28/koven_agent-0.2.28-py3-none-any.whl"}]}\'\n'
                'printf "%s" "$payload" | tr "," "\\n" | grep "browser_download_url" | grep "koven_agent-" | head -n 1 '
                '| sed -n \'s/.*"browser_download_url"[[:space:]]*:[[:space:]]*"\\([^"]*\\)".*/\\1/p\''
            ),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert json_probe.returncode == 0, json_probe.stderr
    assert json_probe.stdout.strip() == (
        "https://github.com/zhic49280-oss/koven/releases/download/v0.2.28/koven_agent-0.2.28-py3-none-any.whl"
    )

    step_probe = subprocess.run(
        [
            bash,
            "-c",
            (
                f'set -euo pipefail; VERBOSE=0; show_cmd() {{ :; }}; '
                f'eval "$(sed -n \'/^run_step_cmd()/,/^}}/p\' "{script_posix}")"; '
                'rc=0; run_step_cmd false || rc=$?; exit "$rc"'
            ),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert step_probe.returncode != 0, "run_step_cmd masked non-zero exit status"


