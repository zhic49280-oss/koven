"""P3-03 行为测试：``LocalAgentRuntime`` + ``LocalWorkerLoop``（真实 DB，不 mock 被测函数）。

覆盖验收清单：

1. 第 2 轮 steer 带图片 → 第 3 轮真实请求里出现 image block（type/source/base64）；
2. 35 轮大工具输出 → 触发剪枝、``Contract`` 段逐字保留、未超窗口；
3. 剪枝后已低于阈值 → 压缩日志只有 ``started → pruned → committed``，零摘要；
4. 超过 ``max_turns`` → ``status='fused'``；
5. 取消 → 任务退出、子进程集合清空、无 ``started`` 遗留；
6. 模拟崩溃 → 重启后孤儿被清且消息未被半改；
7. ``max_concurrent=1`` → 第二个 worker 排队而非并行；
8. 协议/迁移/超时 三个补充用例。

全部数据落在仓库内 ``.tmp/worker-loop-home``，绝不写用户目录。
"""

from __future__ import annotations

import asyncio
import base64
import copy
import inspect
import json
import shutil
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator, Mapping, Sequence

import pytest

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.migrations import MIGRATIONS
from dev_swarm.providers.types import NormalizedChunk, TokenUsage
from dev_swarm.roles.profiles import RoleProfile, default_profile
from dev_swarm.runtime.agent_runtime import LocalAgentRuntime
from dev_swarm.runtime.interfaces import (
    AgentRuntime,
    AttachmentRef,
    SteerPayload,
    ToolExecutionResult,
    ToolInvocation,
    WorkerResult,
    WorkerTaskSpec,
)
from dev_swarm.runtime.worker_loop import (
    ARCHIVED_TEMPLATE,
    CompactionPolicy,
    LocalWorkerLoop,
    cleanup_worktree_processes,
)
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
DB_HOME = REPO_ROOT / ".tmp" / "worker-loop-home"

CONTRACT = (
    "## Contract\n"
    "- 必须保持 `npm run check` 与 `npm run build` 全绿\n"
    "- 逐字保留条款：不得改写 OrdersRepository 的返回类型\n"
    "- 完成前必须跑真实 pytest 并贴输出\n"
)

PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


# ---------------------------------------------------------------------------
# 夹具与替身
# ---------------------------------------------------------------------------


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch) -> Iterator[SwarmDB]:
    shutil.rmtree(DB_HOME, ignore_errors=True)
    DB_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(DB_HOME))
    database = SwarmDB(AppPaths().db_path)
    try:
        yield database
    finally:
        database.close()
        shutil.rmtree(DB_HOME, ignore_errors=True)


@pytest.fixture()
def session(db: SwarmDB) -> str:
    project = db.create_project(name="p3-03", root_path=str(DB_HOME / "repo"))
    created = db.create_session(project_id=project["id"], title="worker loop")
    return str(created["id"])


