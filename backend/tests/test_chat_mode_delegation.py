"""chat 模式与子代理委派的回归测试（Koven）。

覆盖两条**新增生产路径**的行为边界（不涉及前端）：

1. **默认 chat**：会话没有活跃 Run、``agent_mode=chat`` 时，``SwarmService.run_turn``
   走 ``harness.loop.run_turn``，**不新建 Run**，``chat_turns`` 只落
   ``user`` + ``architect`` 两条；
2. **上下文窗口**：``chat_turns`` 超过 20 轮时，回填给模型的只有最近 20 条
   （断言 brain 实际收到的 messages）；
3. **有活跃 Run**：自动转回旧 ``ControllerLoop``（用 stub 只验证分支，不真跑循环）；
   显式 ``mode="chat"`` 仍可绕过；
4. **委派**：``ownership`` 为空 → ``spec.stage=delegate_readonly`` 且组合根把写/执行
   工具从子代理工具集里物理裁掉；子会话 ``parent_session_id`` 指回主会话；
   子代理再委派 → 结构化 ``NESTED_DELEGATION`` 错误。

全部用真 ``SwarmDB`` + 真组合根，只把模型换成脚本网关、把循环/运行时换成 stub。
"""

from __future__ import annotations

import copy
import os
import shutil
import uuid
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dev_swarm.api.swarm_service import CHAT_HISTORY_TURNS, SwarmService
from dev_swarm.core.db import SwarmDB
from dev_swarm.harness import delegation
from dev_swarm.harness.delegation import READONLY_STAGE
from dev_swarm.providers.types import NormalizedChunk, TokenUsage
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp"
FIXTURE_HOME = TMP_ROOT / "chat-mode-home"


def _rmtree(path: Path) -> None:
    def _onerror(func, target, _exc):  # noqa: ANN001 - shutil 回调签名
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


class ScriptedGateway:
    """脚本化网关：每次调用消费一个 ``steps`` 元素，并记录收到的 messages。"""

    def __init__(self, steps: Sequence[Mapping[str, Any]]) -> None:
        self.steps = [dict(step) for step in steps]
        self.requests: list[dict[str, Any]] = []

    def provider(self, provider_id: str = "") -> Any:  # pragma: no cover - 协议占位
        return SimpleNamespace(id=provider_id or "fake", type="openai")

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[NormalizedChunk]:
        self.requests.append({"messages": copy.deepcopy([dict(m) for m in messages])})
        step = self.steps.pop(0) if self.steps else {"text": "（脚本耗尽）"}
        if step.get("text"):
            yield NormalizedChunk(kind="text", text=str(step["text"]))
        yield NormalizedChunk(kind="usage", usage=TokenUsage(prompt_tokens=10, completion_tokens=5))
        yield NormalizedChunk(kind="done", finish_reason="stop")

    async def aclose(self) -> None:  # pragma: no cover - 组合根关闭路径
        return None


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    _rmtree(FIXTURE_HOME)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    _rmtree(FIXTURE_HOME)


@pytest.fixture()
def workspace(home: Path) -> Path:
    root = home / f"ws-{uuid.uuid4().hex[:6]}"
    root.mkdir(parents=True, exist_ok=True)
    (root / "greet.py").write_text('def greet():\n    return "hello"\n', encoding="utf-8")
    return root


def _seed(home: Path, workspace: Path) -> tuple[SwarmDB, str, str]:
    db = SwarmDB(AppPaths(str(home)).db_path)
    project = db.create_project(
        name="chat-mode",
        root_path=str(workspace),
        vcs_type="plain",
        default_dod_commands=["python -m pytest -q"],
    )
    session = db.create_session(
        project_id=str(project["id"]),
        title="chat-mode",
        workspace_mode="plain",
        worktree_path=str(workspace),
        base_branch="main",
    )
    return db, str(project["id"]), str(session["id"])


# ---------------------------------------------------------------------------
# 1. 默认 chat：不建 Run，落 user + architect 两条
# ---------------------------------------------------------------------------


