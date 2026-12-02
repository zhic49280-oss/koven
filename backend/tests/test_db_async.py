"""P2-02 行为测试：单写者异步 DB 桥（1000 并发写零锁 / 事件循环 <20ms）。

全部数据落在仓库内 ``.tmp/dbasync-home``（``DEV_SWARM_HOME`` 注入），不写 C 盘用户目录。
"""

from __future__ import annotations

import asyncio
import json
import math
import shutil
import sqlite3
import threading
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest

from dev_swarm.core.db_async import (
    AsyncSwarmDB,
    DBClosedError,
    install_event_loop_lag_meter,
)
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
DB_HOME = REPO_ROOT / ".tmp" / "dbasync-home"
REPORT_PATH = REPO_ROOT / ".tmp" / "dbasync-report.json"

WRITERS = 8
WRITES_PER_WORKER = 125
TOTAL_WRITES = WRITERS * WRITES_PER_WORKER  # 1000
READ_EVERY = 10
LOOP_LAG_BUDGET_MS = 20.0


@pytest.fixture()
def db_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    shutil.rmtree(DB_HOME, ignore_errors=True)
    DB_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(DB_HOME))
    yield DB_HOME
    shutil.rmtree(DB_HOME, ignore_errors=True)


@pytest.fixture()
async def adb(db_home: Path) -> AsyncIterator[AsyncSwarmDB]:
    database = AsyncSwarmDB(AppPaths().db_path)
    try:
        yield database
    finally:
        await database.close()


