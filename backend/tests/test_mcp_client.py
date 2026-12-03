"""P4-01 行为测试：stdio MCP 客户端、精选目录一键安装与高风险二次确认。

全部用**真子进程**跑 ``tests/fixtures/echo_mcp_server.py``（或内置
``dev_swarm.integrations.builtin_mcp.demo_server``），不 mock JSON-RPC：

1. ``initialize`` → ``tools/list``（分页 + schema）→ ``tools/call`` 全链路；
2. ``tools/list`` 结果被客户端缓存（server 端计数器不增长）；
3. 超时返回结构化 ``MCP_TIMEOUT``，并把连接标记为不可复用；
4. 超时/异常退出后子进程 pid 真实消失（无僵尸），``close`` 幂等；
5. env 明文只进保险库，``mcp_servers.json`` 里只有 ``cred:mcp:...`` 引用；
6. high risk 未 ``confirm`` → **403 MCP_CONFIRM_REQUIRED**，且不 spawn、不落盘；
7. 精选目录一键安装：先真连再写配置，安装后可列出、可作为 test 端点复用。

所有磁盘写入只发生在仓库内 ``.tmp/``（``DEV_SWARM_HOME`` 注入），teardown 全删。
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from dev_swarm.api import mcp as api_mcp
from dev_swarm.api.app import create_app
from dev_swarm.integrations import mcp_catalog
from dev_swarm.integrations.mcp_client import (
    MCPClient,
    MCPConfirmRequired,
    MCPProtocolError,
    MCPTimeoutError,
    MCPToolError,
    delete_server,
    get_server,
    load_servers,
    public_record,
    resolve_env,
    upsert_server,
)
from dev_swarm.providers.vault import MemoryVault
from dev_swarm.runtime import handshake

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp"
HOME = TMP_ROOT / "mcp-home"
FIXTURE_SERVER = Path(__file__).resolve().parent / "fixtures" / "echo_mcp_server.py"

TOKEN = "p401" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
MCP_API = "/api/v1/mcp"


# ---------------------------------------------------------------------------
# 工具与 fixtures
# ---------------------------------------------------------------------------


def _rmtree(path: Path) -> None:
    def _onerror(func, target, _exc):  # noqa: ANN001 - shutil 回调签名
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


def _pid_alive(pid: int) -> bool:
    """真实探测进程是否还活着（Windows 用 ``STILL_ACTIVE``，POSIX 用 ``kill(0)``）。"""
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    process_query_limited_information = 0x1000
    still_active = 259
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return False
    code = ctypes.c_ulong()
    try:
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return bool(ok) and code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def _content_text(result: dict[str, Any]) -> str:
    return " ".join(
        str(block.get("text", "")) for block in result.get("content", []) if isinstance(block, dict)
    )


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """隔离数据根：``config/mcp_servers.json`` 落在 ``.tmp/mcp-home``。"""
    _rmtree(HOME)
    HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(HOME))
    yield HOME
    _rmtree(HOME)


@pytest.fixture()
def vault() -> MemoryVault:
    return MemoryVault()


@pytest.fixture()
def client_factory() -> Iterator[Any]:
    """按需起真子进程；teardown 统一 close（每条用例都必须零残留）。"""
    created: list[MCPClient] = []

    def make(**kwargs: Any) -> MCPClient:
        options: dict[str, Any] = {"timeout_s": 15.0}
        options.update(kwargs)
        client = MCPClient("echo", sys.executable, [str(FIXTURE_SERVER)], **options)
        client.start()
        created.append(client)
        return client

    yield make
    for client in created:
        client.close()


@pytest.fixture()
async def api(home: Path) -> AsyncIterator[httpx.AsyncClient]:
    """ASGITransport 直连 FastAPI；凭据用 MemoryVault（不碰真实 DPAPI 文件）。"""
    shared_vault = MemoryVault()
    handshake.set_handshake_token(TOKEN)
    api_mcp.set_mcp_vault_factory(lambda: shared_vault)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://sidecar.test",
        headers=AUTH,
        timeout=90.0,
    ) as http_client:
        yield http_client
    api_mcp.set_mcp_vault_factory(None)
    handshake.clear_handshake_token()


# ---------------------------------------------------------------------------
# 1~4：协议全链路 / 缓存 / 错误 / 超时
# ---------------------------------------------------------------------------


def test_initialize_and_tools_list_with_schema(client_factory) -> None:
    """真实 initialize + 分页 tools/list，工具数量与 inputSchema 来自子进程。"""
    client = client_factory()
    assert client.pid is not None
    assert client.negotiated_version == "2024-11-05"
    assert client.server_info["name"] == "echo-mcp"

    tools = client.tools_list()
    names = [tool["name"] for tool in tools]
    assert names == ["echo", "add", "fail", "sleep", "server_stats"]
    assert len(tools) == 5
    echo = next(tool for tool in tools if tool["name"] == "echo")
    assert echo["inputSchema"]["properties"]["text"]["type"] == "string"
    assert echo["description"] == "Echo the given text back"


def test_tools_list_result_is_cached(client_factory) -> None:
    """第二次 tools/list 直接命中缓存，server 端计数器不增长（真缓存，不是重连）。"""
    client = client_factory()
    first = client.tools_list()
    before = json.loads(_content_text(client.call_tool("server_stats", {})))
    second = client.tools_list()
    after = json.loads(_content_text(client.call_tool("server_stats", {})))

    assert [tool["name"] for tool in first] == [tool["name"] for tool in second]
    # 5 个工具 / 每页 2 个 → 首次 3 次 tools/list；缓存命中后不增加。
    assert before["tools_list"] == 3
    assert after["tools_list"] == 3
    assert after["tools_call"] == before["tools_call"] + 1


def test_tools_call_round_trip(client_factory) -> None:
    """tools/call 真实往返：字符串与数字参数都按协议序列化。"""
    client = client_factory()
    echo = client.call_tool("echo", {"text": "你好 MCP"})
    assert echo["isError"] is False
    assert _content_text(echo) == "echo: 你好 MCP"
    assert _content_text(client.call_tool("add", {"a": 2, "b": 3})) == "sum: 5"


def test_tools_call_error_result_is_structured_error(client_factory) -> None:
    """``isError=true`` 是业务失败：抛 MCPToolError（422）而不是静默返回。"""
    client = client_factory()
    with pytest.raises(MCPToolError) as excinfo:
        client.call_tool("fail", {})
    error = excinfo.value
    assert error.code == "MCP_TOOL_ERROR"
    assert error.status_code == 422
    assert "boom" in error.message
    assert error.extra["tool"] == "fail"
    # 业务失败不应污染连接：同一个 client 之后仍可正常调用。
    assert _content_text(client.call_tool("echo", {"text": "after"})) == "echo: after"


def test_timeout_returns_structured_error_and_poisons_connection(client_factory) -> None:
    """超时 → MCP_TIMEOUT + hint；连接被标记 broken，后续调用不再复用脏流。"""
    client = client_factory(timeout_s=0.5)
    pid = client.pid
    with pytest.raises(MCPTimeoutError) as excinfo:
        client.call_tool("sleep", {"seconds": 5}, timeout_s=0.5)
    error = excinfo.value
    assert error.code == "MCP_TIMEOUT"
    assert error.status_code == 504
    assert "tools/call" in error.message
    assert _pid_alive(pid or 0), "子进程在超时瞬间仍应存活（由 close 负责回收）"

    with pytest.raises(MCPProtocolError):
        client.call_tool("echo", {"text": "late"})


# ---------------------------------------------------------------------------
# 5：进程回收（无僵尸）
# ---------------------------------------------------------------------------


def test_close_reaps_child_process_and_is_idempotent() -> None:
    client = MCPClient("echo", sys.executable, [str(FIXTURE_SERVER)], timeout_s=10.0)
    client.start()
    pid = client.pid
    assert pid and _pid_alive(pid)
    assert client.call_tool("echo", {"text": "alive"})["isError"] is False

    client.close()
    assert client.process is not None and client.process.returncode is not None
    assert not _pid_alive(pid), f"close 后 pid {pid} 仍存活（僵尸进程）"
    assert client.is_running() is False
    client.close()  # 幂等，不抛错


def test_context_manager_reaps_process_even_on_exception() -> None:
    """``__exit__`` 必然 close：调用抛错也不能留下子进程。"""
    client = MCPClient("echo", sys.executable, [str(FIXTURE_SERVER)], timeout_s=10.0)
    pid = 0
    with pytest.raises(MCPToolError):
        with client:
            pid = client.pid or 0
            assert _pid_alive(pid)
            client.call_tool("fail", {})
    assert client.process is not None and client.process.returncode is not None
    assert not _pid_alive(pid)


# ---------------------------------------------------------------------------
# 6：配置里只有 env 引用，没有明文
# ---------------------------------------------------------------------------


def test_env_values_are_stored_as_credential_refs_only(home: Path, vault: MemoryVault) -> None:
    plaintext = "ghp_super_secret_value_123456"
    record = upsert_server(
        "github",
        command="npx",
        args=["-y", "@modelcontextprotocol/servers"],
        name="GitHub",
        risk_level="medium",
        env_values={"GITHUB_PERSONAL_ACCESS_TOKEN": plaintext},
        vault=vault,
    )

    config_text = (home / "config" / "mcp_servers.json").read_text(encoding="utf-8")
    assert plaintext not in config_text, "明文 env 进了配置文件"
    assert "cred:mcp:github:GITHUB_PERSONAL_ACCESS_TOKEN" in config_text
    assert record["env_keys"] == ["GITHUB_PERSONAL_ACCESS_TOKEN"]
    assert record["has_secret"] is True

    stored = get_server("github")
    assert stored is not None
    assert stored["env_secret_refs"]["GITHUB_PERSONAL_ACCESS_TOKEN"].startswith("cred:mcp:github:")
    assert resolve_env(stored, vault) == {"GITHUB_PERSONAL_ACCESS_TOKEN": plaintext}
    # 保险库本身也确实写进去了（明文只在库里）
    assert vault.get("cred:mcp:github:GITHUB_PERSONAL_ACCESS_TOKEN") == plaintext


def test_delete_server_purges_secret_refs(home: Path, vault: MemoryVault) -> None:
    upsert_server(
        "git-token",
        command="uvx",
        args=["mcp-server-git"],
        env_values={"GIT_TOKEN": "tok-abc-123456"},
        vault=vault,
    )
    assert vault.has("cred:mcp:git-token:GIT_TOKEN")
    assert delete_server("git-token", vault=vault) is True
    assert vault.has("cred:mcp:git-token:GIT_TOKEN") is False
    assert load_servers() == []
    assert delete_server("git-token", vault=vault) is False


# ---------------------------------------------------------------------------
# 7：high risk 二次确认（403）与一键安装
# ---------------------------------------------------------------------------


async def test_high_risk_install_without_confirm_returns_403(api: httpx.AsyncClient, home: Path) -> None:
    response = await api.post(f"{MCP_API}/servers/windows-computer-use/install", json={})
    assert response.status_code == 403, response.text
    body = response.json()["detail"]
    assert body["code"] == "MCP_CONFIRM_REQUIRED"
    assert "二次确认" in body["message"]
    assert "confirm=true" in body["hint"]
    # 未确认 → 绝不能写配置
    assert not (home / "config" / "mcp_servers.json").exists()
    assert load_servers() == []


async def test_high_risk_manual_create_without_confirm_returns_403(api: httpx.AsyncClient) -> None:
    payload = {
        "id": "shell-high",
        "name": "任意命令执行",
        "command": "cmd",
        "args": ["/c", "echo hi"],
        "risk_level": "high",
    }
    denied = await api.post(f"{MCP_API}/servers", json=payload)
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "MCP_CONFIRM_REQUIRED"

    allowed = await api.post(f"{MCP_API}/servers", json={**payload, "confirm": True})
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["server"]["risk_level"] == "high"


async def test_install_builtin_catalog_entry_writes_config_and_lists(api: httpx.AsyncClient) -> None:
    """一键安装 = 真连成功后才落盘；安装后列表与目录状态一致。"""
    catalog = (await api.get(f"{MCP_API}/catalog")).json()
    entry = next(item for item in catalog["catalog"] if item["id"] == "python-mcp")
    assert entry["risk_level"] == "low"
    assert entry["runtime_available"] is True
    assert entry["installed"] is False

    response = await api.post(f"{MCP_API}/servers/python-mcp/install", json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["tool_count"] == 3
    assert set(body["tools"]) == {"echo", "add", "server_info"}
    assert body["latency_ms"] >= 0

    servers = (await api.get(f"{MCP_API}/servers")).json()
    assert servers["count"] == 1
    installed = servers["servers"][0]
    assert installed["id"] == "python-mcp"
    assert installed["source"] == "catalog"
    assert installed["command"].endswith(("python.exe", "python", "python3"))

    refreshed = (await api.get(f"{MCP_API}/catalog")).json()
    assert "python-mcp" in refreshed["installed_ids"]
    assert next(i for i in refreshed["catalog"] if i["id"] == "python-mcp")["installed"] is True


async def test_test_endpoint_returns_real_tool_count(api: httpx.AsyncClient) -> None:
    create = await api.post(
        f"{MCP_API}/servers",
        json={
            "id": "echo-fixture",
            "name": "Echo fixture",
            "command": sys.executable,
            "args": [str(FIXTURE_SERVER)],
            "risk_level": "low",
        },
    )
    assert create.status_code == 201, create.text

    response = await api.post(f"{MCP_API}/servers/echo-fixture/test")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["server_id"] == "echo-fixture"
    assert body["tool_count"] == 5
    assert "echo" in body["tool_names"]
    assert body["latency_ms"] >= 0
    assert body["protocol_version"] == "2024-11-05"


async def test_install_reports_missing_runtime(
    api: httpx.AsyncClient, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没有 npx 时安装 Playwright 必须返回结构化缺失诊断，不写配置、不假成功。"""
    monkeypatch.setattr(mcp_catalog.shutil, "which", lambda _name: None)
    response = await api.post(f"{MCP_API}/servers/playwright/install", json={})
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "MCP_RUNTIME_MISSING"
    assert detail["requires"] == "npx"
    assert "npx" in detail["message"]
    assert not (home / "config" / "mcp_servers.json").exists()


