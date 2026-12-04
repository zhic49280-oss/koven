"""自带运行时工具链测试：子进程环境隔离 + 冻结后内置 MCP 启动路径。

这三条对应三个真实踩过的坑：
1. 用户机器上装过别的 Python → `PYTHONPATH` 串进来；
2. 冻结后 `sys.executable` 是 sidecar.exe，`-m module` 直接失败；
3. 打包后还去 PATH 上找 `python`，干净机器必然找不到。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from dev_swarm import mcp_launcher
from dev_swarm.integrations import mcp_catalog
from dev_swarm.storage import toolchain



def test_child_env_prefers_sidecar_interpreter(monkeypatch) -> None:
    """裸 `python` 必须优先解析到跑 sidecar 的解释器，而不是宿主机任意 python。

    实测：verifier 白纸复跑 `python -m pytest -q` 落到 Hermes venv，
    报 `No module named pytest`，把已通过的卡打回 develop。
    """
    import sys
    from pathlib import Path as _Path

    from dev_swarm.storage.toolchain import child_env

    env = child_env()
    parts = env["PATH"].split(";")
    exe_dir = _Path(sys.executable).resolve().parent
    # 必须在继承 PATH 之前出现（随包运行时若存在则排它前面，合法）
    assert _Path(parts[0]).resolve() == exe_dir or str(exe_dir) in parts[:3]

def test_child_env_strips_python_paths(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "C:/evil/path")
    monkeypatch.setenv("PYTHONHOME", "C:/evil/home")
    env = toolchain.child_env()
    assert "PYTHONPATH" not in env
    assert "PYTHONHOME" not in env
    assert env["PYTHONNOUSERSITE"] == "1"


def test_child_env_forces_managed_uv_dirs_into_home(monkeypatch, tmp_path):
    """uv 四条路径必须强制指向数据根，继承来的用户级 UV_TOOL_DIR 一律覆盖。"""

    home = tmp_path / "koven-home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(home))
    monkeypatch.setenv("UV_TOOL_DIR", "C:/Users/someone/AppData/Roaming/uv/tools")
    monkeypatch.setenv("UV_PYTHON_INSTALL_DIR", "C:/Users/someone/AppData/Roaming/uv/python")
    monkeypatch.setenv("UV_TOOL_BIN_DIR", "C:/Users/someone/.local/bin")

    env = toolchain.child_env()

    assert env["UV_TOOL_DIR"] == str(home / "runtime" / "uv-tools")
    assert env["UV_PYTHON_INSTALL_DIR"] == str(home / "runtime" / "python")
    assert env["UV_TOOL_BIN_DIR"] == str(home / "bin")
    assert env["UV_CACHE_DIR"] == str(home / "cache" / "uv")


def test_resolve_uv_prefers_home_binary(monkeypatch, tmp_path):
    """`resolve_uv` 先看 <home>/runtime/uv，找不到才退 PATH。"""

    home = tmp_path / "koven-home"
    local = home / "runtime" / "uv" / toolchain.uv_exe_name()
    local.parent.mkdir(parents=True)
    local.write_bytes(b"fake uv")
    monkeypatch.setattr(toolchain.shutil, "which", lambda name: "C:/fake/uv.exe" if name == "uv" else None)

    assert toolchain.resolve_uv(home) == str(local)
    assert toolchain.resolve_uv(tmp_path / "nothing") == "C:/fake/uv.exe"


def test_child_env_prepends_bundled_runtime(monkeypatch, tmp_path):
    python_dir = tmp_path / "runtime" / "python"
    node_dir = tmp_path / "runtime" / "node"
    python_dir.mkdir(parents=True)
    node_dir.mkdir(parents=True)
    monkeypatch.setattr(toolchain, "_resources_dir", lambda: tmp_path)
    monkeypatch.setenv("PATH", "C:/Windows/System32")

    env = toolchain.child_env()
    parts = env["PATH"].split(";")
    assert parts[0] == str(python_dir)
    assert str(node_dir) in parts
    assert parts[-1] == "C:/Windows/System32"  # 原有 PATH 保留在末尾
    assert env["npm_config_cache"].endswith("npm")


def test_frozen_without_runtime_does_not_return_sidecar(monkeypatch):
    monkeypatch.setattr(toolchain, "is_frozen", lambda: True)
    monkeypatch.setattr(toolchain, "_resources_dir", lambda: None)
    monkeypatch.setattr(sys, "executable", "C:/app/sidecar.exe")
    assert toolchain.resolve_python() == ""


def test_materialize_dev_uses_interpreter(monkeypatch):
    monkeypatch.setattr(mcp_catalog.sys, "executable", sys.executable)
    entry = next(e for e in mcp_catalog.CATALOG if e.command == mcp_catalog.PYTHON_SENTINEL)
    command, args = mcp_catalog.materialize(entry)
    assert command == sys.executable
    assert "-m" in args


def test_materialize_frozen_uses_mcp_subcommand(monkeypatch):
    monkeypatch.setattr(toolchain, "is_frozen", lambda: True)
    monkeypatch.setattr(sys, "executable", "C:/app/resources/sidecar.exe")
    entry = next(e for e in mcp_catalog.CATALOG if e.command == mcp_catalog.PYTHON_SENTINEL)
    command, args = mcp_catalog.materialize(entry)
    assert command == "C:/app/resources/sidecar.exe"
    assert args[:2] == ["--mcp", entry.id]


def test_runtime_status_reports_unavailable_without_python(monkeypatch):
    monkeypatch.setattr(toolchain, "is_frozen", lambda: True)
    entry = next(e for e in mcp_catalog.CATALOG if e.command == mcp_catalog.PYTHON_SENTINEL)
    status = mcp_catalog.runtime_status(entry)
    assert status["available"] is True  # 冻结时靠 --mcp 子命令，永远可用
    assert status["path"] == "bundled"


def test_mcp_launcher_rejects_unknown_id(capsys):
    assert mcp_launcher.main(["nope"]) == 2
    assert "未知的内置 MCP" in capsys.readouterr().err


def test_mcp_launcher_lists_ids_when_missing(capsys):
    assert mcp_launcher.main([]) == 2
    assert "python-mcp" in capsys.readouterr().err
