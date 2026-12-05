"""压缩接线：``worker_loop`` 的阈值/保留轮数来自 config，真实调用 ``fold_session``。

覆盖两个分支：

1. 超预算：``fold_session`` 被调用，参数（threshold / keep / context_window）
   来自 ``config.compression`` 与真实窗口；
2. 未超预算：不触发压缩，``compaction_runs`` 一行都不写（含直接调用
   ``fold_session`` 时它自己的 ``folded=False`` 保证）。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from koven.core.db import SwarmDB
from koven.runtime.interfaces import WorkerTaskSpec
from koven.runtime.worker_loop import LocalWorkerLoop, WorkerBudget
import koven.runtime.worker_loop as worker_loop


@pytest.fixture()
def db(tmp_path: Path) -> SwarmDB:
    database = SwarmDB(tmp_path / "koven.db")
    try:
        yield database
    finally:
        database.close()


@pytest.fixture()
def session(db: SwarmDB, tmp_path: Path) -> str:
    project = db.create_project(name="compaction", root_path=str(tmp_path / "repo"))
    created = db.create_session(project_id=project["id"], title="compaction wiring")
    return str(created["id"])


def make_spec(session_id: str, tmp_path: Path) -> WorkerTaskSpec:
    return WorkerTaskSpec(
        session_id=session_id,
        run_id="run-1",
        card_id="card-1",
        role="backend",
        goal="验证压缩接线",
        system_context="你是后端工程师。",
        working_directory=str(tmp_path),
    )


def make_loop(
    db: SwarmDB,
    session_id: str,
    tmp_path: Path,
    *,
    ratio: float,
    keep: int,
    window: int,
) -> LocalWorkerLoop:
    config = SimpleNamespace(
        compression=SimpleNamespace(max_context_ratio=ratio, keep_recent_turns=keep)
    )
    return LocalWorkerLoop(
        make_spec(session_id, tmp_path),
        gateway=None,
        worker_id="wk_compaction",
        budget=WorkerBudget(max_turns=1, timeout_seconds=10, context_window=window),
        db=db,
        config=config,
    )


def compaction_rows(db: SwarmDB, session_id: str) -> list[dict[str, Any]]:
    rows = db.connection.execute(
        "SELECT * FROM compaction_runs WHERE session_id = ? ORDER BY id", (session_id,)
    ).fetchall()
    return [dict(row) for row in rows]


async def test_over_budget_calls_fold_session_with_config_params(
    db: SwarmDB, session: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    loop = make_loop(db, session, tmp_path, ratio=0.05, keep=3, window=1_000)
    # 8000 字符 ≈ 2000 token，窗口 1000 → 压力 1.0，远超 0.05。
    loop.messages = [
        {"role": "system", "content": "你是后端工程师。"},
        {"role": "user", "content": "x" * 8_000},
    ]
    loop._sync_surface()

    captured: dict[str, Any] = {}

    def fake_fold(db_arg: Any, session_id: str, **kwargs: Any) -> Any:
        captured.update(kwargs)
        captured["db"] = db_arg
        captured["session_id"] = session_id
        return SimpleNamespace(
            folded=False,
            folded_count=0,
            compaction_run_id=None,
            pressure_before=1.0,
            reason="below_budget",
        )

    monkeypatch.setattr(worker_loop, "fold_session", fake_fold)

    outcome = await loop.guard_context()

    assert outcome is not None and outcome.triggered is True
    assert captured["session_id"] == session
    assert captured["pressure_threshold"] == 0.05  # 来自 config，不是硬编码 0.8
    assert captured["keep_recent_turns"] == 3  # 来自 config，不是硬编码 10
    assert captured["context_window"] == 1_000  # 真实窗口原样传入
    # 结果落进 outcome，便于审计窗口来源。
    assert outcome.session_fold is not None
    assert outcome.session_fold["enabled"] is True
    assert outcome.session_fold["window_source"] == "explicit"
    assert outcome.session_fold["pressure_threshold"] == 0.05


async def test_under_budget_writes_no_compaction_rows(
    db: SwarmDB, session: str, tmp_path: Path
) -> None:
    loop = make_loop(db, session, tmp_path, ratio=0.9, keep=4, window=100_000)
    loop.messages = [
        {"role": "system", "content": "你是后端工程师。"},
        {"role": "user", "content": "短消息"},
    ]
    loop._sync_surface()

    # 未超预算：guard_context 直接返回 None，一行 compaction_runs 都不写。
    assert await loop.guard_context() is None
    assert loop.last_session_fold is None
    assert compaction_rows(db, session) == []

    # 直接调真实 fold_session：DB 会话压力也远低于 0.9 → folded=False 且不写表。
    db.add_chat_turn(session_id=session, role="user", content="你好")
    db.add_chat_turn(session_id=session, role="assistant", content="在")
    fold = await loop._fold_persisted_session()
    assert fold["enabled"] is True
    assert fold["folded"] is False
    assert fold["reason"] == "below_budget"
    assert compaction_rows(db, session) == []


async def test_estimated_window_disables_compaction(
    db: SwarmDB, session: str, tmp_path: Path
) -> None:
    config = SimpleNamespace(
        compression=SimpleNamespace(max_context_ratio=0.75, keep_recent_turns=12)
    )
    # 供应商类型默认值只是估算（estimated=True），不得拿来折叠。
    loop = LocalWorkerLoop(
        make_spec(session, tmp_path),
        gateway=None,
        worker_id="wk_est",
        budget=WorkerBudget(
            max_turns=1,
            timeout_seconds=10,
            context_window=128_000,
            context_window_estimated=True,
            context_window_source="provider_type_default:openai",
        ),
        db=db,
        config=config,
    )
    loop.messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]
    loop._sync_surface()

    fold = await loop._fold_persisted_session()
    assert fold["enabled"] is False
    assert fold["reason"] == "context_window_unavailable"
    assert fold["window_source"] == "provider_type_default:openai"
    assert compaction_rows(db, session) == []
