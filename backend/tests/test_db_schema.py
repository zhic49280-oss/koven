"""P2-01 行为测试：21 表冷启动、幂等迁移、锚点隔离、CAS 并发、启动对账。

全部数据落在仓库内 ``.tmp/db-home``（``KOVEN_HOME`` 注入），不写 C 盘用户目录。
"""

from __future__ import annotations

import shutil
import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from koven.core.db import (
    SwarmDB,
    compute_card_counts,
    enrich_run_live_state,
)
from koven.core.migrations import (
    MIGRATIONS,
    SchemaVersionError,
    apply_migrations,
    current_version,
)
from koven.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
DB_HOME = REPO_ROOT / ".tmp" / "db-home"

EXPECTED_TABLES = {
    "schema_migrations",
    "projects",
    "swarm_sessions",
    "runs",
    "waves",
    "cards",
    "chat_turns",
    "board_messages",
    "child_runs",
    "context_anchors",
    "working_memory_items",
    "evidence_records",
    "tool_execution_logs",
    "session_references",
    "workspace_locks",
    "merge_queue",
    "cost_ledger",
    "friction_signals",
    "evolution_proposals",
    "evolution_snapshots",
    "role_profiles",
    "llm_requests",
    "compaction_runs",
    "anchor_events",
    "card_rejections",
    "tool_prune_runs",
    "notifications",
    "tool_approvals",
    "team_members",
    "diff_comments",
}

REQUIRED_INDEXES = {
    "idx_sessions_project",
    "idx_runs_session",
    "idx_runs_project",
    "idx_cards_run_wave",
    "idx_cards_session",
    "idx_turns_session_seq",
    "idx_msgs_session_seq",
    "idx_msgs_thread",
    "idx_msgs_card",
    "idx_child_runs_card",
    "idx_anchors_dedup",
    "idx_anchors_session_status",
    "idx_memory_session_cat",
    "idx_evidence_card",
    "idx_tool_logs_session_card",
    "idx_session_refs_target",
    "idx_locks_active",
    "idx_merge_project_status",
    "idx_cost_session",
    "idx_friction_fingerprint",
    "idx_friction_project_status",
    "idx_proposals_session_status",
    "idx_proposals_project_status",
    "idx_snapshots_proposal",
    "idx_role_profiles_archived",
    "idx_llm_requests_session",
    "idx_compaction_runs_session",
    "idx_compaction_runs_open",
    "idx_anchor_events_path",
    "idx_anchor_events_seq",
    "idx_rejections_session",
    "idx_rejections_card",
    "idx_tool_prune_session",
    "idx_notifications_created",
    "idx_notifications_unread",
    "idx_notifications_session",
    "idx_notifications_dedupe",
    "idx_approvals_status",
    "idx_approvals_session",
    "idx_team_members_name_active",
    "idx_team_members_archived",
}


@pytest.fixture()
def db_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    shutil.rmtree(DB_HOME, ignore_errors=True)
    DB_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(DB_HOME))
    yield DB_HOME
    shutil.rmtree(DB_HOME, ignore_errors=True)


@pytest.fixture()
def db(db_home: Path) -> Iterator[SwarmDB]:
    database = SwarmDB(AppPaths().db_path)
    assert database.schema_version == max(version for version, _sql, _desc in MIGRATIONS)
    yield database
    database.close()


def _seed(db: SwarmDB) -> tuple[dict, dict, dict]:
    project = db.create_project(name="p2-01", root_path=str(DB_HOME / "repo"))
    session = db.create_session(project_id=project["id"], title="schema test")
    run = db.create_run(session_id=session["id"], title="run", goal="goal")
    return project, session, run


# ---------------------------------------------------------------------------
# 冷启动 / 迁移
# ---------------------------------------------------------------------------


def test_cold_start_has_all_tables_and_required_indexes(db: SwarmDB) -> None:
    conn = db.connection
    tables = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    }
    assert tables == EXPECTED_TABLES
    assert len(tables) == len(EXPECTED_TABLES)

    indexes = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL"
        ).fetchall()
    }
    assert REQUIRED_INDEXES <= indexes

    # idx_anchors_dedup 必须是 UNIQUE，且去重键包含 session_id/workspace_key/target_path
    unique_names = {
        row["name"]
        for row in conn.execute("PRAGMA index_list('context_anchors')").fetchall()
        if int(row["unique"]) == 1
    }
    assert "idx_anchors_dedup" in unique_names
    dedup_cols = [row["name"] for row in conn.execute("PRAGMA index_info('idx_anchors_dedup')")]
    assert {"session_id", "workspace_key", "target_path"} <= set(dedup_cols)

    versions = conn.execute("SELECT version, name FROM schema_migrations ORDER BY version").fetchall()
    assert [row["version"] for row in versions] == [version for version, _sql, _desc in MIGRATIONS]