async def test_install_unknown_catalog_entry_returns_404(api: httpx.AsyncClient) -> None:
    response = await api.post(f"{MCP_API}/servers/nope-mcp/install", json={})
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "MCP_CATALOG_NOT_FOUND"


async def test_delete_endpoint_removes_server(api: httpx.AsyncClient) -> None:
    created = await api.post(
        f"{MCP_API}/servers",
        json={"id": "temp-mcp", "command": sys.executable, "args": ["-c", "pass"]},
    )
    assert created.status_code == 201
    deleted = await api.delete(f"{MCP_API}/servers/temp-mcp")
    assert deleted.status_code == 200
    assert deleted.json() == {"id": "temp-mcp", "deleted": True}
    assert (await api.get(f"{MCP_API}/servers")).json()["count"] == 0
    missing = await api.delete(f"{MCP_API}/servers/temp-mcp")
    assert missing.status_code == 404


# ---------------------------------------------------------------------------
# 目录静态契约
# ---------------------------------------------------------------------------


def test_catalog_entries_are_complete_and_unique() -> None:
    entries = mcp_catalog.CATALOG
    # 上限只防误加重复项；新增内置条目（如 browser-builtin）时按需上调。
    assert 5 <= len(entries) <= 10
    ids = [entry.id for entry in entries]
    assert len(ids) == len(set(ids))
    required = {
        "playwright",
        "windows-computer-use",
        "python-mcp",
        "web-search",
        "browser-builtin",
        "filesystem",
        "git",
        "fetch",
    }
    assert required.issubset(set(ids))
    for entry in entries:
        assert entry.name and entry.description
        assert entry.command and entry.requires in {"npx", "uvx", "node", "python"}
        assert entry.risk_level in {"low", "medium", "high"}
        assert isinstance(entry.args, tuple)
    high = {entry.id for entry in entries if entry.risk_level == "high"}
    assert "windows-computer-use" in high
    # 高风险必须有 require_confirm 守卫
    with pytest.raises(MCPConfirmRequired):
        mcp_catalog.require_confirm(
            next(entry for entry in entries if entry.id == "windows-computer-use"), confirm=False
        )


def test_public_record_never_exposes_plaintext(home: Path, vault: MemoryVault) -> None:
    secret = "sk-very-secret-token-value"
    stored = upsert_server(
        "probe", command="python", args=["-c", "pass"], env_values={"API_KEY": secret}, vault=vault
    )
    serialized = json.dumps(stored, ensure_ascii=False)
    assert secret not in serialized
    assert stored["env_keys"] == ["API_KEY"]
    disk = json.loads((home / "config" / "mcp_servers.json").read_text(encoding="utf-8"))
    assert secret not in json.dumps(disk, ensure_ascii=False)
    assert public_record(get_server("probe") or {})["has_secret"] is True