async def test_chat_default_writes_two_turns_without_creating_run(
    home: Path, workspace: Path
) -> None:
    db, _project, session = _seed(home, workspace)
    gateway = ScriptedGateway([{"text": "你好，我是 Koven。"}])
    service = SwarmService(AppPaths(str(home)), db=db, gateway=gateway)

    # 新会话：无 Run，agent_mode 回落默认 chat
    assert service.agent_mode(db.get_session(session) or {}) == "chat"
    assert db.list_runs(session) == []

    body = await service.run_turn(session, "打个招呼")

    assert body["ok"] is True, body
    assert body["mode"] == "chat"
    assert body["blocked"] is False
    assert body["final_text"] == "你好，我是 Koven。"
    # chat 路径绝不建 Run（run_id 只在 chat 内显式 init_run 时才有值）
    assert body["run_id"] == ""
    assert db.list_runs(session) == []

    turns = db.list_turns(session)
    assert [turn["role"] for turn in turns] == ["user", "architect"]
    assert turns[0]["content"] == "打个招呼"
    assert turns[1]["content"] == "你好，我是 Koven。"
    assert body["user_turn_id"] == turns[0]["id"]
    assert body["turn_id"] == turns[1]["id"]
    # 模型真实被调用一次（脚本网关只消费一个 step）
    assert len(gateway.requests) == 1


# ---------------------------------------------------------------------------
# 2. 上下文：只回填最近 20 条 chat_turns
# ---------------------------------------------------------------------------


async def test_chat_history_only_feeds_recent_twenty_turns(
    home: Path, workspace: Path
) -> None:
    db, _project, session = _seed(home, workspace)
    # 先塞 30 轮问答（60 条），远超窗口
    for index in range(30):
        db.add_chat_turn(session_id=session, role="user", content=f"旧问{index}")
        db.add_chat_turn(session_id=session, role="architect", content=f"旧答{index}")

    gateway = ScriptedGateway([{"text": "最新回复"}])
    service = SwarmService(AppPaths(str(home)), db=db, gateway=gateway)

    body = await service.run_turn(session, "最新一问")
    assert body["mode"] == "chat"

    seen = gateway.requests[0]["messages"]
    history = [message for message in seen if message["role"] != "system"]
    # 断言 1：模型只拿到最近 20 条（含本轮刚落的 user turn）
    assert len(history) == CHAT_HISTORY_TURNS == 20, history
    assert history[-1] == {"role": "user", "content": "最新一问"}
    # 断言 2：seq ≤ 41 的问答全部被截掉（问句与答句都不该出现）
    dropped = {f"旧问{index}" for index in range(21)}
    assert all(str(message["content"]) not in dropped for message in history)
    assistant_contents = [str(item["content"]) for item in history if item["role"] == "assistant"]
    assert assistant_contents == [f"旧答{index}" for index in range(20, 30)], assistant_contents
    # 断言 3：截断点精确落在第 42 条（seq 42 = 旧答20），不是从会话开头取
    assert history[0] == {"role": "assistant", "content": "旧答20"}
    # 断言 4：库里仍保留全部历史（只是不回填），避免「悄悄删上下文」
    # 60 条种子 + 本轮 user + 本轮 architect = 62
    assert len(db.list_turns(session, limit=500)) == 62


# ---------------------------------------------------------------------------
# 3. 有活跃 Run → ControllerLoop；显式 chat 可绕过
# ---------------------------------------------------------------------------


def _stub_controller(monkeypatch: pytest.MonkeyPatch, run_id: str) -> SimpleNamespace:
    """把 ``SwarmService.controller`` 换成只记录调用的 stub（不真跑循环）。"""

    calls: list[tuple[str, str, str | None]] = []

    class _StubLoop:
        async def run_turn(self, session_id: str, content: str, *, mode: str | None = None) -> Any:
            calls.append((session_id, content, mode))
            return SimpleNamespace(
                run_id=run_id,
                mode="collab",
                blocked=False,
                reason="",
                rounds=1,
                final_text="总控接管",
                turn_id="turn_stub",
                tool_calls=[],
                written=True,
            )

    monkeypatch.setattr(SwarmService, "controller", lambda self: _StubLoop())
    return SimpleNamespace(calls=calls)