def test_migration_v7_adds_anchor_events_append_only_stream(db: SwarmDB) -> None:
    # 用 max(MIGRATIONS) 而不是写死 7：后续版本继续追加，v7 结构断言不该每次改号。
    assert db.schema_version == max(version for version, _sql, _desc in MIGRATIONS) >= 7
    columns = {
        row["name"] for row in db.connection.execute("PRAGMA table_info('anchor_events')").fetchall()
    }
    assert {
        "id",
        "session_id",
        "workspace_key",
        "target_path",
        "anchor_type",
        "event",
        "old_sha256",
        "new_sha256",
        "reason",
        "source",
        "merge_id",
        "seq",
        "created_at",
    } <= columns
    index_cols = [
        row["name"]
        for row in db.connection.execute("PRAGMA index_info('idx_anchor_events_path')").fetchall()
    ]
    assert index_cols == ["session_id", "target_path", "created_at"]


def test_anchor_events_record_merge_propagation_with_merge_id(db: SwarmDB) -> None:
    project, session_a, _run = _seed(db)
    session_b = db.create_session(project_id=str(project["id"]), title="session-b")
    db.upsert_context_anchor(
        session_id=session_b["id"],
        anchor_type="file",
        target_path="a.py",
        content_sha256="old-sha",
        status="fresh",
    )
    db.mark_project_anchors_stale(
        str(project["id"]),
        ["a.py"],
        reason="session_to_base merge #7 advanced main",
        exclude_session_id=str(session_a["id"]),
        project_root=str(project["root_path"]),
        source="merge",
        merge_id="7",
    )
    events = db.list_anchor_events(session_b["id"], target_path="a.py")
    assert [event["event"] for event in events] == ["fresh", "stale"]
    assert events[-1]["source"] == "merge"
    assert events[-1]["merge_id"] == "7"
    assert events[-1]["old_sha256"] == "old-sha"


