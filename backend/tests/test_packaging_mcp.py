"""P5-03 打包层测试：精选 MCP 清单、内置 web-search server、Windows 批处理 shim。

三块都在验证「随包分发」的真实行为，而不是读一眼 JSON：

1. ``config/mcp_catalog.json`` 结构合法、四项必备条目齐全，且与后端 UI 精选目录
   （``dev_swarm.integrations.mcp_catalog.CATALOG``）同 id 的条目 command/args 一致
   ——两份清单不允许悄悄漂移；
2. 内置 ``web-search`` stdio server 真起子进程 ``initialize + tools/list``，工具集必须
   是 ``web_search`` / ``fetch_url``；
3. Windows 上 ``npx``/``pnpm`` 这类 ``.cmd`` shim 不能直接 ``CreateProcess``：
   ``spawn_argv`` 必须包 ``cmd.exe /d /c``，并用真实 ``.cmd`` 拉起 fixture server 证明
   握手成功（这就是精选目录 playwright 条目能连上的前提）。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from dev_swarm.integrations import mcp_catalog
from dev_swarm.integrations.mcp_client import (
    MCPClient,
    list_tools_via_subprocess,
    spawn_argv,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = REPO_ROOT / "config" / "mcp_catalog.json"
FIXTURE_SERVER = Path(__file__).resolve().parent / "fixtures" / "echo_mcp_server.py"
REQUIRED_IDS = {"playwright", "windows-computer-use", "python-mcp", "web-search"}
REQUIRED_FIELDS = {"name", "description", "command", "args", "env_required", "verified_at"}


def _load() -> list[dict[str, object]]:
    data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    entries = data["entries"]
    assert isinstance(entries, list)
    return entries


def test_catalog_file_has_required_entries_and_fields() -> None:
    entries = _load()
    by_id = {str(entry["id"]): entry for entry in entries}
    assert REQUIRED_IDS <= set(by_id), f"缺少条目：{REQUIRED_IDS - set(by_id)}"
    for entry in entries:
        assert REQUIRED_FIELDS <= set(entry), f"{entry.get('id')} 缺字段"
        assert isinstance(entry["args"], list) and entry["args"]
        assert isinstance(entry["env_required"], list)


def test_catalog_file_matches_backend_curated_entries() -> None:
    """同 id 条目的 command/args 必须与 UI 精选目录一致（防两份清单漂移）。"""
    backend = {entry.id: entry for entry in mcp_catalog.CATALOG}
    for entry in _load():
        entry_id = str(entry["id"])
        if entry_id not in backend:
            # web-search 是 P5-03 随包内置项，UI 目录尚未暴露；出现即要求严格一致。
            assert entry_id == "web-search", f"{entry_id} 不在后端精选目录里"
            continue
        curated = backend[entry_id]
        assert entry["command"] == curated.command, entry_id
        assert list(entry["args"]) == list(curated.args), entry_id


@pytest.mark.parametrize("entry_id", ["python-mcp", "web-search"])
def test_builtin_mcp_entries_really_start(entry_id: str) -> None:
    """内置条目真起子进程握手：不 mock，工具列表必须非空。"""
    entry = next(item for item in _load() if item["id"] == entry_id)
    env = {"PYTHONPATH": str(REPO_ROOT / "backend"), "PYTHONUTF8": "1"}
    tools = list_tools_via_subprocess(
        sys.executable,
        list(entry["args"]),
        env=env,
        timeout_s=30,
        name=entry_id,
    )
    names = {str(tool.get("name") or "") for tool in tools}
    if entry_id == "web-search":
        assert {"web_search", "fetch_url"} <= names
    else:
        assert {"echo", "add", "server_info"} <= names


def test_spawn_argv_leaves_real_executables_untouched() -> None:
    if os.name != "nt":
        pytest.skip("仅 Windows 需要 shim 包装")
    argv = spawn_argv(sys.executable, ["-c", "print(1)"])
    assert argv == [sys.executable, "-c", "print(1)"]


def test_spawn_argv_wraps_cmd_shim(tmp_path: Path) -> None:
    if os.name != "nt":
        pytest.skip("仅 Windows 需要 shim 包装")
    shim = tmp_path / "fake-tool.cmd"
    shim.write_text("@echo off\r\n", encoding="utf-8")
    argv = spawn_argv(str(shim), ["a b", "c"])
    assert argv[:3] == [os.environ.get("COMSPEC") or "cmd.exe", "/d", "/c"]
    assert argv[3] == str(shim)
    assert argv[4:] == ["a b", "c"]


def test_cmd_shim_can_complete_mcp_handshake(tmp_path: Path) -> None:
    """真实 ``.cmd`` 启动 MCP server：不修 spawn_argv 时这里必然 WinError 2。"""
    if os.name != "nt":
        pytest.skip("仅 Windows 需要 shim 包装")
    shim = tmp_path / "echo-mcp.cmd"
    shim.write_text(
        f'@"{sys.executable}" "{FIXTURE_SERVER}" %*\r\n', encoding="utf-8"
    )
    with MCPClient("cmd-shim", str(shim), [], timeout_s=30) as client:
        names = {str(tool.get("name") or "") for tool in client.tools_list()}
    assert {"echo", "add"} <= names
