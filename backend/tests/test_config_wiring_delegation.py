"""``delegation.*`` 四个配置键真的接线。

为什么需要这组测试：这四个键此前「能写、能过 schema 校验、运行时不读」，用户改完
config.yaml 没有任何变化。本文件钉住：

1. ``max_concurrent_children``：跨角色全局闸门，与 ``RoleProfile.max_concurrent``
   取小；配置坏值回落角色值且不抛；
2. ``max_iterations``：与 ``profile.max_turns`` 取小，命中时结果显式标
   ``stop_reason=max_iterations(config)``；
3. ``default_readonly``：只在未显式给 ``ownership`` 时生效；生效时标
   ``readonly_source=config.delegation.default_readonly``；
4. ``worktree_isolation``：``false`` 不建 worktree（用会话工作区）；``true`` 但
   项目不是 git 仓时回落项目目录，并在结果里写明原因。
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

import pytest

from koven.core.db import SwarmDB
from koven.harness import delegation
from koven.harness.delegation import READONLY_STAGE
from koven.providers.types import NormalizedChunk, TokenUsage
from koven.roles.profiles import RoleProfile, default_profile
from koven.runtime.agent_runtime import LocalAgentRuntime
from koven.runtime.interfaces import ToolExecutionResult, ToolInvocation, WorkerResult, WorkerTaskSpec
from koven.storage.app_config import AppConfig, DelegationConfig
from koven.storage.paths import AppPaths


# ---------------------------------------------------------------------------
# 替身
# ---------------------------------------------------------------------------


class ScriptedGateway:
    """按脚本产出 ``NormalizedChunk`` 的假网关（可 async 阻塞，用于并发测试）。"""

    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.requests: list[list[dict[str, Any]]] = []

    def provider(self, provider_id: str = "") -> SimpleNamespace:
        return SimpleNamespace(id=provider_id or "fake", type="openai")

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        **kwargs: Any,
    ):
        index = len(self.requests)
        self.requests.append(copy.deepcopy([dict(message) for message in messages]))
        step = self.handler(index, messages)
        if inspect.isawaitable(step):
            step = await step
        step = dict(step or {})
        text = str(step.get("text") or "")
        if text:
            yield NormalizedChunk(kind="text", text=text)
        for offset, call in enumerate(step.get("tool_calls") or []):
            yield NormalizedChunk(
                kind="tool_call_delta",
                tool_call_index=offset,
                tool_call_id=str(call["id"]),
                tool_call_name=str(call["name"]),
                arguments_delta=json.dumps(call.get("args") or {}),
            )
        yield NormalizedChunk(
            kind="usage",
            usage=TokenUsage(prompt_tokens=8, completion_tokens=max(1, len(text) // 4)),
        )


class RecordingExecutor:
    """最小工具执行器：返回短输出，让 worker 能持续产生工具轮次。"""

    def tool_definitions(self) -> list[Mapping[str, Any]]:
        return [{"type": "function", "function": {"name": "read_file"}}]

    async def execute(
        self,
        invocation: ToolInvocation,
        *,
        worker_id: str,
        working_directory: str,
    ) -> ToolExecutionResult:
        return ToolExecutionResult(tool_name=invocation.tool_name, ok=True, content="ok")


class StubRuntime:
    """delegate 层替身：记录 spec，返回预设 WorkerResult。"""

    def __init__(self, result: WorkerResult | None = None) -> None:
        self.specs: list[WorkerTaskSpec] = []
        self.result = result or WorkerResult(status="succeeded", turns=1, output="done")

    async def run(self, spec: WorkerTaskSpec) -> WorkerResult:
        self.specs.append(spec)
        return self.result


def profile_for(role: str = "backend", **overrides: Any) -> RoleProfile:
    data = default_profile(role).model_dump(mode="json")
    data.update(overrides)
    data["role"] = role
    return RoleProfile.model_validate(data)


def make_spec(working_directory: Path, **overrides: Any) -> WorkerTaskSpec:
    values: dict[str, Any] = {
        "session_id": "sess-test",
        "run_id": "run-test",
        "card_id": "card-test",
        "role": "backend",
        "goal": "执行测试任务",
        "system_context": "你是后端工程师。",
        "working_directory": str(working_directory),
        "provider_id": "fake",
        "model": "fake-model",
        "worker_id": "wk_test",
    }
    values.update(overrides)
    return WorkerTaskSpec(**values)


def deleg_config(**overrides: Any) -> AppConfig:
    return AppConfig(delegation=DelegationConfig(**overrides))


@pytest.fixture()
def delegation_db(tmp_path: Path) -> SwarmDB:
    db = SwarmDB(tmp_path / "delegation.db")
    try:
        yield db
    finally:
        db.close()


def _seed(
    db: SwarmDB, root: Path, *, vcs_type: str = "plain"
) -> tuple[str, str]:
    root.mkdir(parents=True, exist_ok=True)
    project = db.create_project(
        name="delegation-wiring",
        root_path=str(root),
        vcs_type=vcs_type,
        default_base_branch="main",
    )
    created = db.create_session(
        project_id=str(project["id"]),
        title="wiring",
        workspace_mode="plain",
        worktree_path=str(root),
        base_branch="main",
    )
    return str(project["id"]), str(created["id"])


async def _delegate_call(
    *,
    runtime: Any,
    db: SwarmDB | None = None,
    project_id: str = "",
    parent_session_id: str = "",
    workspace: Path,
    config: Any = None,
    paths: Any = None,
    ownership: Sequence[str] = (),
    role: str = "backend",
) -> delegation.DelegateResult:
    return await delegation.delegate(
        role,
        "只做被要求的事",
        ownership=ownership,
        runtime=runtime,
        working_directory=str(workspace),
        parent_session_id=parent_session_id,
        project_id=project_id,
        db=db,
        config=config,
        paths=paths,
    )


# ---------------------------------------------------------------------------
# 1. max_concurrent_children
# ---------------------------------------------------------------------------


async def test_max_concurrent_children_caps_across_roles(tmp_path: Path) -> None:
    first_running = asyncio.Event()
    release = asyncio.Event()

    async def handler(index: int, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        if index == 0:
            first_running.set()
            await release.wait()
        return {"text": f"done {index}"}

    gateway = ScriptedGateway(handler)
    runtime = LocalAgentRuntime(
        gateway,
        profiles={
            "backend": profile_for("backend", max_concurrent=2, max_turns=2),
            "frontend": profile_for("frontend", max_concurrent=2, max_turns=2),
        },
        config=deleg_config(max_concurrent_children=1),
    )
    first = asyncio.create_task(runtime.run(make_spec(tmp_path, role="backend", worker_id="wk_a")))
    await asyncio.wait_for(first_running.wait(), timeout=5)

    # 不同角色也受同一个全局闸门约束（角色各自允许 2 个，但全局只允许 1 个）。
    second = asyncio.create_task(
        runtime.run(make_spec(tmp_path, role="frontend", worker_id="wk_b"))
    )
    for _ in range(50):
        if runtime.worker_status("wk_b") == "queued":
            break
        await asyncio.sleep(0.01)

    assert runtime.worker_status("wk_a") == "running"
    assert runtime.worker_status("wk_b") == "queued"
    assert len(gateway.requests) == 1

    release.set()
    first_result, second_result = await asyncio.wait_for(
        asyncio.gather(first, second), timeout=15
    )
    assert first_result.status == "succeeded"
    assert second_result.status == "succeeded"


async def test_max_concurrent_children_takes_min_with_role_value(tmp_path: Path) -> None:
    """配置比角色宽松时，角色值仍是硬上限。"""

    first_running = asyncio.Event()
    release = asyncio.Event()

    async def handler(index: int, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        if index == 0:
            first_running.set()
            await release.wait()
        return {"text": f"done {index}"}

    gateway = ScriptedGateway(handler)
    runtime = LocalAgentRuntime(
        gateway,
        profiles={"backend": profile_for("backend", max_concurrent=1, max_turns=2)},
        config=deleg_config(max_concurrent_children=6),
    )
    first = asyncio.create_task(runtime.run(make_spec(tmp_path, worker_id="wk_a")))
    await asyncio.wait_for(first_running.wait(), timeout=5)
    second = asyncio.create_task(runtime.run(make_spec(tmp_path, worker_id="wk_b")))
    for _ in range(50):
        if runtime.worker_status("wk_b") == "queued":
            break
        await asyncio.sleep(0.01)

    assert runtime.worker_status("wk_b") == "queued"
    assert len(gateway.requests) == 1
    release.set()
    await asyncio.wait_for(asyncio.gather(first, second), timeout=15)


async def test_max_concurrent_children_bad_value_falls_back_to_role(tmp_path: Path) -> None:
    """配置坏值不抛，回落到 ``RoleProfile.max_concurrent``。"""

    runtime = LocalAgentRuntime(
        ScriptedGateway(lambda index, messages: {"text": "ok"}),
        profiles={"backend": profile_for("backend", max_concurrent=2, max_turns=2)},
        config=SimpleNamespace(delegation={"max_concurrent_children": "not-a-number"}),
    )
    assert runtime._children_semaphore() is None
    first = await asyncio.wait_for(runtime.run(make_spec(tmp_path, worker_id="wk_1")), timeout=10)
    assert first.status == "succeeded"


# ---------------------------------------------------------------------------
# 2. max_iterations
# ---------------------------------------------------------------------------


async def test_max_iterations_caps_profile_and_marks_stop_reason(tmp_path: Path) -> None:
    def handler(index: int, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        return {
            "text": f"loop {index}",
            "tool_calls": [{"id": f"c{index}", "name": "read_file", "args": {"path": "x"}}],
        }

    gateway = ScriptedGateway(handler)
    runtime = LocalAgentRuntime(
        gateway,
        profiles={"backend": profile_for("backend", max_concurrent=1, max_turns=5)},
        tool_executor_factory=lambda spec: RecordingExecutor(),
        config=deleg_config(max_iterations=2),
    )
    result = await asyncio.wait_for(
        runtime.run(make_spec(tmp_path, worker_id="wk_iter")), timeout=20
    )

    assert result.status == "fused"
    assert result.error_code == "MAX_TURNS"
    assert result.turns == 2
    assert result.stop_reason == "max_iterations(config)"
    assert len(gateway.requests) == 2
    assert runtime.snapshot()[0]["max_turns"] == 2


async def test_max_iterations_takes_min_with_profile_value(tmp_path: Path) -> None:
    """配置比角色宽松时按角色预算跑，命中也不标成 config 截断。"""

    def handler(index: int, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        return {
            "text": f"loop {index}",
            "tool_calls": [{"id": f"c{index}", "name": "read_file", "args": {"path": "x"}}],
        }

    runtime = LocalAgentRuntime(
        ScriptedGateway(handler),
        profiles={"backend": profile_for("backend", max_concurrent=1, max_turns=2)},
        tool_executor_factory=lambda spec: RecordingExecutor(),
        config=deleg_config(max_iterations=10),
    )
    result = await asyncio.wait_for(
        runtime.run(make_spec(tmp_path, worker_id="wk_role")), timeout=20
    )

    assert result.turns == 2
    assert result.error_code == "MAX_TURNS"
    assert result.stop_reason == "max_turns"
    assert runtime.snapshot()[0]["max_turns"] == 2


async def test_max_iterations_bad_value_does_not_raise(tmp_path: Path) -> None:
    runtime = LocalAgentRuntime(
        ScriptedGateway(lambda index, messages: {"text": "ok"}),
        profiles={"backend": profile_for("backend", max_concurrent=1, max_turns=7)},
        config=SimpleNamespace(delegation={"max_iterations": "oops"}),
    )
    result = await asyncio.wait_for(runtime.run(make_spec(tmp_path, worker_id="wk_bad")), timeout=10)
    assert result.status == "succeeded"
    assert runtime.snapshot()[0]["max_turns"] == 7


async def test_delegate_result_carries_stop_reason(delegation_db: SwarmDB, tmp_path: Path) -> None:
    project_id, session_id = _seed(delegation_db, tmp_path / "repo")
    runtime = StubRuntime(
        WorkerResult(
            status="fused",
            turns=2,
            error_code="MAX_TURNS",
            output="stopped",
            stop_reason="max_iterations(config)",
        )
    )
    result = await _delegate_call(
        runtime=runtime,
        db=delegation_db,
        project_id=project_id,
        parent_session_id=session_id,
        workspace=tmp_path / "repo",
        config=deleg_config(max_iterations=2),
    )
    assert result.status == "fused"
    assert result.as_dict()["stop_reason"] == "max_iterations(config)"


# ---------------------------------------------------------------------------
# 3. default_readonly
# ---------------------------------------------------------------------------


async def test_default_readonly_true_marks_config_source(
    delegation_db: SwarmDB, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id, session_id = _seed(delegation_db, tmp_path / "repo")
    monkeypatch.setattr(delegation, "_CHILD_SESSIONS", set())
    runtime = StubRuntime()

    result = await _delegate_call(
        runtime=runtime,
        db=delegation_db,
        project_id=project_id,
        parent_session_id=session_id,
        workspace=tmp_path / "repo",
        config=deleg_config(default_readonly=True),
    )

    assert runtime.specs[0].stage == READONLY_STAGE
    assert tuple(runtime.specs[0].ownership_globs) == ()
    assert result.readonly_source == "config.delegation.default_readonly"


async def test_default_readonly_false_makes_child_writable(
    delegation_db: SwarmDB, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id, session_id = _seed(delegation_db, tmp_path / "repo")
    monkeypatch.setattr(delegation, "_CHILD_SESSIONS", set())
    runtime = StubRuntime()

    result = await _delegate_call(
        runtime=runtime,
        db=delegation_db,
        project_id=project_id,
        parent_session_id=session_id,
        workspace=tmp_path / "repo",
        config=deleg_config(default_readonly=False),
    )

    spec = runtime.specs[0]
    assert spec.stage != READONLY_STAGE
    assert tuple(spec.ownership_globs) == ("**",)
    assert result.readonly_source == "config.delegation.default_readonly"


async def test_explicit_ownership_beats_default_readonly(
    delegation_db: SwarmDB, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id, session_id = _seed(delegation_db, tmp_path / "repo")
    monkeypatch.setattr(delegation, "_CHILD_SESSIONS", set())
    runtime = StubRuntime()

    result = await _delegate_call(
        runtime=runtime,
        db=delegation_db,
        project_id=project_id,
        parent_session_id=session_id,
        workspace=tmp_path / "repo",
        config=deleg_config(default_readonly=True),
        ownership=("src/**",),
    )

    spec = runtime.specs[0]
    assert spec.stage != READONLY_STAGE
    assert tuple(spec.ownership_globs) == ("src/**",)
    assert result.readonly_source == "ownership"


async def test_no_config_keeps_legacy_readonly(
    delegation_db: SwarmDB, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id, session_id = _seed(delegation_db, tmp_path / "repo")
    monkeypatch.setattr(delegation, "_CHILD_SESSIONS", set())
    runtime = StubRuntime()

    result = await _delegate_call(
        runtime=runtime,
        db=delegation_db,
        project_id=project_id,
        parent_session_id=session_id,
        workspace=tmp_path / "repo",
        config=None,
    )
    # 未注入 config 时保持旧行为（无 ownership = 只读），但无配置来源标记。
    assert runtime.specs[0].stage == READONLY_STAGE
    assert result.readonly_source == ""
    assert delegation._config_bool(None, "default_readonly") is None


# ---------------------------------------------------------------------------
# 4. worktree_isolation
# ---------------------------------------------------------------------------


async def test_worktree_isolation_false_runs_in_session_workspace(
    delegation_db: SwarmDB, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id, session_id = _seed(delegation_db, tmp_path / "repo")
    monkeypatch.setattr(delegation, "_CHILD_SESSIONS", set())
    runtime = StubRuntime()

    result = await _delegate_call(
        runtime=runtime,
        db=delegation_db,
        project_id=project_id,
        parent_session_id=session_id,
        workspace=tmp_path / "repo",
        config=deleg_config(worktree_isolation=False),
        paths=AppPaths(str(tmp_path / "home")),
    )

    assert runtime.specs[0].working_directory == str(tmp_path / "repo")
    assert result.worktree_note == ""
    child = delegation_db.get_session(result.child_session_id)
    assert child is not None
    assert child["workspace_mode"] == "direct_workspace"


async def test_worktree_isolation_true_non_git_falls_back_with_note(
    delegation_db: SwarmDB, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id, session_id = _seed(delegation_db, tmp_path / "repo", vcs_type="plain")
    monkeypatch.setattr(delegation, "_CHILD_SESSIONS", set())
    runtime = StubRuntime()

    result = await _delegate_call(
        runtime=runtime,
        db=delegation_db,
        project_id=project_id,
        parent_session_id=session_id,
        workspace=tmp_path / "repo",
        config=deleg_config(worktree_isolation=True),
        paths=AppPaths(str(tmp_path / "home")),
    )

    # 回落项目目录，且结果里写明原因（不静默）。
    assert runtime.specs[0].working_directory == str(tmp_path / "repo")
    assert "不是 git 仓" in result.worktree_note
    assert result.as_dict()["worktree_note"] == result.worktree_note