def test_board_message_columns_and_run_mode_text(db: SwarmDB) -> None:
    conn = db.connection
    board_cols = {row["name"] for row in conn.execute("PRAGMA table_info('board_messages')")}
    assert {"to_roles", "reply_to_seq", "thread_id", "meta_json"} <= board_cols

    run_cols = {row["name"]: row for row in conn.execute("PRAGMA table_info('runs')")}
    assert run_cols["mode"]["type"] == "TEXT"
    runs_sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'runs'"
    ).fetchone()["sql"]
    assert "mode TEXT" in runs_sql
    assert "CHECK" not in runs_sql.split("mode TEXT", 1)[1].split(",", 1)[0]

    # A-002 的四列 + 三索引必须真实可用
    _project, session, _run = _seed(db)
    first = db.post_message(
        session_id=session["id"],
        author="architect",
        kind="handoff",
        body="implement schema",
        card_id="card-thread",
        to_roles=["backend", "verifier"],
        meta={"contract_ref": "c1"},
    )
    assert first["thread_id"] == "card-thread"
    assert first["to_roles"] == ["backend", "verifier"]
    second = db.post_message(
        session_id=session["id"],
        author="backend",
        kind="answer",
        body="done",
        card_id="card-thread",
        thread_id="card-thread",
        reply_to_seq=first["seq"],
    )
    assert second["reply_to_seq"] == first["seq"]
    assert len(db.list_messages(session["id"], thread_id="card-thread")) == 2

    with pytest.raises(ValueError, match="同 session、同 thread"):
        db.post_message(
            session_id=session["id"],
            author="backend",
            kind="answer",
            body="wrong thread",
            card_id="other-card",
            thread_id="other-card",
            reply_to_seq=first["seq"],
        )
    with pytest.raises(ValueError, match="非法 board kind"):
        db.post_message(
            session_id=session["id"], author="backend", kind="progress-ish", body="x"
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.connection.execute(
            "INSERT INTO board_messages (session_id, author, kind, body, created_at) "
            "VALUES (?, 'backend', 'bogus', 'x', ?)",
            (session["id"], time.time()),
        )


def test_migrations_are_idempotent_and_never_regress(db: SwarmDB) -> None:
    conn = db.connection
    version_before = current_version(conn)
    assert version_before == max(version for version, _sql, _desc in MIGRATIONS)

    assert apply_migrations(conn) == []
    assert apply_migrations(conn) == []
    assert current_version(conn) == version_before

    path = db.db_path
    db.close()
    reopened = SwarmDB(path)
    try:
        assert reopened.schema_version == version_before
        assert apply_migrations(reopened.connection) == []
    finally:
        reopened.close()


def test_migration_refuses_newer_database_version(db: SwarmDB) -> None:
    conn = db.connection
    conn.execute(
        "INSERT INTO schema_migrations (version, name, applied_at) VALUES (999, 'future schema', ?)",
        (time.time(),),
    )
    with pytest.raises(SchemaVersionError):
        apply_migrations(conn)
    # 失败后不写回任何旧版本记录，也绝不降级
    assert current_version(conn) == 999


# ---------------------------------------------------------------------------
# 锚点隔离
# ---------------------------------------------------------------------------


def test_anchor_workspace_keys_do_not_overwrite_each_other(db: SwarmDB) -> None:
    _project, session, _run = _seed(db)
    sid = session["id"]
    common = {
        "session_id": sid,
        "anchor_type": "file_slice",
        "target_path": "core/db.py",
        "line_start": 10,
        "line_end": 20,
    }
    shared = db.upsert_context_anchor(
        **common, workspace_key="session", content_sha256="aaa111", status="fresh"
    )
    card_scope = db.upsert_context_anchor(
        **common, workspace_key="card:card-1", content_sha256="bbb222", status="stale"
    )
    assert shared["id"] != card_scope["id"]

    session_rows = db.list_anchors(sid, workspace_key="session")
    card_rows = db.list_anchors(sid, workspace_key="card:card-1")
    assert len(session_rows) == 1 and len(card_rows) == 1
    assert session_rows[0]["content_sha256"] == "aaa111"
    assert card_rows[0]["content_sha256"] == "bbb222"
    assert card_rows[0]["status"] == "stale"

    # 同 scope 再刷新是 upsert，不新增行、不换 id
    refreshed = db.upsert_context_anchor(
        **common, workspace_key="session", content_sha256="ccc333", status="fresh"
    )
    assert refreshed["id"] == shared["id"]
    assert refreshed["content_sha256"] == "ccc333"
    assert len(db.list_anchors(sid)) == 2


# ---------------------------------------------------------------------------
# CAS 并发
# ---------------------------------------------------------------------------


def test_try_claim_wave_advance_cas_only_one_winner(db: SwarmDB) -> None:
    _project, session, run = _seed(db)
    sid, rid = session["id"], run["id"]
    db.ensure_wave(sid, rid, 1, status="running")

    second = SwarmDB(db.db_path)
    assert second.schema_version == max(version for version, _sql, _desc in MIGRATIONS)
    barrier = threading.Barrier(2)
    results: list[bool] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def claim(database: SwarmDB) -> None:
        try:
            barrier.wait(timeout=5)
            outcome = database.try_claim_wave_advance(sid, rid, 1)
            with lock:
                results.append(outcome)
        except BaseException as exc:  # noqa: BLE001 - 测试需要把线程异常带回主线程
            with lock:
                errors.append(exc)

    threads = [
        threading.Thread(target=claim, args=(database,), name=f"cas-{index}")
        for index, database in enumerate((db, second))
    ]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
        assert not any(thread.is_alive() for thread in threads)
    finally:
        second.close()

    assert errors == []
    assert sorted(results) == [False, True]
    row = db.connection.execute(
        "SELECT advance_claimed, status FROM waves WHERE run_id = ? AND wave = 1", (rid,)
    ).fetchone()
    assert row["advance_claimed"] == 1
    assert row["status"] == "completed"


# ---------------------------------------------------------------------------
# 启动对账 / 看门狗
# ---------------------------------------------------------------------------


def test_reconcile_releases_locks_and_marks_running_cards_interrupted(db: SwarmDB) -> None:
    project, session, run = _seed(db)
    sid, rid = session["id"], run["id"]
    db.update_run(sid, rid, phase="running")
    lock = db.acquire_lock(
        project_id=project["id"],
        session_id=sid,
        lock_scope="project_exclusive_write",
        resource_key="proj:root",
    )
    card = db.create_card(
        session_id=sid,
        run_id=rid,
        role="backend",
        title="inflight",
        goal="work",
        status="developing",
    )

    assert db.reconcile_interrupted_on_startup() == 1
    interrupted = db.get_card(sid, card["id"])
    assert interrupted is not None and interrupted["status"] == "interrupted"
    paused = db.get_run(sid, rid)
    assert paused is not None and paused["phase"] == "paused"
    released_row = db.connection.execute(
        "SELECT released_at FROM workspace_locks WHERE id = ?", (lock["id"],)
    ).fetchone()
    assert released_row is not None
    assert released_row["released_at"] is not None
    notices = [m for m in db.list_messages(sid) if m["author"] == "system"]
    assert len(notices) == 1
    assert notices[0]["meta"]["reason"] == "startup_reconcile"

    # 再跑一次幂等：无在途卡片，不重复写提示
    assert db.reconcile_interrupted_on_startup() == 0
    assert len([m for m in db.list_messages(sid) if m["author"] == "system"]) == 1


def test_check_stalled_cards_blocks_and_notifies(db: SwarmDB) -> None:
    _project, session, run = _seed(db)
    sid, rid = session["id"], run["id"]
    card = db.create_card(
        session_id=sid,
        run_id=rid,
        role="frontend",
        title="slow",
        goal="work",
        status="developing",
    )
    stale_at = time.time() - 120
    db.update_card(sid, card["id"], last_activity_at=stale_at)

    stalled = db.check_stalled_cards(sid, rid, timeout_seconds=30)
    assert [item["id"] for item in stalled] == [card["id"]]
    assert stalled[0]["status"] == "blocked"
    assert "Watchdog timeout" in stalled[0]["blocked_reason"]
    messages = db.list_messages(sid, thread_id=card["id"])
    assert len(messages) == 1
    assert messages[0]["meta"]["watchdog"] is True

    # 已 blocked 的卡不再重复命中
    assert db.check_stalled_cards(sid, rid, timeout_seconds=30) == []


# ---------------------------------------------------------------------------
# 统计 / live 状态 / 会话门禁
# ---------------------------------------------------------------------------


def test_compute_card_counts_and_enrich_run_live_state() -> None:
    cards = [
        {"status": "developing"},
        {"status": "review", "verifier_subagent_id": "sub-1"},
        {"status": "review", "verifier_subagent_id": ""},
        {"status": "done"},
        {"status": "blocked"},
        {"status": "interrupted"},
    ]
    counts = compute_card_counts(cards)
    assert counts == {
        "total": 6,
        "active": 3,
        "active_workers": 2,
        "pending_review": 1,
        "done": 1,
        "blocked": 2,
    }

    live = enrich_run_live_state({"phase": "running"}, counts)
    assert live["is_live"] is True
    assert live["status_state"] == "live"
    assert live["active_workers"] == 2
    assert live["pending_review"] == 1

    assert enrich_run_live_state({"phase": "paused"}, counts)["status_state"] == "paused"
    assert enrich_run_live_state({"phase": "completed"}, counts)["status_state"] == "completed"
    assert enrich_run_live_state({"phase": "planning"}, {"total": 0})["status_state"] == "planning"


@pytest.mark.parametrize(
    "method",
    ["list_runs", "list_cards", "list_messages", "list_turns", "list_memory", "list_anchors"],
)
def test_sessionless_reads_are_rejected(db: SwarmDB, method: str) -> None:
    with pytest.raises(ValueError, match="session_id 必填"):
        getattr(db, method)("")


def test_cross_session_card_reads_are_isolated(db: SwarmDB) -> None:
    project, session_a, run_a = _seed(db)
    session_b = db.create_session(project_id=project["id"], title="other session")
    run_b = db.create_run(session_id=session_b["id"], title="run b", goal="goal")
    card = db.create_card(
        session_id=session_a["id"],
        run_id=run_a["id"],
        role="backend",
        title="a-card",
        goal="work",
    )
    assert db.get_card(session_a["id"], card["id"]) is not None
    assert db.get_card(session_b["id"], card["id"]) is None
    assert db.list_cards(session_b["id"]) == []
    assert db.list_cards(session_a["id"], run_id=run_b["id"]) == []
