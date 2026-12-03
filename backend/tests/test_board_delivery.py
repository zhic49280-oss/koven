"""Koven 投递语义行为测试：v9 迁移列/索引、post_message 信封、状态机、超时升级、ack 幂等。

数据落在仓库内 ``.tmp/board-home``（与 test_db_schema 一致，绝不写真实用户库）。
"""

from __future__ import annotations

import shutil
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from dev_swarm.core.board import ack, scan_overdue
from dev_swarm.core.db import SwarmDB
from dev_swarm.core.migrations import (
    MIGRATIONS,
    SCHEMA_MIGRATIONS_DDL,
    split_sql_statements,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DB_HOME = REPO_ROOT / ".tmp" / "board-home"


@pytest.fixture()
def db() -> Iterator[SwarmDB]:
    shutil.rmtree(DB_HOME, ignore_errors=True)
    DB_HOME.mkdir(parents=True, exist_ok=True)
    database = SwarmDB(DB_HOME / "swarm.db")
    yield database
    database.close()
    shutil.rmtree(DB_HOME, ignore_errors=True)


def _seed(db: SwarmDB) -> tuple[str, str]:
    """建项目 + 会话，返回 ``(session_id, run_id)``。"""
    project = db.create_project(name="board-delivery", root_path=str(DB_HOME / "repo"))
    session = db.create_session(project_id=project["id"], title="board delivery")
    run = db.create_run(session_id=session["id"], title="run", goal="goal")
    return str(session["id"]), str(run["id"])


def _post(db: SwarmDB, sid: str, **kwargs) -> dict:
    payload = {
        "session_id": sid,
        "author": "architect",
        "kind": "handoff",
        "body": "查南昌今天天气",
        "to_roles": ["researcher"],
    }
    payload.update(kwargs)
    return db.post_message(**payload)


# ---------------------------------------------------------------------------
# v9 迁移
# ---------------------------------------------------------------------------


def test_migration_v9_adds_delivery_columns_and_index(db: SwarmDB) -> None:
    conn = db.connection
    assert db.schema_version == max(version for version, _sql, _desc in MIGRATIONS)
    versions = [row["version"] for row in conn.execute("SELECT version FROM schema_migrations")]
    assert 9 in versions

    columns = {row["name"]: row for row in conn.execute("PRAGMA table_info('board_messages')")}
    assert {"correlation_id", "requires_reply", "deadline_at", "priority", "status"} <= set(columns)
    # 历史行必须是「无截止 + 不要求回复」，不能被超时扫描误伤
    assert columns["deadline_at"]["dflt_value"] == "0"
    assert columns["requires_reply"]["dflt_value"] == "0"
    assert columns["status"]["dflt_value"] == "'queued'"
    assert columns["priority"]["dflt_value"] == "'normal'"
    assert columns["correlation_id"]["dflt_value"] == "''"

    index_cols = [
        row["name"] for row in conn.execute("PRAGMA index_info('idx_msgs_session_status')")
    ]
    assert index_cols == ["session_id", "status", "deadline_at"]


# ---------------------------------------------------------------------------
# post_message 信封
# ---------------------------------------------------------------------------


def test_post_message_defaults_do_not_break_legacy_calls(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    message = _post(db, sid, body="老调用方式不变")
    assert message["correlation_id"] == ""
    assert message["requires_reply"] is False
    assert float(message["deadline_at"]) == 0.0
    assert message["priority"] == "normal"
    assert message["status"] == "queued"
    # 老调用既不进待办，也不会被超时扫描命中
    assert db.list_pending_messages(sid) == []
    assert db.list_overdue_messages(now=time.time() + 10_000) == []


def test_post_message_accepts_full_envelope(db: SwarmDB) -> None:
    sid, run = _seed(db)
    message = _post(
        db,
        sid,
        run_id=run,
        card_id="card-1",
        correlation_id="task-9c21",
        requires_reply=True,
        deadline_at=1_796_305_200.0,
        priority="high",
        status="delivered",
        meta={"contract_ref": "c1"},
    )
    assert message["correlation_id"] == "task-9c21"
    assert message["requires_reply"] is True
    assert float(message["deadline_at"]) == 1_796_305_200.0
    assert message["priority"] == "high"
    assert message["status"] == "delivered"
    # 同 correlation_id 可按接口过滤（ack 的去重靠它）
    assert [m["seq"] for m in db.list_messages(sid, correlation_id="task-9c21")] == [message["seq"]]


def test_post_message_fills_default_deadline_only_when_reply_required(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    before = time.time()
    handoff = _post(db, sid, kind="handoff", requires_reply=True)
    question = _post(db, sid, kind="question", requires_reply=True, body="哪个分支？")
    assert 600 - 5 <= float(handoff["deadline_at"]) - before <= 600 + 5
    assert 300 - 5 <= float(question["deadline_at"]) - before <= 300 + 5

    # 不需要回复的消息不写 deadline，避免无谓的扫描噪音
    note = _post(db, sid, kind="note", body="参考一句")
    assert float(note["deadline_at"]) == 0.0


def test_post_message_rejects_bad_status_and_negative_deadline(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    with pytest.raises(ValueError, match="非法 board status"):
        _post(db, sid, status="processing")
    with pytest.raises(ValueError, match="deadline_at 不能为负"):
        _post(db, sid, deadline_at=-1.0)


# ---------------------------------------------------------------------------
# update_message_status / 待办 / 超时查询
# ---------------------------------------------------------------------------


def test_update_message_status_is_idempotent_and_cas_guarded(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    message = _post(db, sid, requires_reply=True, deadline_at=1.0)
    seq = int(message["seq"])

    first = db.update_message_status(sid, seq, "working")
    assert first is not None and first["status"] == "working" and first["changed"] is True

    again = db.update_message_status(sid, seq, "working")
    assert again is not None and again["status"] == "working" and again["changed"] is False

    # CAS：只在期望状态里才改，超时扫描靠它抢单
    missed = db.update_message_status(
        sid, seq, "timeout", expected_status=("queued", "delivered")
    )
    assert missed is not None and missed["status"] == "working" and missed["changed"] is False

    hit = db.update_message_status(
        sid, seq, "timeout", expected_status=("queued", "delivered", "working")
    )
    assert hit is not None and hit["status"] == "timeout" and hit["changed"] is True

    with pytest.raises(ValueError, match="非法 board status"):
        db.update_message_status(sid, seq, "bogus")
    assert db.update_message_status(sid, 999_999, "done") is None


def test_pending_and_overdue_split_by_deadline(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    now = 1_800_000_000.0
    overdue = _post(db, sid, requires_reply=True, deadline_at=now - 30)
    fresh = _post(db, sid, requires_reply=True, deadline_at=now + 30)
    done = _post(db, sid, requires_reply=True, deadline_at=now - 60)
    db.update_message_status(sid, int(done["seq"]), "done")
    _post(db, sid, kind="progress", body="仅进度", requires_reply=False)

    pending = db.list_pending_messages(sid, now=now)
    assert [item["seq"] for item in pending] == [overdue["seq"], fresh["seq"]]
    assert [item["overdue"] for item in pending] == [True, False]

    assert [item["seq"] for item in db.list_overdue_messages(now=now)] == [overdue["seq"]]
    # done 的消息不再算待办，也不再算超时
    assert int(done["seq"]) not in {item["seq"] for item in pending}


# ---------------------------------------------------------------------------
# scan_overdue
# ---------------------------------------------------------------------------


def test_scan_overdue_marks_timeout_once_and_returns_escalation(db: SwarmDB) -> None:
    sid, run = _seed(db)
    message = _post(db, sid, run_id=run, requires_reply=True, deadline_at=1_000.0)
    seq = int(message["seq"])

    escalations = scan_overdue(db, sid, now=1_600.0)
    assert len(escalations) == 1
    summary = escalations[0]
    assert summary["seq"] == seq
    assert summary["status"] == "timeout"
    assert summary["escalation_level"] == 1
    assert summary["escalate_to"] == "project_manager"
    assert summary["overdue_seconds"] == pytest.approx(600.0)
    assert "等待回复超时" in summary["summary"]
    assert summary["correlation_id"] == ""

    # 状态真的落库了，待办里不再出现
    stored = db.get_message(sid, seq)
    assert stored is not None and stored["status"] == "timeout"
    assert db.list_pending_messages(sid, now=1_600.0) == []

    # 幂等：第二次扫描（或并发扫描）不再重复升级
    assert scan_overdue(db, sid, now=1_700.0) == []


def test_scan_overdue_is_session_scoped_and_caps_at_two_levels(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    project = db.create_project(name="other", root_path=str(DB_HOME / "repo-2"))
    other = db.create_session(project_id=project["id"], title="other session")
    other_sid = str(other["id"])

    mine = _post(db, sid, requires_reply=True, deadline_at=1_000.0)
    theirs = _post(db, other_sid, author="researcher", requires_reply=True, deadline_at=1_000.0)

    escalations = scan_overdue(db, sid, now=1_600.0)
    assert [item["seq"] for item in escalations] == [int(mine["seq"])]
    # 别的会话没被本会话的扫描动过
    untouched = db.get_message(other_sid, int(theirs["seq"]))
    assert untouched is not None and untouched["status"] == "queued"

    # 已经是一级升级产物（meta.escalation_level>=1）→ 升到用户，且不超过两级
    escalated = _post(
        db, sid, author="architect", requires_reply=True, deadline_at=1_000.0,
        meta={"escalation_level": 5},
    )
    result = scan_overdue(db, sid, now=1_600.0)
    assert [item["seq"] for item in result] == [int(escalated["seq"])]
    assert result[0]["escalation_level"] == 2
    assert result[0]["escalate_to"] == "user"


# ---------------------------------------------------------------------------
# ack
# ---------------------------------------------------------------------------


def test_ack_is_idempotent_per_seq(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    message = _post(db, sid, requires_reply=True, deadline_at=1_000.0)
    seq = int(message["seq"])

    first = ack(db, sid, seq)
    assert first["seq"] == seq and first["requested_seq"] == seq
    assert first["status"] == "done" and first["idempotent"] is False

    second = ack(db, sid, seq)
    assert second["seq"] == seq and second["idempotent"] is True
    assert db.get_message(sid, seq)["status"] == "done"
    # 没有多写消息
    assert len(db.list_messages(sid)) == 1


def test_ack_dedupes_by_correlation_id(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    handoff = _post(db, sid, correlation_id="task-9c21", requires_reply=True, deadline_at=1_000.0)
    acked = ack(db, sid, int(handoff["seq"]))
    assert acked["idempotent"] is False

    # 同一任务的重发（至少一次投递）再确认：直接返回已有 seq，不重复执行
    resend = _post(
        db, sid, kind="handoff", correlation_id="task-9c21",
        requires_reply=True, deadline_at=1_000.0, body="重发同一条任务",
    )
    receipt = ack(db, sid, int(resend["seq"]))
    assert receipt["seq"] == int(handoff["seq"])
    assert receipt["requested_seq"] == int(resend["seq"])
    assert receipt["idempotent"] is True
    assert db.get_message(sid, int(resend["seq"]))["status"] == "queued"


def test_ack_rejects_cross_session_seq(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    project = db.create_project(name="other", root_path=str(DB_HOME / "repo-2"))
    other = db.create_session(project_id=project["id"], title="other session")
    message = _post(db, sid, requires_reply=True, deadline_at=1_000.0)
    with pytest.raises(ValueError, match="不存在于当前会话"):
        ack(db, str(other["id"]), int(message["seq"]))


# ---------------------------------------------------------------------------
# 旧库升级：历史行不得被误判为「无回复且已超时」
# ---------------------------------------------------------------------------


def test_v9_upgrade_keeps_legacy_rows_out_of_pending_and_overdue() -> None:
    """把库迁到 v7、写入一条「老式」消息，再用新代码打开：v9 只加列，不误伤历史行。"""
    shutil.rmtree(DB_HOME, ignore_errors=True)
    DB_HOME.mkdir(parents=True, exist_ok=True)
    path = DB_HOME / "legacy.db"
    raw = sqlite3.connect(str(path), isolation_level=None)
    try:
        raw.execute(SCHEMA_MIGRATIONS_DDL)
        for version, sql, description in MIGRATIONS:
            if version > 7:
                break
            for statement in split_sql_statements(sql):
                raw.execute(statement)
            raw.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, description, time.time()),
            )
        now = time.time()
        raw.execute(
            "INSERT INTO projects (id, name, root_path, created_at, updated_at) "
            "VALUES ('proj-legacy', 'legacy', ?, ?, ?)",
            (str(DB_HOME / "legacy-repo"), now, now),
        )
        raw.execute(
            "INSERT INTO swarm_sessions (id, project_id, title, created_at, updated_at) "
            "VALUES ('sess-legacy', 'proj-legacy', 'legacy session', ?, ?)",
            (now, now),
        )
        # v1 的 board_messages 没有投递信封列：这条就是真实的历史行
        raw.execute(
            "INSERT INTO board_messages (session_id, author, kind, body, created_at) "
            "VALUES ('sess-legacy', 'architect', 'handoff', '老消息', ?)",
            (now,),
        )
    finally:
        raw.close()

    database = SwarmDB(path)
    try:
        assert database.schema_version == max(version for version, _sql, _desc in MIGRATIONS)
        legacy = database.list_messages("sess-legacy")[0]
        assert legacy["status"] == "queued"
        assert legacy["requires_reply"] is False
        assert float(legacy["deadline_at"]) == 0.0
        assert legacy["correlation_id"] == ""

        # 即使扫到未来，也不能把历史行当成「过期未回」
        assert database.list_pending_messages("sess-legacy", now=now + 10**9) == []
        assert database.list_overdue_messages(now=now + 10**9) == []
        assert scan_overdue(database, "sess-legacy", now=now + 10**9) == []
        assert database.get_message("sess-legacy", int(legacy["seq"]))["status"] == "queued"
    finally:
        database.close()
        shutil.rmtree(DB_HOME, ignore_errors=True)