async def test_active_run_routes_to_controller_loop(
    home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, _project, session = _seed(home, workspace)
    run = db.create_run(session_id=session, title="t", goal="g", mode="collab", phase="running")
    gateway = ScriptedGateway([])  # 不应被 chat harness 调用
    service = SwarmService(AppPaths(str(home)), db=db, gateway=gateway)
    stub = _stub_controller(monkeypatch, str(run["id"]))

    body = await service.run_turn(session, "继续推进")

    assert stub.calls == [(session, "继续推进", None)]
    assert body["mode"] == "collab"
    assert body["final_text"] == "总控接管"
    assert body["run_id"] == str(run["id"])
    # chat 的 harness 没启动；也没有新建第二个 Run
    assert gateway.requests == []
    runs = db.list_runs(session)
    assert [item["id"] for item in runs] == [str(run["id"])]


async def test_explicit_chat_mode_bypasses_controller_even_with_active_run(
    home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, _project, session = _seed(home, workspace)
    db.create_run(session_id=session, title="t", goal="g", mode="collab", phase="running")
    gateway = ScriptedGateway([{"text": "普通聊天回答"}])
    service = SwarmService(AppPaths(str(home)), db=db, gateway=gateway)
    stub = _stub_controller(monkeypatch, "run_should_not_be_used")

    body = await service.run_turn(session, "只聊两句", mode="chat")

    assert stub.calls == []  # 显式 chat 不进总控
    assert body["mode"] == "chat"
    assert body["final_text"] == "普通聊天回答"
    assert len(gateway.requests) == 1


# ---------------------------------------------------------------------------
# 4. 委派：只读工具裁切 / 子会话归属 / 拒绝递归
# ---------------------------------------------------------------------------


class _StubRuntime:
    """记录被派发的 spec，并按 worker 契约返回终态。"""

    def __init__(self) -> None:
        self.specs: list[Any] = []

    async def run(self, spec: Any) -> Any:
        self.specs.append(spec)
        return SimpleNamespace(
            status="succeeded", output="调研完成", turns=1, tokens=12, error_code=""
        )


async def test_delegate_without_ownership_trims_write_and_exec_tools(
    home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, project, session = _seed(home, workspace)
    service = SwarmService(AppPaths(str(home)), db=db, gateway=ScriptedGateway([]))
    runtime = _StubRuntime()
    # 模块级 _CHILD_SESSIONS 是进程状态：每个用例独立一份，避免互相污染
    monkeypatch.setattr(delegation, "_CHILD_SESSIONS", set())

    result = await delegation.delegate(
        "backend",  # 有写权限的角色：能证明裁切来自 stage 而不是角色本身
        "只调研 greet.py 的调用方，不改代码",
        ownership=(),  # 留空 = 只读
        runtime=runtime,
        spec_factory=service._spec_factory,
        working_directory=str(workspace),
        parent_session_id=session,
        project_id=project,
        db=db,
    )

    assert result.ok is True, result.as_dict()
    assert result.status == "succeeded"
    spec = runtime.specs[0]
    assert spec.stage == READONLY_STAGE
    assert tuple(spec.ownership_globs) == ()

    # 组合根按 stage 裁工具：子代理的 schema 里根本没有写/执行工具
    sandbox = service._executor_factory(spec)
    names = {str(item["name"]) for item in sandbox.tool_definitions()}
    assert names, "只读委派连只读工具都没有，裁切过度"
    assert "write_file" not in names, names
    assert "run_command" not in names, names
    assert "read_file" in names, names


async def test_delegate_with_ownership_keeps_write_tools(
    home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """对照组：给了 ownership 就不是只读 stage，写工具仍在 schema 里。"""

    db, project, session = _seed(home, workspace)
    service = SwarmService(AppPaths(str(home)), db=db, gateway=ScriptedGateway([]))
    runtime = _StubRuntime()
    monkeypatch.setattr(delegation, "_CHILD_SESSIONS", set())

    await delegation.delegate(
        "backend",
        "把 greet 改成 hello world",
        ownership=("**",),
        runtime=runtime,
        spec_factory=service._spec_factory,
        working_directory=str(workspace),
        parent_session_id=session,
        project_id=project,
        db=db,
    )

    spec = runtime.specs[0]
    assert spec.stage != READONLY_STAGE
    sandbox = service._executor_factory(spec)
    names = {str(item["name"]) for item in sandbox.tool_definitions()}
    assert {"write_file", "run_command"} <= names, names


async def test_delegate_child_session_points_back_to_parent(
    home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, project, session = _seed(home, workspace)
    service = SwarmService(AppPaths(str(home)), db=db, gateway=ScriptedGateway([]))
    runtime = _StubRuntime()
    monkeypatch.setattr(delegation, "_CHILD_SESSIONS", set())

    result = await delegation.delegate(
        "researcher",
        "梳理 greet.py 的调用方",
        runtime=runtime,
        spec_factory=service._spec_factory,
        working_directory=str(workspace),
        parent_session_id=session,
        project_id=project,
        db=db,
    )

    assert result.child_session_id, result.as_dict()
    assert result.child_session_id != session
    child = db.get_session(result.child_session_id)
    assert child is not None
    # 子会话隔离，但归属链指回主会话（UI 用它折叠子代理记录）
    assert child["parent_session_id"] == session
    assert str(child["project_id"]) == project
    # 子代理任务本身带的是子会话 id，不会串到主会话
    assert runtime.specs[0].session_id == result.child_session_id


async def test_nested_delegation_is_rejected_with_structured_error(
    home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, project, session = _seed(home, workspace)
    service = SwarmService(AppPaths(str(home)), db=db, gateway=ScriptedGateway([]))
    runtime = _StubRuntime()
    monkeypatch.setattr(delegation, "_CHILD_SESSIONS", set())

    first = await delegation.delegate(
        "researcher",
        "第一层调研",
        runtime=runtime,
        spec_factory=service._spec_factory,
        working_directory=str(workspace),
        parent_session_id=session,
        project_id=project,
        db=db,
    )
    assert first.ok is True, first.as_dict()

    nested = await delegation.delegate(
        "researcher",
        "子代理再派一个",
        runtime=runtime,
        spec_factory=service._spec_factory,
        working_directory=str(workspace),
        parent_session_id=first.child_session_id,  # 调用方本身是子会话
        project_id=project,
        db=db,
    )

    assert nested.status == "failed"
    assert nested.error_code == "NESTED_DELEGATION"
    assert nested.child_session_id == ""  # 不建新会话
    assert "子代理不能再派子代理" in nested.output
    # 结构化：as_dict 字段齐全，前端/模型可直接判断
    payload = nested.as_dict()
    assert payload["error_code"] == "NESTED_DELEGATION"
    assert payload["status"] == "failed"
    assert {"child_session_id", "output", "evidence_count", "role", "turns"} <= set(payload)
    # 只跑了第一层，第二个 spec 没发给 runtime
    assert len(runtime.specs) == 1


async def test_verifier_worker_sandbox_exposes_web_tools(
    home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """生产组合根必须把 web_tools 挂进 worker 执行器，否则角色白名单配了也用不上。

    曾经的断点：`_executor_factory` 只组合 `[builtin_tools, swarm_tools]`，
    verifier 的 `desired_toolsets` 里虽然有 `web`，schema 里却永远没有 web_search。
    """

    db, project, session = _seed(home, workspace)
    service = SwarmService(AppPaths(str(home)), db=db, gateway=ScriptedGateway([]))
    runtime = _StubRuntime()
    monkeypatch.setattr(delegation, "_CHILD_SESSIONS", set())

    result = await delegation.delegate(
        "verifier",
        "核对一下这个 API 的版本号",
        ownership=("**",),
        runtime=runtime,
        spec_factory=service._spec_factory,
        working_directory=str(workspace),
        parent_session_id=session,
        project_id=project,
        db=db,
    )

    assert result.ok is True, result.as_dict()
    sandbox = service._executor_factory(runtime.specs[0])
    names = {str(item["name"]) for item in sandbox.tool_definitions()}
    assert {"web_search", "web_extract"} <= names, names
    # verifier 的 file 能力组本来就含写工具（现有设计），这里只锁定「web 补齐」这件事，
    # 不顺手改它的写权限；是否收回写权限属产品决策，另议。
