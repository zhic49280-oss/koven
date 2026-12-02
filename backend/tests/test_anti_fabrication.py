"""P3-04 验收：Anti-Fabrication Gate + ControllerLoop 证据门禁与唤醒竞速。

全部使用真 ``SwarmDB`` + ``FakeAgentRuntime`` + 脚本化 ``ScriptedBrain``，不 mock 被测函数：

1. 编造 ``ev-fake999`` → 拦截（``FABRICATED_EVIDENCE``）并给出可重试原因；
2. 真实 ``evidence_records`` 编号 → 放行；
3. 引用未读文件 → 告警但不拦（``UNREAD_PATH``）；
4. 无任何引用 → 直接通过；
5. 总控补调工具后重提 → 第二轮通过，且编造内容不进 ``chat_turns``；
6. 审计模式总控不得派发子成员（``AUDIT_MODE_READONLY``）；
7. ``llm.delta`` 只进环形缓冲，收尾才落一条 ``chat_turns``；
8. Wave settled 信号能打断总控流且不丢。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from dev_swarm.core.db import SwarmDB
from dev_swarm.runtime.anti_fabrication import (
    FABRICATED_EVIDENCE,
    UNREAD_PATH,
    AntiFabricationGate,
)
from dev_swarm.runtime.controller_loop import ControllerChunk, ControllerLoop

from fakes import FakeAgentRuntime
from orchestrator_support import (
    ScriptedBrain,
    make_orchestrator,
    make_project_session,
    open_db,
)

REAL_EVIDENCE = "ev-abc12345"


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    home = tmp_path / "home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(home))
    db = open_db(home)
    runtime = FakeAgentRuntime(project_id="proj-gate")
    root = tmp_path / "repo"
    root.mkdir()
    ctx = make_project_session(db, root)
    orch = make_orchestrator(db, runtime, home=home, repo_root=str(root))
    session = str(ctx["session"]["id"])
    try:
        yield SimpleNamespace(db=db, runtime=runtime, orch=orch, session=session, project=ctx["project"], root=root, home=home)
    finally:
        db.close()


def _seed_run(env: SimpleNamespace, *, mode: str = "collab") -> tuple[dict, dict]:
    created = env.orch.init_run(
        {
            "session_id": env.session,
            "title": "Gate Run",
            "goal": "verify evidence",
            "mode": mode,
            "cards": [{"role": "backend", "title": "API", "goal": "Build API", "wave": 1}],
        }
    )
    run = created["run"]
    card = env.db.list_cards(env.session, run_id=run["id"])[0]
    return run, card


def _seed_evidence(env: SimpleNamespace, run: dict, card: dict, *, evidence_id: str = REAL_EVIDENCE) -> dict:
    return env.db.add_evidence(
        session_id=env.session,
        run_id=run["id"],
        card_id=card["id"],
        actor_role="backend",
        kind="test_suite",
        command="pytest -q",
        exit_code=0,
        output_excerpt="37 passed",
        evidence_id=evidence_id,
    )


# ---------------------------------------------------------------------------
# 1~4：Gate 本体的四类判定
# ---------------------------------------------------------------------------


def test_gate_blocks_fabricated_evidence(env: SimpleNamespace) -> None:
    run, card = _seed_run(env)
    result = AntiFabricationGate(env.db).check(
        session_id=env.session,
        run_id=run["id"],
        text="已跑完全量测试，全部通过（ev-fake999），可以合并。",
    )
    assert result.ok is False
    assert result.code == FABRICATED_EVIDENCE
    assert result.evidence_refs == ("ev-fake999",)
    assert any(v.ref == "ev-fake999" for v in result.violations)
    assert "ev-fake999" in result.retry_prompt
    assert "禁止编造" in result.retry_prompt
    assert card["id"]  # 仅为可读性，确认真实卡存在


def test_gate_accepts_real_evidence(env: SimpleNamespace) -> None:
    run, card = _seed_run(env)
    evidence = _seed_evidence(env, run, card)
    result = AntiFabricationGate(env.db).check(
        session_id=env.session,
        run_id=run["id"],
        text=f"`pytest -q` exit 0，证据 {evidence['id']}。",
    )
    assert result.ok is True and result.code == ""
    assert result.evidence_refs == (REAL_EVIDENCE,)
    assert result.violations == ()


def test_gate_warns_on_unread_path_but_allows(env: SimpleNamespace) -> None:
    run, card = _seed_run(env)
    env.db.upsert_context_anchor(
        session_id=env.session,
        anchor_type="file",
        target_path="backend/dev_swarm/core/db.py",
        content_sha256="0" * 64,
        status="fresh",
    )
    gate = AntiFabricationGate(env.db)
    read = gate.check(session_id=env.session, run_id=run["id"], text="已确认 `backend/dev_swarm/core/db.py:120` 的分支。")
    assert read.ok is True and read.warnings == ()

    unread = gate.check(session_id=env.session, run_id=run["id"], text="已确认 `backend/dev_swarm/api/orders.py` 的 500 分支。")
    assert unread.ok is True
    assert any(w.code == UNREAD_PATH and "orders.py" in w.ref for w in unread.warnings)


def test_gate_passes_without_any_citation(env: SimpleNamespace) -> None:
    run, _card = _seed_run(env)
    result = AntiFabricationGate(env.db).check(session_id=env.session, run_id=run["id"], text="我先读一下合约，请稍等。")
    assert result.ok is True
    assert result.evidence_refs == () and result.path_refs == ()
    assert result.violations == ()


# ---------------------------------------------------------------------------
# 5~8：ControllerLoop 集成
# ---------------------------------------------------------------------------


async def test_controller_retries_after_fabricated_reply_then_persists_clean_turn(env: SimpleNamespace) -> None:
    run, card = _seed_run(env)
    real = _seed_evidence(env, run, card)
    brain = ScriptedBrain(
        [
            [ControllerChunk(text="全量测试全部通过（ev-fake999），可以合并。")],
            [ControllerChunk(text=f"复核后确认：`pytest -q` exit 0（{real['id']}），可以合并。")],
        ]
    )
    loop = ControllerLoop(env.orch, env.runtime, env.db, brain=brain)

    turn = await loop.run_turn(env.session, "汇报验收结论", run_id=run["id"])

    assert turn.blocked is False and turn.rounds == 2
    assert turn.gate is not None and turn.gate.ok is True
    assert "ev-fake999" not in turn.final_text and real["id"] in turn.final_text
    # 第二轮请求里必须带着可重试提示（说明是补调后重提，而不是直接放行）
    second_round_text = "\n".join(str(m.get("content") or "") for m in brain.calls[1]["messages"])
    assert "ev-fake999" in second_round_text and "禁止编造" in second_round_text
    turns = env.db.list_turns(env.session)
    assert len(turns) == 1 and turns[0]["role"] == "architect"
    assert "ev-fake999" not in turns[0]["content"]


async def test_controller_blocks_when_fabrication_repeats(env: SimpleNamespace) -> None:
    run, _card = _seed_run(env)
    brain = ScriptedBrain([[ControllerChunk(text="测试通过（ev-fake999）。")] for _ in range(6)])
    loop = ControllerLoop(env.orch, env.runtime, env.db, brain=brain, max_gate_retries=2)

    turn = await loop.run_turn(env.session, "汇报", run_id=run["id"])

    assert turn.blocked is True and turn.reason == FABRICATED_EVIDENCE
    assert env.db.list_turns(env.session) == []  # 编造内容绝不落库
    assert env.db.get_run(env.session, run["id"])["phase"] != "completed"


async def test_controller_audit_mode_refuses_dispatch_and_launches_no_worker(env: SimpleNamespace) -> None:
    brain = ScriptedBrain(
        [
            [
                ControllerChunk(tool_name="devswarm_dispatch_wave", tool_args={"wave": 1}, call_id="c1"),
                ControllerChunk(text="审计结论：只读检查完成，未派发任何子成员。"),
            ]
        ]
    )
    loop = ControllerLoop(env.orch, env.runtime, env.db, brain=brain)

    turn = await loop.run_turn(env.session, "/audit 只读审查这个仓库")

    assert turn.mode == "audit"
    dispatch_call = next(call for call in turn.tool_calls if call["name"] == "devswarm_dispatch_wave")
    assert dispatch_call["ok"] is False
    assert "AUDIT_MODE_READONLY" in str(dispatch_call["result"].get("error"))
    assert env.runtime.run_specs == []  # 一个子成员都没被拉起
    assert env.db.list_cards(env.session) == []


async def test_controller_streams_into_ring_buffer_and_persists_once(env: SimpleNamespace) -> None:
    run, card = _seed_run(env)
    real = _seed_evidence(env, run, card)
    events: list[tuple[str, dict]] = []
    brain = ScriptedBrain(
        [
            [
                ControllerChunk(text="正在核对证据…"),
                ControllerChunk(text=f"核验完成：见 {real['id']}。"),
            ]
        ]
    )
    loop = ControllerLoop(
        env.orch, env.runtime, env.db, brain=brain, event_sink=lambda name, payload: events.append((name, payload))
    )

    turn = await loop.run_turn(env.session, "核对", run_id=run["id"])

    # 流式分片只在内存环形缓冲 + WS 事件里，DB 只有收尾一条 turn
    assert "正在核对证据…" in loop.ring_text()
    assert [name for name, _ in events if name == "llm.delta"]
    turns = env.db.list_turns(env.session)
    assert len(turns) == 1
    assert "正在核对证据…" not in turns[0]["content"] or turn.final_text.endswith("核验完成：见 " + real["id"] + "。")
    assert turns[0]["token_count"] > 0


async def test_controller_settles_llm_requests_into_cost_ledger_and_watermark(env: SimpleNamespace) -> None:
    """每轮结束用 ``llm_requests`` 增量聚合写 ``cost_ledger`` 并抬高 token 水位。"""

    run, card = _seed_run(env)
    real = _seed_evidence(env, run, card)
    env.db.add_llm_request(
        session_id=env.session,
        run_id=run["id"],
        card_id=card["id"],
        provider="openai",
        model="gpt-4o",
        purpose="chat",
        prompt_tokens=1000,
        completion_tokens=500,
    )
    brain = ScriptedBrain([[ControllerChunk(text=f"核验完成，证据 {real['id']}。")]])
    loop = ControllerLoop(env.orch, env.runtime, env.db, brain=brain)

    turn = await loop.run_turn(env.session, "结账", run_id=run["id"])

    assert turn.accounting["requests"] == 1
    assert turn.accounting["input_tokens"] == 1000 and turn.accounting["output_tokens"] == 500
    assert turn.accounting["cost_usd"] > 0
    assert turn.token_watermark > 0
    run_row = env.db.get_run(env.session, run["id"])
    assert run_row["estimated_cost_usd"] > 0
    ledger = env.db.connection.execute(
        "SELECT COUNT(*) FROM cost_ledger WHERE session_id = ? AND run_id = ?", (env.session, run["id"])
    ).fetchone()[0]
    assert ledger == 1
    assert loop._last_llm_request_id > 0

    # 同一循环实例的第二轮没有新的 llm_requests → 增量聚合不重复记账
    brain.rounds.append([ControllerChunk(text="没有新请求的一轮。")])
    turn2 = await loop.run_turn(env.session, "再看一次", run_id=run["id"])
    assert turn2.accounting["requests"] == 0
    ledger_after = env.db.connection.execute(
        "SELECT COUNT(*) FROM cost_ledger WHERE session_id = ? AND run_id = ?", (env.session, run["id"])
    ).fetchone()[0]
    assert ledger_after == 1  # 增量水位生效：不是每轮/每分片一条


async def test_wave_settled_signal_interrupts_controller_turn_without_loss(env: SimpleNamespace) -> None:
    run, _card = _seed_run(env)
    # 预置一条 wave settled 唤醒：总控在下一轮必须先看到它。
    env.orch._enqueue_wake(run, wave=1, text="Wave 1 settled：done=1 blocked=0。", kind="wave_settled")
    brain = ScriptedBrain(
        [
            [ControllerChunk(text="收到唤醒，先推进 wave。")],
            [ControllerChunk(text="Wave 已推进，等待下一次结算。")],
        ]
    )
    loop = ControllerLoop(env.orch, env.runtime, env.db, brain=brain)

    turn = await loop.run_turn(env.session, "继续", run_id=run["id"])

    assert any("Wave 1 settled" in text for text in turn.wakes)
    assert turn.blocked is False
    assert env.orch.pending_wakes() == []  # 信号被消费且没有被丢弃（进入了对话）

    # 竞速路径：模型流进行中到达的唤醒会打断本轮（不是等模型全部输出完才处理）。
    class WakeDuringStreamBrain:
        def __init__(self, orch: Any, run: dict, key: str) -> None:
            self.orch = orch
            self.run = run
            self.key = key
            self.calls: list[list[dict[str, Any]]] = []

        async def stream(self, *, session_id: str, messages, tools):
            self.calls.append([dict(m) for m in messages])
            if len(self.calls) == 1:
                yield ControllerChunk(text="第一段：正在分析。")
                # 模型流还没结束就把 wave settled 信号投进队列 → 必须打断本轮。
                self.orch._enqueue_wake(self.run, wave=2, text="Wave 2 settled：blocked=1。", kind="wave_settled")
                await asyncio.sleep(0.05)
                yield ControllerChunk(text="第一段结束。")
            else:
                yield ControllerChunk(text="收到 wave2 唤醒，已转述给用户。")

    slow_brain = WakeDuringStreamBrain(env.orch, run, str(run.get("controller_session_key") or env.session))
    loop2 = ControllerLoop(env.orch, env.runtime, env.db, brain=slow_brain)
    turn2 = await loop2.run_turn(env.session, "继续", run_id=run["id"])
    assert any("Wave 2 settled" in text for text in turn2.wakes)
    assert len(slow_brain.calls) == 2
    second_call = "\n".join(str(m.get("content") or "") for m in slow_brain.calls[1])
    assert "Wave 2 settled" in second_call