async def _seed(adb: AsyncSwarmDB, tag: str = "p2-02") -> tuple[str, str]:
    project_id = f"proj-{tag}"
    session_id = f"sess-{tag}"
    ts = time.time()

    def seed(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            INSERT INTO projects (
                id, name, root_path, vcs_type, default_base_branch,
                default_dod_commands_json, agents_md_sha256, created_at, updated_at
            ) VALUES (?, ?, ?, 'git', 'main', '[]', '', ?, ?)
            """,
            (project_id, tag, str(DB_HOME / tag / "repo"), ts, ts),
        )
        conn.execute(
            """
            INSERT INTO swarm_sessions (
                id, project_id, title, workspace_mode, created_at, updated_at
            ) VALUES (?, ?, ?, 'isolated_worktree', ?, ?)
            """,
            (session_id, project_id, f"session {tag}", ts, ts),
        )

    await adb.write(seed)
    return project_id, session_id


def _snapshot_fn(session_id: str):
    def snapshot(conn: sqlite3.Connection) -> dict[str, int]:
        board = conn.execute(
            "SELECT COUNT(*) FROM board_messages WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        tools = conn.execute(
            "SELECT COUNT(*) FROM tool_execution_logs WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        return {"board": int(board), "tools": int(tools), "total": int(board) + int(tools)}

    return snapshot


def _percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(ratio * len(ordered)) - 1))
    return ordered[index]


TOTAL_REPORT: dict[str, Any] = {}


# ---------------------------------------------------------------------------
# 硬验收：8 协程 × 125 写 + 每 10 写一次 snapshot 读
# ---------------------------------------------------------------------------


async def test_1000_concurrent_writes_no_lock_low_loop_lag_and_single_writer(adb: AsyncSwarmDB) -> None:
    _project_id, session_id = await _seed(adb)

    meter = install_event_loop_lag_meter()
    thread_ids: set[int] = set()
    board_seqs: list[int] = []
    tool_ids: list[int] = []
    snapshots: list[dict[str, int]] = []
    latencies_ms: list[float] = []
    errors: list[str] = []
    operational_errors = 0

    def _make_write(index: int, kind: str):
        if kind == "board":
            body = f"stress-board-{index}"

            def write_board(conn: sqlite3.Connection) -> tuple[str, int]:
                adb.assert_writer_thread()
                thread_ids.add(threading.get_ident())
                cur = conn.execute(
                    """
                    INSERT INTO board_messages (session_id, thread_id, author, kind, body, created_at)
                    VALUES (?, 'stress', 'worker', 'progress', ?, ?)
                    """,
                    (session_id, body, time.time()),
                )
                return "board", int(cur.lastrowid or 0)

            return write_board

        tool = f"tool-{index}"

        def write_tool(conn: sqlite3.Connection) -> tuple[str, int]:
            adb.assert_writer_thread()
            thread_ids.add(threading.get_ident())
            cur = conn.execute(
                """
                INSERT INTO tool_execution_logs (
                    session_id, actor_role, tool_name, args_json, status, duration_ms, created_at
                ) VALUES (?, 'backend', ?, '{}', 'ok', 1, ?)
                """,
                (session_id, tool, time.time()),
            )
            return "tool", int(cur.lastrowid or 0)

        return write_tool

    async def worker(worker_index: int) -> None:
        nonlocal operational_errors
        local_latencies: list[float] = []
        try:
            for offset in range(WRITES_PER_WORKER):
                index = worker_index * WRITES_PER_WORKER + offset
                kind = "board" if index % 2 == 0 else "tool"
                started = time.perf_counter()
                table, row_id = await adb.write(_make_write(index, kind))
                local_latencies.append((time.perf_counter() - started) * 1000.0)
                if table == "board":
                    board_seqs.append(row_id)
                else:
                    tool_ids.append(row_id)
                if (offset + 1) % READ_EVERY == 0:
                    snapshots.append(await adb.read(_snapshot_fn(session_id)))
        except BaseException as exc:  # noqa: BLE001 - 压测需要把任何异常带回断言
            if isinstance(exc, sqlite3.OperationalError):
                operational_errors += 1
            errors.append(f"worker {worker_index}: {type(exc).__name__}: {exc}")
        finally:
            latencies_ms.extend(local_latencies)

    try:
        results = await asyncio.gather(
            *(worker(index) for index in range(WRITERS)), return_exceptions=True
        )
    finally:
        await meter.stop()

    raised = [f"{type(item).__name__}: {item}" for item in results if isinstance(item, BaseException)]
    assert errors == [], f"并发写出现异常：{errors + raised}"
    assert raised == [], f"并发任务异常：{raised}"

    board_count, tool_count = await adb.read(
        lambda conn: (
            int(
                conn.execute(
                    "SELECT COUNT(*) FROM board_messages WHERE session_id = ?", (session_id,)
                ).fetchone()[0]
            ),
            int(
                conn.execute(
                    "SELECT COUNT(*) FROM tool_execution_logs WHERE session_id = ?", (session_id,)
                ).fetchone()[0]
            ),
        )
    )

    measured = {
        "writes": TOTAL_WRITES,
        "board_rows": board_count,
        "tool_rows": tool_count,
        "total_rows": board_count + tool_count,
        "errors": 0,
        "operational_errors": operational_errors,
        "board_seq_unique": len(board_seqs) == len(set(board_seqs)),
        "tool_id_unique": len(tool_ids) == len(set(tool_ids)),
        "writer_thread_id_count": len(thread_ids),
        "snapshot_reads": len(snapshots),
        "max_snapshot_total_seen": max((item["total"] for item in snapshots), default=0),
        "write_latency_p50_ms": round(_percentile(latencies_ms, 0.50), 3),
        "write_latency_p99_ms": round(_percentile(latencies_ms, 0.99), 3),
        "write_latency_max_ms": round(max(latencies_ms), 3),
        "loop_lag_max_ms": round(meter.max_lag_ms, 3),
        "loop_lag_p99_ms": round(meter.p99_lag_ms(), 3),
        "loop_lag_samples": meter.sample_count,
    }
    TOTAL_REPORT.clear()
    TOTAL_REPORT.update(measured)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(measured, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n[P2-02 stress] " + json.dumps(measured, ensure_ascii=False), flush=True)

    assert measured["total_rows"] == TOTAL_WRITES, measured
    assert measured["operational_errors"] == 0, measured
    assert measured["max_snapshot_total_seen"] <= TOTAL_WRITES, measured
    assert measured["board_seq_unique"] is True, measured
    assert measured["tool_id_unique"] is True, measured
    assert len(board_seqs) == len(tool_ids) == TOTAL_WRITES // 2, measured
    assert measured["writer_thread_id_count"] == 1, f"写线程不止一个：{thread_ids}"
    assert measured["snapshot_reads"] == (TOTAL_WRITES // WRITERS // READ_EVERY) * WRITERS
    # snapshot 读到的一定是已提交前缀（单写者串行），且最终读到满量
    assert measured["max_snapshot_total_seen"] <= TOTAL_WRITES
    assert meter.sample_count > 100, measured
    assert meter.max_lag_ms < LOOP_LAG_BUDGET_MS, f"事件循环最大延迟 {meter.max_lag_ms:.2f}ms >= 20ms"


# ---------------------------------------------------------------------------
# 事件循环延迟探针不是空转：真同步阻塞必须被量出来
# ---------------------------------------------------------------------------


async def test_loop_lag_meter_detects_sync_blocking() -> None:
    meter = install_event_loop_lag_meter()
    await asyncio.sleep(0)  # 让 meter 采到第一个基线样本
    time.sleep(0.06)  # 在事件循环线程里同步阻塞 60ms（模拟误用）
    await asyncio.sleep(0)
    await meter.stop()
    assert meter.max_lag_ms >= 50.0, f"探针没抓到 60ms 阻塞：max={meter.max_lag_ms:.2f}ms"


# ---------------------------------------------------------------------------
# 协程函数 / awaitable 禁止进入写队列
# ---------------------------------------------------------------------------


async def test_write_rejects_coroutine_function_with_programming_error(adb: AsyncSwarmDB) -> None:
    async def bad_write(conn: sqlite3.Connection) -> None:  # pragma: no cover - 不应被执行
        conn.execute("SELECT 1")

    with pytest.raises(sqlite3.ProgrammingError, match="协程函数"):
        await adb.write(bad_write)

    async def bad_read(conn: sqlite3.Connection) -> None:  # pragma: no cover - 不应被执行
        conn.execute("SELECT 1")

    with pytest.raises(sqlite3.ProgrammingError, match="协程函数"):
        await adb.read(bad_read)


async def test_write_rejects_awaitable_return_without_leaking_coroutine(adb: AsyncSwarmDB) -> None:
    async def inner() -> str:
        return "never"

    def sneaky(conn: sqlite3.Connection):
        return inner()

    with pytest.raises(sqlite3.ProgrammingError, match="awaitable"):
        await adb.write(sneaky)
    # 拒绝后写连接仍可用（事务已回滚、协程已回收）
    assert await adb.write(lambda conn: conn.execute("SELECT 1").fetchone()[0]) == 1


# ---------------------------------------------------------------------------
# 写串行化 / 线程自检
# ---------------------------------------------------------------------------


async def test_writes_are_serialized_on_one_writer_thread(adb: AsyncSwarmDB) -> None:
    _project_id, session_id = await _seed(adb, tag="serial")
    active = 0
    max_active = 0
    idents: set[int] = set()
    order: list[int] = []
    guard = threading.Lock()

    def make(index: int):
        def write(conn: sqlite3.Connection) -> int:
            nonlocal active, max_active
            adb.assert_writer_thread()
            with guard:
                active += 1
                max_active = max(max_active, active)
                idents.add(threading.get_ident())
            time.sleep(0.002)  # 人为放大写事务，给并发任务制造重叠窗口
            conn.execute(
                "INSERT INTO board_messages (session_id, thread_id, author, kind, body, created_at) "
                "VALUES (?, 'serial', 'worker', 'progress', ?, ?)",
                (session_id, f"serial-{index}", time.time()),
            )
            with guard:
                order.append(index)
                active -= 1
            return index

        return write

    submitted = await asyncio.gather(*(adb.write(make(index)) for index in range(24)))
    assert submitted == list(range(24))
    assert max_active == 1, f"写事务发生重叠：max_active={max_active}"
    assert len(idents) == 1
    assert adb.writer_thread_ident in idents
    assert order == list(range(24)), f"写顺序未按提交顺序串行：{order}"

    with pytest.raises(RuntimeError, match="非写线程"):
        adb.assert_writer_thread()


# ---------------------------------------------------------------------------
# 读池：WAL 只读、并发大结果
# ---------------------------------------------------------------------------


async def test_read_pool_is_query_only_and_survives_write_attempt(adb: AsyncSwarmDB) -> None:
    mode = await adb.read(lambda conn: int(conn.execute("PRAGMA query_only").fetchone()[0]))
    assert mode == 1
    journal_mode = await adb.read(lambda conn: str(conn.execute("PRAGMA journal_mode").fetchone()[0]))
    assert journal_mode.lower() == "wal"

    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        await adb.read(lambda conn: conn.execute("CREATE TABLE should_not_exist (id INTEGER)"))

    # 失败的只读事务已回滚，连接已归还，后续读正常
    assert await adb.read(lambda conn: int(conn.execute("SELECT 1").fetchone()[0])) == 1
    exists = await adb.read(
        lambda conn: conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = 'should_not_exist'"
        ).fetchone()[0]
    )
    assert int(exists) == 0


async def test_four_concurrent_large_reads_do_not_error(adb: AsyncSwarmDB) -> None:
    _project_id, session_id = await _seed(adb, tag="reads")
    rows = [
        (session_id, "reads", "worker", "progress", f"bulk-{index}", time.time())
        for index in range(400)
    ]

    def bulk(conn: sqlite3.Connection) -> None:
        conn.executemany(
            "INSERT INTO board_messages (session_id, thread_id, author, kind, body, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )

    await adb.write(bulk)

    def read_all(conn: sqlite3.Connection) -> list[sqlite3.Row]:
        return conn.execute(
            "SELECT seq, body FROM board_messages WHERE session_id = ? ORDER BY seq", (session_id,)
        ).fetchall()

    started = time.perf_counter()
    results = await asyncio.gather(*(adb.read(read_all) for _ in range(adb.read_pool_size)))
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    assert len(results) == adb.read_pool_size == 4
    assert all(len(rows_for_read) == 400 for rows_for_read in results)
    assert {rows_for_read[0]["seq"] for rows_for_read in results} == {
        results[0][0]["seq"]
    }
    print(f"\n[P2-02 reads] 4 concurrent reads of 400 rows in {elapsed_ms:.1f}ms", flush=True)


# ---------------------------------------------------------------------------
# 关闭语义 / DAL 复用 / tx_guard
# ---------------------------------------------------------------------------


async def test_close_drains_queue_persists_and_rejects_new_work(db_home: Path) -> None:
    path = DB_HOME / "close" / "swarm.db"
    adb = AsyncSwarmDB(path)
    _project_id, session_id = await _seed(adb, tag="close")
    assert await adb.write(
        lambda conn: conn.execute(
            "INSERT INTO board_messages (session_id, author, kind, body, created_at) "
            "VALUES (?, 'worker', 'progress', 'before-close', ?)",
            (session_id, time.time()),
        ).rowcount
    ) == 1

    await adb.close()
    assert adb.closed is True

    with pytest.raises(DBClosedError, match="已关闭"):
        await adb.write(lambda conn: conn.execute("SELECT 1"))
    with pytest.raises(DBClosedError, match="已关闭"):
        await adb.read(lambda conn: conn.execute("SELECT 1"))

    await adb.close()  # 幂等

    reopened = AsyncSwarmDB(path)
    try:
        count = await reopened.read(
            lambda conn: int(
                conn.execute(
                    "SELECT COUNT(*) FROM board_messages WHERE session_id = ?", (session_id,)
                ).fetchone()[0]
            )
        )
        assert count == 1
    finally:
        await reopened.close()


async def test_write_dal_reuses_sync_dal_on_writer_thread(adb: AsyncSwarmDB) -> None:
    project = await adb.write_dal(
        lambda db: db.create_project(name="dal", root_path=str(DB_HOME / "dal-repo"))
    )
    assert project["id"].startswith("proj-")
    session = await adb.write_dal(
        lambda db: db.create_session(project_id=project["id"], title="via dal")
    )
    assert session["project_id"] == project["id"]
    assert await adb.read(
        lambda conn: int(
            conn.execute("SELECT COUNT(*) FROM swarm_sessions WHERE id = ?", (session["id"],)).fetchone()[0]
        )
    ) == 1


async def test_slow_write_tx_triggers_guard_warning(db_home: Path) -> None:
    path = DB_HOME / "guard" / "swarm.db"
    guarded: list[tuple[str, float]] = []
    adb = AsyncSwarmDB(
        path,
        slow_tx_threshold=0.01,
        tx_guard=lambda fn, elapsed, threshold: guarded.append(
            (getattr(fn, "__name__", ""), elapsed)
        ),
    )
    try:

        def slow(conn: sqlite3.Connection) -> int:
            time.sleep(0.05)  # 模拟事务内误调阻塞 IO（subprocess / HTTP）
            return int(conn.execute("SELECT 1").fetchone()[0])

        assert await adb.write(slow) == 1
        assert adb.slow_tx_count == 1
        assert adb.last_slow_tx is not None
        assert adb.last_slow_tx[1] >= 0.01
        assert guarded and guarded[0][0] == "slow"
    finally:
        await adb.close()