class ScriptedGateway:
    """按脚本产出 ``NormalizedChunk`` 的假网关（记录每次真实请求的 messages）。"""

    def __init__(self, handler: Any) -> None:
        self.handler = handler  # (call_index, messages) -> dict | Awaitable[dict]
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
        prompt_tokens = int(step.get("prompt_tokens") or 0)
        if prompt_tokens:
            yield NormalizedChunk(
                kind="usage",
                usage=TokenUsage(prompt_tokens=prompt_tokens, completion_tokens=len(text) // 4),
            )


class RecordingExecutor:
    """真工具执行器替身：返回可配置长度输出，并登记 ``child_pids``。"""

    def __init__(
        self,
        *,
        huge_args_key: str = "huge",
        huge_size: int = 40_000,
        small_size: int = 24,
        child_pids: tuple[int, ...] = (),
        on_call: Any = None,
    ) -> None:
        self.huge_args_key = huge_args_key
        self.huge_size = huge_size
        self.small_size = small_size
        self.child_pids = child_pids
        self.on_call = on_call
        self.calls: list[ToolInvocation] = []

    def tool_definitions(self) -> list[Mapping[str, Any]]:
        return [{"type": "function", "function": {"name": "read_file"}}]

    async def execute(
        self,
        invocation: ToolInvocation,
        *,
        worker_id: str,
        working_directory: str,
    ) -> ToolExecutionResult:
        self.calls.append(invocation)
        huge = self.huge_args_key in str(dict(invocation.arguments).get("path") or "")
        size = self.huge_size if huge else self.small_size
        if self.on_call is not None:
            result = self.on_call(len(self.calls))
            if inspect.isawaitable(result):
                await result
        return ToolExecutionResult(
            tool_name=invocation.tool_name,
            ok=True,
            content="R" * size,
            child_pids=self.child_pids,
        )


class CrashAfterStartDB:
    """在 ``started → pruned`` 之间抛异常，模拟压缩中途进程猝死。"""

    def __init__(self, db: SwarmDB) -> None:
        self._db = db

    def __getattr__(self, name: str) -> Any:
        return getattr(self._db, name)

    def advance_compaction_run(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("simulated crash after started")


def profile_for(role: str = "backend", **overrides: Any) -> RoleProfile:
    data = default_profile(role).model_dump(mode="json")
    data.update(overrides)
    data["role"] = role
    return RoleProfile.model_validate(data)


def make_spec(session_id: str, **overrides: Any) -> WorkerTaskSpec:
    values: dict[str, Any] = {
        "session_id": session_id,
        "run_id": "run-1",
        "card_id": "card-1",
        "role": "backend",
        "goal": "实现 P3-03 的 Worker 循环",
        "system_context": "你是后端工程师。\n\n" + CONTRACT,
        "working_directory": str(DB_HOME / "repo"),
        "provider_id": "fake",
        "model": "fake-model",
        "project_id": "proj-1",
        "pressure_threshold": 0.8,
        "worker_id": "wk_test",
    }
    values.update(overrides)
    return WorkerTaskSpec(**values)


def compaction_rows(db: SwarmDB, session_id: str) -> list[dict[str, Any]]:
    rows = db.connection.execute(
        "SELECT * FROM compaction_runs WHERE session_id = ? ORDER BY id ASC", (session_id,)
    ).fetchall()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# 1. 实时图文 steer
# ---------------------------------------------------------------------------


async def test_image_steer_injected_at_turn2_appears_as_image_block_in_turn3(db: SwarmDB, session: str) -> None:
    image_path = DB_HOME / "steer.png"
    image_path.write_bytes(PNG_BYTES)
    second_turn_started = asyncio.Event()
    steer_queued = asyncio.Event()

    async def handler(index: int, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        if index == 0:
            return {"text": "turn1", "tool_calls": [{"id": "c1", "name": "read_file", "args": {"path": "a"}}]}
        if index == 1:
            second_turn_started.set()
            await steer_queued.wait()  # 让测试在“本轮进行中”注入 steer
            return {"text": "turn2", "tool_calls": [{"id": "c2", "name": "read_file", "args": {"path": "b"}}]}
        return {"text": "all done"}

    gateway = ScriptedGateway(handler)
    runtime = LocalAgentRuntime(
        gateway,
        db=db,
        profiles={"backend": profile_for(max_concurrent=2, max_turns=6)},
    )
    spec = make_spec(session, worker_id="wk_img")
    task = asyncio.create_task(runtime.run(spec))
    await asyncio.wait_for(second_turn_started.wait(), timeout=5)

    ref = AttachmentRef(id="att-1", mime_type="image/png", local_path=str(image_path), width=1, height=1)
    assert await runtime.steer("wk_img", SteerPayload(text="看看这张报错截图", attachments=(ref,))) is True
    steer_queued.set()

    result = await asyncio.wait_for(task, timeout=10)
    assert result.status == "succeeded"
    assert len(gateway.requests) >= 3

    # 第 2 轮请求还没有图片（steer 是在第 2 轮中途注入的）
    assert not _image_blocks(gateway.requests[1])

    third = gateway.requests[2]
    blocks = _image_blocks(third)
    assert len(blocks) == 1, f"第 3 轮没拿到图片块：{json.dumps(third, ensure_ascii=False)[:800]}"
    block = blocks[0]
    assert block["type"] == "image"
    assert block["source"]["type"] == "base64"
    assert block["source"]["media_type"] == "image/png"
    assert base64.b64decode(block["source"]["data"]) == PNG_BYTES
    assert any("看看这张报错截图" in str(item.get("text") or "") for item in third[-1]["content"])


def _image_blocks(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            found.extend(block for block in content if isinstance(block, dict) and block.get("type") == "image")
    return found


# ---------------------------------------------------------------------------
# 2. 35 轮大输出：剪枝 + Contract 逐字保留 + 不超窗口
# ---------------------------------------------------------------------------


async def test_35_turns_big_tool_output_prunes_and_keeps_contract(db: SwarmDB, session: str) -> None:
    total_turns = 35

    def handler(index: int, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        if index < total_turns:
            return {
                "text": f"step {index}",
                "tool_calls": [{"id": f"c{index}", "name": "read_file", "args": {"path": f"src/f{index}.ts"}}],
            }
        return {"text": "task complete"}

    gateway = ScriptedGateway(handler)
    executor = RecordingExecutor(huge_size=3_000, small_size=3_000)
    runtime = LocalAgentRuntime(
        gateway,
        db=db,
        profiles={"backend": profile_for(max_concurrent=1, max_turns=40)},
        tool_executor_factory=lambda spec: executor,
        policy=CompactionPolicy(),
    )
    spec = make_spec(session, worker_id="wk_long", context_window=8_000, max_turns=40)
    result = await asyncio.wait_for(runtime.run(spec), timeout=60)

    assert result.status == "succeeded"
    assert len(executor.calls) == total_turns  # 35 轮真实大工具输出
    assert result.turns == total_turns + 1  # 35 轮工具 + 1 轮收尾

    loop = runtime.worker_loop("wk_long")
    assert loop is not None
    # 剪枝真的发生过：占位符存在，且 Contract 段逐字仍在
    rendered = json.dumps(loop.messages, ensure_ascii=False)
    assert "[Archived output -> ev-" in rendered
    assert loop.messages[0]["content"].endswith(CONTRACT)  # Contract 逐字未动
    assert loop.messages[1]["role"] == "user" and "## Goal" in loop.messages[1]["content"]
    # 未超窗口
    assert loop.last_measurement is not None
    assert loop.last_measurement.total_tokens <= 8_000
    assert loop.pressure <= 1.0
    # 压缩日志：至少一次 committed，且没有遗留 started
    rows = compaction_rows(db, session)
    assert rows, "35 轮必然触发压缩，compaction_runs 不能为空"
    assert all(row["stage"] in ("committed", "failed") for row in rows)
    assert all(row["ended_at"] is not None for row in rows)


# ---------------------------------------------------------------------------
# 3. 剪枝后已低于阈值 → 不再折叠/摘要（零多余模型调用）
# ---------------------------------------------------------------------------


async def test_prune_suffices_so_no_summarized_or_handoff_stage(db: SwarmDB, session: str) -> None:
    def handler(index: int, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        if index == 0:
            return {
                "text": "parallel reads",
                "tool_calls": [
                    {"id": "huge", "name": "read_file", "args": {"path": "huge.txt"}},
                    {"id": "s1", "name": "read_file", "args": {"path": "small1.txt"}},
                    {"id": "s2", "name": "read_file", "args": {"path": "small2.txt"}},
                    {"id": "s3", "name": "read_file", "args": {"path": "small3.txt"}},
                ],
            }
        return {"text": "done"}

    gateway = ScriptedGateway(handler)
    executor = RecordingExecutor(huge_args_key="huge", huge_size=40_000, small_size=20)
    runtime = LocalAgentRuntime(
        gateway,
        db=db,
        profiles={"backend": profile_for(max_concurrent=1, max_turns=5)},
        tool_executor_factory=lambda spec: executor,
    )
    spec = make_spec(session, worker_id="wk_prune", context_window=8_000, max_turns=5)
    result = await asyncio.wait_for(runtime.run(spec), timeout=30)

    assert result.status == "succeeded"
    loop = runtime.worker_loop("wk_prune")
    assert loop is not None
    assert loop.handoff_calls == 0
    assert len(loop.outcomes) == 1
    outcome = loop.outcomes[0]
    assert outcome.pressure_before >= 0.8
    assert outcome.pressure_after < 0.8, (outcome.pressure_before, outcome.pressure_after)
    assert outcome.stages == ("started", "pruned", "committed")
    assert outcome.freed_tokens > 0

    rows = compaction_rows(db, session)
    assert len(rows) == 1
    row = rows[0]
    assert row["stage"] == "committed"
    meta = json.loads(row["meta_json"])
    assert [step["stage"] for step in meta["transitions"]] == ["started", "pruned", "committed"]
    # 没有任何 summarized / handoff 痕迹：证明没多花钱
    assert row["freed_tokens"] > 0
    assert "summarized" not in [step["stage"] for step in meta["transitions"]]
    assert gateway.requests and len(gateway.requests) == 2  # 1 轮工具 + 1 轮收尾，无摘要调用


# ---------------------------------------------------------------------------
# 4. max_turns 熔断
# ---------------------------------------------------------------------------


async def test_max_turns_fuse_returns_fused(db: SwarmDB, session: str) -> None:
    def handler(index: int, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        return {
            "text": f"loop {index}",
            "tool_calls": [{"id": f"c{index}", "name": "read_file", "args": {"path": "x"}}],
        }

    gateway = ScriptedGateway(handler)
    runtime = LocalAgentRuntime(
        gateway,
        db=db,
        profiles={"backend": profile_for(max_concurrent=1, max_turns=3)},
        tool_executor_factory=lambda spec: RecordingExecutor(),
    )
    result = await asyncio.wait_for(runtime.run(make_spec(session, worker_id="wk_fuse")), timeout=20)

    assert result.status == "fused"
    assert result.turns == 3
    assert result.error_code == "MAX_TURNS"
    assert len(gateway.requests) == 3


# ---------------------------------------------------------------------------
# 5. 取消：任务退出、子进程清空、无 started 残留
# ---------------------------------------------------------------------------


async def test_cancel_closes_compaction_run_and_kills_child_pids(db: SwarmDB, session: str) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    async def observer(stage: str, info: Mapping[str, Any]) -> None:
        if stage == "started":
            started.set()
            await release.wait()  # 卡在压缩中途，等待测试取消

    def handler(index: int, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        if index == 0:
            return {
                "text": "parallel reads",
                "tool_calls": [
                    {"id": "huge", "name": "read_file", "args": {"path": "huge.txt"}},
                    {"id": "s1", "name": "read_file", "args": {"path": "a"}},
                    {"id": "s2", "name": "read_file", "args": {"path": "b"}},
                    {"id": "s3", "name": "read_file", "args": {"path": "c"}},
                ],
            }
        return {"text": "never reached in time"}

    gateway = ScriptedGateway(handler)
    executor = RecordingExecutor(huge_size=40_000, small_size=16, child_pids=(4242, 4243))
    killed: list[int] = []
    finished: list[tuple[WorkerResult, Mapping[str, Any]]] = []
    runtime = LocalAgentRuntime(
        gateway,
        db=db,
        profiles={"backend": profile_for(max_concurrent=1, max_turns=10)},
        tool_executor_factory=lambda spec: executor,
        on_compaction_stage=observer,
        process_killer=lambda pid: (killed.append(pid) or True),
        on_worker_finished=lambda result, info: finished.append((result, info)),
    )
    spec = make_spec(session, worker_id="wk_cancel", context_window=8_000, max_turns=10)
    task = asyncio.create_task(runtime.run(spec))
    await asyncio.wait_for(started.wait(), timeout=5)

    loop = runtime.worker_loop("wk_cancel")
    assert loop is not None
    assert loop.processes.snapshot() == (4242, 4243)
    before_len = len(loop.messages)

    assert await runtime.cancel("wk_cancel") is True
    result = await asyncio.wait_for(task, timeout=10)

    assert result.status == "cancelled"
    assert len(loop.messages) == before_len  # 压缩中途取消：消息回滚，不能半折叠
    assert len(loop.processes) == 0
    assert set(killed) == {4242, 4243}
    assert finished and finished[-1][1]["pids"] and set(finished[-1][1]["killed"]) == {4242, 4243}

    rows = compaction_rows(db, session)
    assert rows
    assert all(row["stage"] != "started" for row in rows)
    assert rows[-1]["stage"] == "failed"
    assert rows[-1]["error_code"] == "CANCELLED"
    assert rows[-1]["ended_at"] is not None


# ---------------------------------------------------------------------------
# 6. 压缩中途崩溃：消息不半改；重启清孤儿
# ---------------------------------------------------------------------------


async def test_crash_after_started_leaves_messages_intact_and_restart_reaps_orphan(
    db: SwarmDB, session: str
) -> None:
    turn1_done = asyncio.Event()

    async def on_tool_call(count: int) -> None:
        if count == 4:
            turn1_done.set()

    def handler(index: int, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        if index == 0:
            return {
                "text": "reads",
                "tool_calls": [
                    {"id": "huge", "name": "read_file", "args": {"path": "huge.txt"}},
                    {"id": "s1", "name": "read_file", "args": {"path": "a"}},
                    {"id": "s2", "name": "read_file", "args": {"path": "b"}},
                    {"id": "s3", "name": "read_file", "args": {"path": "c"}},
                ],
            }
        return {"text": "should not be reached"}

    gateway = ScriptedGateway(handler)
    executor = RecordingExecutor(huge_size=40_000, small_size=16, on_call=on_tool_call)
    crashy = CrashAfterStartDB(db)
    runtime = LocalAgentRuntime(
        gateway,
        db=crashy,
        profiles={"backend": profile_for(max_concurrent=1, max_turns=5)},
        tool_executor_factory=lambda spec: executor,
    )
    spec = make_spec(session, worker_id="wk_crash", context_window=8_000, max_turns=5)
    task = asyncio.create_task(runtime.run(spec))
    await asyncio.wait_for(turn1_done.wait(), timeout=5)
    loop = runtime.worker_loop("wk_crash")
    assert loop is not None
    before = copy.deepcopy(loop.messages)

    result = await asyncio.wait_for(task, timeout=20)
    assert result.status == "failed"
    assert loop.messages == before  # 半折叠会被这里抓住
    rows = compaction_rows(db, session)
    assert len(rows) == 1 and rows[0]["stage"] == "failed"
    assert rows[0]["error_code"] == "RUNTIMEERROR"

    # 模拟 kill -9 留下的孤儿锁（>10min）：新进程启动时清成 failed
    orphan_id = db.start_compaction_run(
        session_id=session,
        meta={"worker_id": "wk_dead"},
        now=time.time() - 3_600,
    )
    fresh = LocalAgentRuntime(gateway, db=db, profiles={"backend": profile_for()})
    reaped = await fresh.startup()
    assert [row["id"] for row in reaped] == [orphan_id]
    orphan = db.connection.execute(
        "SELECT stage, ended_at, error_code FROM compaction_runs WHERE id = ?", (orphan_id,)
    ).fetchone()
    assert orphan["stage"] == "failed"
    assert orphan["ended_at"] is not None
    assert orphan["error_code"] == "ORPHANED"
    assert db.list_orphan_compaction_runs() == []


# ---------------------------------------------------------------------------
# 7. 并发上限：max_concurrent=1 → 第二个排队
# ---------------------------------------------------------------------------


async def test_max_concurrent_one_queues_second_worker(db: SwarmDB, session: str) -> None:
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
        db=db,
        profiles={"backend": profile_for(max_concurrent=1, max_turns=2)},
    )
    first = asyncio.create_task(runtime.run(make_spec(session, worker_id="wk_a", card_id="card-a")))
    await asyncio.wait_for(first_running.wait(), timeout=5)

    second = asyncio.create_task(runtime.run(make_spec(session, worker_id="wk_b", card_id="card-b")))
    for _ in range(50):
        if runtime.worker_status("wk_b") == "queued":
            break
        await asyncio.sleep(0.01)

    assert runtime.worker_status("wk_a") == "running"
    assert runtime.worker_status("wk_b") == "queued"
    assert runtime.running_count() == 1
    assert len(gateway.requests) == 1, "max_concurrent=1 时第二个 worker 不得并行发请求"

    release.set()
    first_result, second_result = await asyncio.wait_for(asyncio.gather(first, second), timeout=15)
    assert first_result.status == "succeeded"
    assert second_result.status == "succeeded"
    assert len(gateway.requests) == 2
    assert runtime.worker_status("wk_b") == "succeeded"


# ---------------------------------------------------------------------------
# 8. 协议 / 迁移 / 超时
# ---------------------------------------------------------------------------


def test_runtime_satisfies_protocol_and_worker_result_shape() -> None:
    runtime = LocalAgentRuntime(ScriptedGateway(lambda index, messages: {"text": "x"}))
    assert isinstance(runtime, AgentRuntime)
    result = WorkerResult(status="succeeded")
    assert (result.turns, result.tokens, result.error_code, result.output) == (0, 0, "", "")
    with pytest.raises(ValueError):
        AttachmentRef(id="", mime_type="image/png", local_path="x")
    with pytest.raises(ValueError):
        AttachmentRef(id="a", mime_type="text/plain", local_path="x")


def test_migration_v7_is_latest_and_keeps_compaction_runs_table(db: SwarmDB) -> None:
    # 沿用「最新版本 = 代码最大值」的断言；不写死版本号，追加迁移不需要改这里。
    assert db.schema_version == max(version for version, _sql, _desc in MIGRATIONS) >= 7
    columns = {
        row["name"] for row in db.connection.execute("PRAGMA table_info('compaction_runs')").fetchall()
    }
    assert {
        "id",
        "session_id",
        "run_id",
        "wave_no",
        "reason",
        "stage",
        "shadowed_from_seq",
        "shadowed_to_seq",
        "freed_tokens",
        "started_at",
        "ended_at",
        "error_code",
        "meta_json",
    } <= columns
    # 非法阶段推进必须被拒绝（写前日志不能自欺）
    run_id = db.start_compaction_run(session_id="sess-x")
    with pytest.raises(ValueError):
        db.advance_compaction_run(run_id, "committed")
    with pytest.raises(ValueError):
        db.finish_compaction_run(run_id, stage="failed", error_code="")
    db.advance_compaction_run(run_id, "pruned", freed_tokens=5)
    done = db.finish_compaction_run(run_id, stage="committed")
    assert done["stage"] == "committed"
    assert [step["stage"] for step in done["meta"]["transitions"]] == ["started", "pruned", "committed"]


async def test_timeout_returns_timed_out_and_cleans_up(db: SwarmDB, session: str) -> None:
    async def handler(index: int, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        await asyncio.sleep(30)
        return {"text": "never"}

    gateway = ScriptedGateway(handler)
    killed: list[int] = []
    finished: list[tuple[WorkerResult, Mapping[str, Any]]] = []
    runtime = LocalAgentRuntime(
        gateway,
        db=db,
        profiles={"backend": profile_for(max_concurrent=1, max_turns=5)},
        process_killer=lambda pid: (killed.append(pid) or True),
        on_worker_finished=lambda result, info: finished.append((result, info)),
    )
    spec = make_spec(session, worker_id="wk_slow", timeout_seconds=1)
    started_at = time.monotonic()
    result = await asyncio.wait_for(runtime.run(spec), timeout=10)
    elapsed = time.monotonic() - started_at

    assert result.status == "timed_out"
    assert result.error_code == "WORKER_TIMEOUT"
    assert elapsed < 5
    assert finished and finished[-1][1]["reason"] == "timed_out"
    loop = runtime.worker_loop("wk_slow")
    assert loop is not None and len(loop.processes) == 0
    assert compaction_rows(db, session) == []


def test_cleanup_worktree_processes_only_touches_given_pids() -> None:
    killed: list[int] = []
    result = cleanup_worktree_processes([0, -1, 42, 42, 7], killer=lambda pid: (killed.append(pid) or pid == 42))
    assert result == [42]
    assert killed == [7, 42]
