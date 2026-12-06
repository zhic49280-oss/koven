"""v15 命令审批：真实挂起 / allow / deny / 超时 / 会话级放行 / 默认不阻塞。

覆盖本卡的两条硬要求：

1. **不是只存表**：``ToolSandbox.execute`` 在真正调用底层执行器**之前** ``await``
   一个决定；allow 才执行，deny/timeout 返回结构化错误且底层执行器**零调用**；
2. **非测试（生产默认）不阻塞**：``approvals.enabled`` 默认 ``False``，闸门
   ``requires()`` 恒 ``False``——工具直接执行，连审批行都不写。

另外覆盖 REST：``GET /approvals``（无 pending 时为空）、``POST /approvals/{id}/decide``
（落库 + 二次决定 409 + 未知 404 + 非法 422 + 无 Bearer 401）。
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from koven.api.app import create_app
from koven.api.swarm_service import SwarmService
from koven.core.approvals import ApprovalGate
from koven.core.db import SwarmDB
from koven.runtime import handshake
from koven.runtime.interfaces import ToolExecutionResult, ToolInvocation
from koven.runtime.tool_sandbox import ToolSandbox
from koven.roles.profiles import default_profile
from koven.storage.app_config import AppConfig
from koven.storage.paths import AppPaths
from koven.tools import builtin_tools
from koven.tools.base import ComposedExecutor

TOKEN = "a9f0" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
APPROVALS_URL = "/api/v1/approvals"


class CannedExecutor:
    """只记录调用、不真的执行命令的执行器（用于证明「拒绝 = 零调用」）。"""

    def __init__(self) -> None:
        self.inner = ComposedExecutor([builtin_tools])
        self.calls: list[tuple[str, dict[str, Any]]] = []

    @property
    def specs(self):
        return self.inner.specs

    def tool_definitions(self):
        return self.inner.tool_definitions()

    async def execute(self, ctx: Any, name: str, args: Any) -> ToolExecutionResult:
        self.calls.append((name, dict(args)))
        return ToolExecutionResult(tool_name=name, ok=True, content="canned-ok")


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    target = tmp_path / "home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    handshake.set_handshake_token(TOKEN)
    SwarmService.reset_instance()
    try:
        yield target
    finally:
        handshake.clear_handshake_token()
        SwarmService.reset_instance()


@pytest.fixture()
def env(home: Path, tmp_path: Path) -> Iterator[SimpleNamespace]:
    database = SwarmDB(AppPaths(str(home)).db_path)
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    project = database.create_project(name="v15", root_path=str(workspace))
    session = database.create_session(
        project_id=str(project["id"]),
        title="approvals",
        workspace_mode="plain",
        worktree_path=str(workspace),
        base_branch="main",
    )
    executor = CannedExecutor()
    try:
        yield SimpleNamespace(
            db=database,
            workspace=workspace,
            project=project,
            session=str(session["id"]),
            executor=executor,
        )
    finally:
        database.close()


@pytest.fixture()
def client(home: Path):
    with TestClient(create_app()) as test_client:
        yield test_client


def _sandbox(env: SimpleNamespace, gate: ApprovalGate | None) -> ToolSandbox:
    return ToolSandbox(
        env.executor,
        env.db,
        workspace_root=str(env.workspace),
        role_profile=default_profile("frontend"),
        ownership=("**",),
        session_id=env.session,
        run_id="run-v15",
        card_id="card-v15",
        approval_gate=gate,
    )


async def _call(sandbox: ToolSandbox, name: str = "run_command", **args: Any):
    return await sandbox.execute(
        ToolInvocation(tool_name=name, arguments=args),
        worker_id="wk-v15",
        working_directory=str(sandbox._root),
    )


async def _wait_pending(db: SwarmDB, *, timeout: float = 3.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rows = await asyncio.to_thread(db.list_tool_approvals, status="pending")
        if rows:
            return rows[0]
        await asyncio.sleep(0.01)
    raise AssertionError("等待 pending 审批超时：挂起路径没有落库")


# ---------------------------------------------------------------------------
# 生产默认：不阻塞
# ---------------------------------------------------------------------------


def test_config_default_disables_interactive_approvals() -> None:
    config = AppConfig()
    assert config.approvals.enabled is False
    assert config.approvals.timeout_seconds == 300
    assert list(config.approvals.tools) == ["run_command", "terminal"]


@pytest.mark.asyncio
async def test_disabled_gate_executes_without_blocking_or_rows(env: SimpleNamespace) -> None:
    gate = ApprovalGate(env.db)  # 默认 enabled=False（生产/非测试环境语义）
    assert gate.requires("run_command") is False

    sandbox = _sandbox(env, gate)
    result = await asyncio.wait_for(
        _call(sandbox, command="echo plain-run"), timeout=2.0
    )

    assert result.ok is True
    assert env.executor.calls == [("run_command", {"command": "echo plain-run"})]
    # 没有可审批工具被启用 → 列表为空、DB 里没有任何审批行。
    assert env.db.list_tool_approvals(status="") == []


# ---------------------------------------------------------------------------
# 开启后：真实挂起 + 决定
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_allow_decision_unblocks_real_execution(env: SimpleNamespace) -> None:
    gate = ApprovalGate(env.db, enabled=True, timeout_s=5.0)
    sandbox = _sandbox(env, gate)

    task = asyncio.ensure_future(_call(sandbox, command="echo after-allow"))
    pending = await _wait_pending(env.db)
    assert pending["tool_name"] == "run_command"
    assert pending["reason"].startswith("run_command: echo after-allow")
    assert env.executor.calls == []  # 挂起期间**绝未执行**

    decided = await gate.decide(pending["id"], decision="allow", scope="once")
    assert decided["status"] == "allowed"

    result = await asyncio.wait_for(task, timeout=3.0)
    assert result.ok is True
    assert env.executor.calls == [("run_command", {"command": "echo after-allow"})]
    stored = env.db.get_tool_approval(pending["id"])
    assert stored is not None and stored["status"] == "allowed"
    assert stored["scope"] == "once" and stored["decided_by"] == "user"


@pytest.mark.asyncio
async def test_deny_decision_blocks_execution(env: SimpleNamespace) -> None:
    gate = ApprovalGate(env.db, enabled=True, timeout_s=5.0)
    sandbox = _sandbox(env, gate)

    task = asyncio.ensure_future(_call(sandbox, command="echo nope"))
    pending = await _wait_pending(env.db)
    await gate.decide(pending["id"], decision="deny", note="命令不安全")

    result = await asyncio.wait_for(task, timeout=3.0)
    assert result.ok is False
    assert result.error_code == "APPROVAL_DENIED"
    assert "拒绝" in result.content
    assert env.executor.calls == []
    stored = env.db.get_tool_approval(pending["id"])
    assert stored is not None and stored["status"] == "denied"
    assert stored["decision_note"] == "命令不安全"


@pytest.mark.asyncio
async def test_timeout_denies_and_records_notification(env: SimpleNamespace) -> None:
    gate = ApprovalGate(env.db, enabled=True, timeout_s=0.2)
    sandbox = _sandbox(env, gate)

    result = await asyncio.wait_for(_call(sandbox, command="echo slow"), timeout=3.0)

    assert result.ok is False
    assert result.error_code == "APPROVAL_TIMEOUT"
    assert "超时" in result.content
    assert env.executor.calls == []

    rows = env.db.list_tool_approvals(status="timeout")
    assert len(rows) == 1 and rows[0]["decided_by"] == "system"
    kinds = {row["kind"] for row in env.db.list_notifications(session_id=env.session)}
    assert {"approval.requested", "approval.timeout"} <= kinds


@pytest.mark.asyncio
async def test_session_scope_allows_later_calls_without_new_prompt(
    env: SimpleNamespace,
) -> None:
    gate = ApprovalGate(env.db, enabled=True, timeout_s=5.0)
    sandbox = _sandbox(env, gate)

    task = asyncio.ensure_future(_call(sandbox, command="echo first"))
    pending = await _wait_pending(env.db)
    await gate.decide(pending["id"], decision="allow", scope="session")
    assert (await asyncio.wait_for(task, timeout=3.0)).ok is True

    # 第二次：会话级放行已落库 → 直接执行，不再产生 pending。
    second = await asyncio.wait_for(_call(sandbox, command="echo second"), timeout=2.0)
    assert second.ok is True
    assert env.executor.calls == [
        ("run_command", {"command": "echo first"}),
        ("run_command", {"command": "echo second"}),
    ]
    assert len(env.db.list_tool_approvals(status="")) == 1


@pytest.mark.asyncio
async def test_non_approval_tool_is_untouched(env: SimpleNamespace) -> None:
    """不在审批名单里的工具（read_file）直执行，不写审批行。"""

    gate = ApprovalGate(env.db, enabled=True, timeout_s=5.0)
    sandbox = _sandbox(env, gate)

    result = await asyncio.wait_for(_call(sandbox, "read_file", path="x.py"), timeout=2.0)
    assert result.ok is True
    assert env.executor.calls == [("read_file", {"path": "x.py"})]
    assert env.db.list_tool_approvals(status="") == []


# ---------------------------------------------------------------------------
# harness 执行器（chat 路径）同样在 dispatch 前挂起
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_harness_executor_suspends_before_dispatch(env: SimpleNamespace) -> None:
    from koven.harness.executor import ToolExecutor
    from koven.harness.types import RunPolicy, ToolCall

    gate = ApprovalGate(env.db, enabled=True, timeout_s=5.0)
    dispatched: list[str] = []

    async def dispatch(call, *, session_id, policy):  # noqa: ANN001 - 测试替身
        dispatched.append(call.name)
        return ToolExecutionResult(tool_name=call.name, ok=True, content="canned")

    executor = ToolExecutor(
        dispatch=dispatch,
        approval_gate=gate,
        worktree_path=str(env.workspace),
        context_extras={"run_id": "run-v15"},
    )
    policy = RunPolicy(role="main", mode="chat", allow_writes=True, ownership=("**",))
    call = ToolCall(id="c1", name="run_command", args={"command": "echo chat"})

    task = asyncio.ensure_future(executor.run_all(env.session, [call], policy))
    pending = await _wait_pending(env.db)
    assert dispatched == []  # 挂起期间绝未 dispatch

    await gate.decide(pending["id"], decision="allow")
    messages = await asyncio.wait_for(task, timeout=3.0)
    assert dispatched == ["run_command"]
    assert messages and messages[0]["role"] == "tool"


# ---------------------------------------------------------------------------
# REST
# ---------------------------------------------------------------------------


def test_approvals_list_empty_when_nothing_pending(client, env: SimpleNamespace) -> None:
    response = client.get(APPROVALS_URL, headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "pending": 0}


def test_decide_endpoint_persists_and_rejects_second_decision(
    client, env: SimpleNamespace
) -> None:
    row = env.db.create_tool_approval(
        tool_name="run_command",
        args={"command": "npm publish"},
        session_id=env.session,
        run_id="run-v15",
        reason="run_command: npm publish",
    )
    listed = client.get(APPROVALS_URL, headers=AUTH).json()
    assert listed["pending"] == 1
    assert listed["items"][0]["id"] == row["id"]
    assert listed["items"][0]["args"] == {"command": "npm publish"}

    decided = client.post(
        f"{APPROVALS_URL}/{row['id']}/decide",
        headers=AUTH,
        json={"decision": "allow", "scope": "session", "note": "ok"},
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "allowed"
    assert decided.json()["scope"] == "session"
    assert decided.json()["decided_by"] == "ui"

    # 默认只列 pending：决定后列表回到空。
    assert client.get(APPROVALS_URL, headers=AUTH).json() == {
        "items": [],
        "pending": 0,
    }
    # 历史仍可回看。
    history = client.get(
        APPROVALS_URL, headers=AUTH, params={"status": "allowed"}
    ).json()
    assert [item["id"] for item in history["items"]] == [row["id"]]

    second = client.post(
        f"{APPROVALS_URL}/{row['id']}/decide",
        headers=AUTH,
        json={"decision": "deny"},
    )
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "APPROVAL_ALREADY_DECIDED"
    assert second.json()["detail"]["status"] == "allowed"


def test_decide_errors_and_auth(client) -> None:
    missing = client.post(
        f"{APPROVALS_URL}/apr-missing/decide",
        headers=AUTH,
        json={"decision": "allow"},
    )
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "APPROVAL_NOT_FOUND"

    invalid = client.post(
        f"{APPROVALS_URL}/apr-missing/decide",
        headers=AUTH,
        json={"decision": "maybe"},
    )
    assert invalid.status_code == 422

    assert client.get(APPROVALS_URL).status_code == 401


@pytest.mark.asyncio
async def test_http_decide_wakes_the_waiting_tool(env: SimpleNamespace) -> None:
    """REST 决定 → 唤醒真正挂起的工具调用（同一事件循环里的 ASGI app）。"""

    import httpx

    from koven.api.app import create_app

    gate = ApprovalGate(env.db, enabled=True, timeout_s=5.0)
    # 与生产一致：REST 与工具挂起共享 SwarmService 上的同一个 gate 单例。
    SwarmService.instance()._approval_gate = gate
    sandbox = _sandbox(env, gate)

    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://sidecar.test", headers=AUTH, timeout=10.0
    ) as client:
        task = asyncio.ensure_future(_call(sandbox, command="echo via-http"))
        pending = await _wait_pending(env.db)
        assert env.executor.calls == []

        decided = await client.post(
            f"{APPROVALS_URL}/{pending['id']}/decide",
            json={"decision": "allow", "scope": "once"},
        )
        assert decided.status_code == 200, decided.text
        assert decided.json()["status"] == "allowed"

        result = await asyncio.wait_for(task, timeout=3.0)
        assert result.ok is True
        assert env.executor.calls == [("run_command", {"command": "echo via-http"})]
