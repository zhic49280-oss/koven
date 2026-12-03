"""worker（子代理）工具调用落进父会话 ``chat_turns`` 的定向测试。

只覆盖本卡改动：

1. 实时追加：本轮 architect turn 已存在时，worker 的工具调用并入
   ``tool_calls_json``（不是只留在内存工具日志里）；
2. 去重：同一 ``call_id`` 重复执行只保留 1 条；
3. 顺序反了也不丢：worker 先跑完、turn 后落库时由 ``_persist_turn`` 补齐；
4. 快照能读到：``snapshot_tree().messages`` 里能看到 worker 调用；
5. 不影响 chat 轮：没有 ``run_id`` 的对话 turn 原样不动，也不新增 turn。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Iterator

import pytest

from dev_swarm.core.db import SwarmDB, tool_call_from_log
from dev_swarm.core.session_manager import SessionManager
from dev_swarm.roles.profiles import default_profile
from dev_swarm.runtime.controller_loop import ControllerLoop, ControllerTurn
from dev_swarm.runtime.interfaces import ToolInvocation
from dev_swarm.runtime.tool_sandbox import ToolSandbox
from dev_swarm.storage.paths import AppPaths
from dev_swarm.tools import builtin_tools
from dev_swarm.tools.base import ComposedExecutor

from fakes import FakeAgentRuntime
from orchestrator_support import make_orchestrator


def _env(tmp_path: Path) -> SimpleNamespace:
    home = tmp_path / "home"
    home.mkdir(parents=True)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    db = SwarmDB(AppPaths(str(home)).db_path)
    project = db.create_project(name="worker-turn", root_path=str(workspace))
    session = db.create_session(
        project_id=str(project["id"]),
        title="worker-turn",
        workspace_mode="plain",
        worktree_path=str(workspace),
        base_branch="main",
    )
    return SimpleNamespace(db=db, home=home, workspace=workspace, session=str(session["id"]))


@pytest.fixture()
def env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    ctx = _env(tmp_path)
    try:
        yield ctx
    finally:
        ctx.db.close()


def _sandbox(
    env: SimpleNamespace,
    *,
    run_id: str = "run-1",
    card_id: str = "card-1",
    subagent_id: str = "wk-1",
) -> ToolSandbox:
    return ToolSandbox(
        ComposedExecutor([builtin_tools]),
        env.db,
        workspace_root=str(env.workspace),
        role_profile=default_profile("backend"),
        ownership=("**",),
        session_id=env.session,
        run_id=run_id,
        card_id=card_id,
        subagent_id=subagent_id,
    )


async def _call(sandbox: ToolSandbox, call_id: str, name: str, **arguments: object):
    return await sandbox.execute(
        ToolInvocation(tool_name=name, arguments=arguments, call_id=call_id),
        worker_id="wk-1",
        working_directory=str(sandbox._root),
    )


async def test_worker_tool_call_lands_in_run_turn_and_dedupes(env: SimpleNamespace) -> None:
    target = env.workspace / "a.py"
    target.write_text("print('hi')\n", encoding="utf-8")
    # 本轮 architect turn 已经落库（controller 先收尾的常见顺序）。
    env.db.add_chat_turn(
        session_id=env.session,
        role="architect",
        run_id="run-1",
        content="先派子代理改文件。",
    )
    sandbox = _sandbox(env)

    read = await _call(sandbox, "call_r1", "read_file", path="a.py")
    assert read.ok is True
    write = await _call(sandbox, "call_w1", "write_file", path="a.py", content="print('hi')\n")
    assert write.ok is True
    # 同一 call_id 再执行一次：写入侧去重，不能出现两条。
    again = await _call(sandbox, "call_w1", "write_file", path="a.py", content="print('hi')\n")
    assert again.ok is True

    turns = env.db.list_turns(env.session)
    assert len(turns) == 1  # 不额外造 turn，附加到本轮
    calls = turns[0]["tool_calls"]
    assert [call["name"] for call in calls] == ["read_file", "write_file"]
    assert [call["call_id"] for call in calls] == ["call_r1", "call_w1"]
    assert calls[1]["worker_id"] == "wk-1"
    assert calls[1]["card_id"] == "card-1"
    assert calls[1]["ok"] is True

    snapshot = SessionManager(env.db).snapshot_tree(env.session)
    snap_calls = snapshot["messages"][0]["tool_calls_json"]
    assert [call["name"] for call in snap_calls] == ["read_file", "write_file"]


def test_persist_turn_backfills_worker_calls_when_worker_ran_first(env: SimpleNamespace) -> None:
    # worker 先执行完：这时本轮 architect turn 还不存在，实时追加只能返回 None。
    row = env.db.log_tool_execution(
        session_id=env.session,
        actor_role="backend",
        tool_name="write_file",
        run_id="run-2",
        card_id="card-2",
        subagent_id="wk-2",
        args={"path": "b.py"},
        result_summary="ok",
        status="ok",
    )
    assert (
        env.db.append_run_tool_calls(
            session_id=env.session, run_id="run-2", calls=[tool_call_from_log(row)]
        )
        is None
    )

    runtime = FakeAgentRuntime()
    loop = ControllerLoop(make_orchestrator(env.db, runtime, home=env.home), runtime, env.db)
    first = ControllerTurn(
        session_id=env.session,
        run_id="run-2",
        final_text="子代理已完成。",
        tool_calls=[
            {
                "name": "devswarm_dispatch_wave",
                "args": {"wave": 1},
                "ok": True,
                "result": {"ok": True},
            }
        ],
    )
    loop._persist_turn(env.session, "run-2", first)

    calls = env.db.list_turns(env.session)[0]["tool_calls"]
    assert [call["name"] for call in calls] == ["devswarm_dispatch_wave", "write_file"]
    assert calls[1]["call_id"] == f"log:{row['id']}"

    # 同一 Run 的下一轮：已经补过的 worker 调用不能再次写进新 turn。
    loop._persist_turn(
        env.session, "run-2", ControllerTurn(session_id=env.session, run_id="run-2", final_text="第二轮。")
    )
    latest = env.db.list_turns(env.session)[-1]
    assert latest["tool_calls"] == []


def test_chat_turn_tool_calls_untouched(env: SimpleNamespace) -> None:
    chat_turn = env.db.add_chat_turn(
        session_id=env.session,
        role="user",
        content="普通聊天",
        tool_calls=[{"name": "read_file", "args": {}, "ok": True}],
    )
    env.db.add_chat_turn(
        session_id=env.session, role="architect", run_id="run-3", content="本轮结论"
    )
    row = env.db.log_tool_execution(
        session_id=env.session,
        actor_role="backend",
        tool_name="write_file",
        run_id="run-3",
        card_id="card-3",
        subagent_id="wk-3",
        args={"path": "c.py"},
        result_summary="ok",
        status="ok",
    )
    env.db.append_run_tool_calls(
        session_id=env.session, run_id="run-3", calls=[tool_call_from_log(row)]
    )

    turns = env.db.list_turns(env.session)
    assert len(turns) == 2
    assert turns[0]["id"] == chat_turn["id"]
    assert turns[0]["tool_calls"] == [{"name": "read_file", "args": {}, "ok": True}]
    assert [call["name"] for call in turns[1]["tool_calls"]] == ["write_file"]
