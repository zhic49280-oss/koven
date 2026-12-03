"""协作板超时扫描任务的定向行为测试（临时库，不碰真实用户数据）。

覆盖：全库扫描 → 升级投递到 project_manager/user、重复 tick 不重复升级、
单会话扫描异常不中断整轮、投递失败回滚以便重试、间隔解析优先级、
注册函数不自动启动、异步循环单轮异常后继续。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from dev_swarm.core.db import BOARD_OPEN_STATUSES, SwarmDB
from dev_swarm.runtime import board_tick
from dev_swarm.runtime.board_tick import (
    DEFAULT_INTERVAL_SECONDS,
    ENV_BOARD_TICK_INTERVAL,
    BoardTickLoop,
    TickResult,
    register_from_config,
    resolve_interval_seconds,
    run_once,
)


@pytest.fixture()
def db(tmp_path: Path) -> Iterator[SwarmDB]:
    database = SwarmDB(tmp_path / "swarm.db")
    yield database
    database.close()


def _seed(db: SwarmDB, name: str = "board-tick") -> tuple[str, str]:
    project = db.create_project(
        name=name, root_path=str(Path(db.db_path).parent / f"repo-{name}")
    )
    session = db.create_session(project_id=project["id"], title=name)
    run = db.create_run(session_id=session["id"], title="run", goal="goal")
    return str(session["id"]), str(run["id"])


def _post(db: SwarmDB, session_id: str, **kwargs) -> dict:
    payload = {
        "session_id": session_id,
        "author": "architect",
        "kind": "handoff",
        "body": "等一个回复",
        "to_roles": ["researcher"],
        "requires_reply": True,
        "deadline_at": 1_000.0,
    }
    payload.update(kwargs)
    return db.post_message(**payload)


def _progress_messages(db: SwarmDB, session_id: str) -> list[dict]:
    return [
        message
        for message in db.list_messages(session_id)
        if message["kind"] == "progress" and message["author"] == "board_tick"
    ]


# ---------------------------------------------------------------------------
# 全库扫描与升级投递
# ---------------------------------------------------------------------------


def test_run_once_scans_whole_db_and_posts_progress_to_manager(db: SwarmDB) -> None:
    sid, run_id = _seed(db)
    other_sid, _other_run = _seed(db, "board-tick-other")
    mine = _post(db, sid, run_id=run_id, card_id="card-1")
    theirs = _post(db, other_sid)

    report = run_once(db, now=1_600.0)

    assert isinstance(report, TickResult)
    assert report.overdue == 2
    assert report.sessions == 2
    assert {item["seq"] for item in report.escalations} == {
        int(mine["seq"]),
        int(theirs["seq"]),
    }
    assert len(report.posted) == 2
    assert report.errors == []

    stored = db.get_message(sid, int(mine["seq"]))
    assert stored is not None and stored["status"] == "timeout"
    progress = _progress_messages(db, sid)
    assert len(progress) == 1
    assert progress[0]["to_roles"] == ["project_manager"]
    assert progress[0]["correlation_id"] == f"board-timeout-{int(mine['seq'])}"
    assert progress[0]["requires_reply"] is False
    assert progress[0]["run_id"] == run_id
    assert progress[0]["card_id"] == "card-1"
    assert progress[0]["meta"]["event"] == "timeout"
    assert progress[0]["meta"]["escalation_level"] == 1
    assert progress[0]["meta"]["timeout_seq"] == int(mine["seq"])
    assert "超时升级 L1" in progress[0]["body"]
    # 另一个会话也各自收到一条，不会串台
    assert len(_progress_messages(db, other_sid)) == 1


def test_repeated_tick_does_not_duplicate_escalation(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    _post(db, sid)

    first = run_once(db, now=1_600.0)
    second = run_once(db, now=1_700.0)

    assert len(first.posted) == 1
    assert second.escalations == []
    assert second.posted == []
    assert second.overdue == 0
    assert len(_progress_messages(db, sid)) == 1
    # 原消息 + 1 条升级，恰好两条
    assert len(db.list_messages(sid)) == 2


def test_level_two_escalation_goes_to_user(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    original = _post(db, sid, meta={"escalation_level": 1}, priority="high")

    report = run_once(db, now=1_600.0)

    assert [item["escalate_to"] for item in report.escalations] == ["user"]
    progress = _progress_messages(db, sid)[0]
    assert progress["to_roles"] == ["user"]
    assert progress["priority"] == "high"
    assert progress["meta"]["escalation_level"] == 2
    assert progress["meta"]["timeout_seq"] == int(original["seq"])


# ---------------------------------------------------------------------------
# 崩溃窗口残留补发（已 timeout 但升级消息没落库）
# ---------------------------------------------------------------------------


def _crash_after_timeout(db: SwarmDB, session_id: str, message: dict) -> None:
    """复现崩溃窗口：状态已 CAS 成 ``timeout``，但升级消息从未落库。"""
    updated = db.update_message_status(
        session_id,
        int(message["seq"]),
        "timeout",
        expected_status=BOARD_OPEN_STATUSES,
    )
    assert updated is not None and updated.get("changed") is True


def test_residual_timeouts_from_multiple_sessions_are_recovered_in_one_tick(
    db: SwarmDB,
) -> None:
    sid, run_id = _seed(db)
    other_sid, _other_run = _seed(db, "board-tick-other")
    stuck = _post(db, sid, run_id=run_id, card_id="card-crash")
    other_stuck = _post(db, other_sid, deadline_at=900.0)
    _crash_after_timeout(db, sid, stuck)
    _crash_after_timeout(db, other_sid, other_stuck)

    report = run_once(db, now=1_600.0)

    # 残留是跨会话查询出来的，一轮全部补发
    assert report.residuals == 2
    assert {int(item["meta"]["timeout_seq"]) for item in report.recovered} == {
        int(stuck["seq"]),
        int(other_stuck["seq"]),
    }
    # 残留行不是未收口状态，新过期扫描不应把它们算进 overdue
    assert report.overdue == 0
    assert report.errors == []

    for session_id, original in ((sid, stuck), (other_sid, other_stuck)):
        progress = _progress_messages(db, session_id)
        assert len(progress) == 1
        assert progress[0]["correlation_id"] == f"board-timeout-{int(original['seq'])}"
        assert progress[0]["meta"]["timeout_seq"] == int(original["seq"])
        assert progress[0]["requires_reply"] is False
        # 原消息保持 timeout（事实不改写）
        stored = db.get_message(session_id, int(original["seq"]))
        assert stored is not None and stored["status"] == "timeout"

    assert _progress_messages(db, sid)[0]["run_id"] == run_id
    assert _progress_messages(db, sid)[0]["card_id"] == "card-crash"


def test_residual_is_resent_before_new_overdue_scan(
    db: SwarmDB, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, _run = _seed(db)
    stuck = _post(db, sid, deadline_at=1_000.0)
    _crash_after_timeout(db, sid, stuck)
    fresh = _post(db, sid, deadline_at=1_100.0)

    order: list[str] = []
    real_scan = board_tick.scan_overdue
    real_announce = board_tick._announce

    def spy_scan(database, session_id, now=None):
        order.append("scan")
        return real_scan(database, session_id, now=now)

    def spy_announce(database, escalation):
        order.append(f"announce:{int(escalation['seq'])}")
        return real_announce(database, escalation)

    monkeypatch.setattr(board_tick, "scan_overdue", spy_scan)
    monkeypatch.setattr(board_tick, "_announce", spy_announce)

    report = run_once(db, now=1_600.0)

    assert order == [
        f"announce:{int(stuck['seq'])}",
        "scan",
        f"announce:{int(fresh['seq'])}",
    ]
    assert report.residuals == 1
    assert len(report.recovered) == 1
    assert len(report.posted) == 2


def test_residual_with_existing_escalation_is_not_resent(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    original = _post(db, sid)

    first = run_once(db, now=1_600.0)
    assert len(first.posted) == 1

    # 进程重启后再跑一轮：库里有一条 timeout 行，但它的升级消息已经在
    second = run_once(db, now=1_700.0)

    assert second.residuals == 0
    assert second.recovered == []
    assert second.posted == []
    assert second.escalations == []
    assert len(_progress_messages(db, sid)) == 1
    assert db.list_messages(sid)[-1]["correlation_id"] == f"board-timeout-{int(original['seq'])}"


def test_no_residual_timeout_writes_nothing(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    _post(db, sid, deadline_at=5_000.0)

    report = run_once(db, now=1_600.0)

    assert report.residuals == 0
    assert report.recovered == []
    assert report.posted == []
    assert len(db.list_messages(sid)) == 1


def test_residual_post_failure_keeps_timeout_and_retries_next_tick(
    db: SwarmDB, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, _run = _seed(db)
    stuck = _post(db, sid)
    _crash_after_timeout(db, sid, stuck)
    real_post = db.post_message

    def broken_post(**kwargs):
        raise RuntimeError("board write failed")

    monkeypatch.setattr(db, "post_message", broken_post)
    failed = run_once(db, now=1_600.0)

    assert failed.recovered == []
    assert failed.errors and "残留升级补发失败" in failed.errors[0]
    # 不回滚成 working：残留查询天然重试，timeout 是事实
    still = db.get_message(sid, int(stuck["seq"]))
    assert still is not None and still["status"] == "timeout"

    monkeypatch.setattr(db, "post_message", real_post)
    retried = run_once(db, now=1_700.0)

    assert retried.residuals == 1
    assert len(retried.recovered) == 1
    assert retried.errors == []
    assert len(_progress_messages(db, sid)) == 1


# ---------------------------------------------------------------------------
# 异常隔离与可重试
# ---------------------------------------------------------------------------


def test_one_session_scan_error_does_not_abort_other_sessions(
    db: SwarmDB, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad_sid, _bad_run = _seed(db, "bad")
    good_sid, _good_run = _seed(db, "good")
    bad = _post(db, bad_sid, deadline_at=900.0)
    _post(db, good_sid, deadline_at=1_000.0)
    real_scan = board_tick.scan_overdue

    def flaky_scan(database, session_id, now=None):
        if session_id == bad_sid:
            raise RuntimeError("database is locked")
        return real_scan(database, session_id, now=now)

    monkeypatch.setattr(board_tick, "scan_overdue", flaky_scan)

    report = run_once(db, now=1_600.0)

    assert len(report.errors) == 1 and bad_sid in report.errors[0]
    assert len(report.posted) == 1
    assert len(_progress_messages(db, good_sid)) == 1
    # 失败的会话没被标 timeout，下一轮还会再扫
    untouched = db.get_message(bad_sid, int(bad["seq"]))
    assert untouched is not None and untouched["status"] == "queued"


def test_post_failure_rolls_back_and_next_tick_retries(
    db: SwarmDB, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, _run = _seed(db)
    original = _post(db, sid)
    real_post = db.post_message

    def broken_post(**kwargs):
        raise RuntimeError("board write failed")

    monkeypatch.setattr(db, "post_message", broken_post)
    failed = run_once(db, now=1_600.0)

    assert failed.posted == []
    assert failed.errors and "升级投递失败" in failed.errors[0]
    # 回滚成 working，保证下轮仍会被 scan_overdue 命中；不是静默丢失
    rolled = db.get_message(sid, int(original["seq"]))
    assert rolled is not None and rolled["status"] == "working"

    monkeypatch.setattr(db, "post_message", real_post)
    retried = run_once(db, now=1_700.0)

    assert len(retried.posted) == 1
    assert retried.errors == []
    assert len(_progress_messages(db, sid)) == 1
    final = db.get_message(sid, int(original["seq"]))
    assert final is not None and final["status"] == "timeout"


# ---------------------------------------------------------------------------
# 间隔配置与注册
# ---------------------------------------------------------------------------


def test_interval_resolution_env_overrides_config_and_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(ENV_BOARD_TICK_INTERVAL, raising=False)

    assert resolve_interval_seconds({}) == DEFAULT_INTERVAL_SECONDS
    assert resolve_interval_seconds({"board_tick_interval_s": 15}) == 15.0
    assert resolve_interval_seconds({"board": {"tick_interval_s": 5}}) == 5.0
    # 非法配置值降级到默认
    assert resolve_interval_seconds({"board_tick_interval_s": "abc"}) == DEFAULT_INTERVAL_SECONDS
    assert resolve_interval_seconds({"board_tick_interval_s": 0}) == DEFAULT_INTERVAL_SECONDS

    monkeypatch.setenv(ENV_BOARD_TICK_INTERVAL, "2.5")
    assert resolve_interval_seconds({"board_tick_interval_s": 15}) == 2.5
    # 非法环境变量忽略，继续用配置
    monkeypatch.setenv(ENV_BOARD_TICK_INTERVAL, "-3")
    assert resolve_interval_seconds({"board_tick_interval_s": 15}) == 15.0
    monkeypatch.setenv(ENV_BOARD_TICK_INTERVAL, "abc")
    assert resolve_interval_seconds({}) == DEFAULT_INTERVAL_SECONDS


def test_register_from_config_returns_loop_without_starting_it(
    db: SwarmDB, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_BOARD_TICK_INTERVAL, raising=False)
    sid, _run = _seed(db)
    _post(db, sid)

    loop = register_from_config(db, {"board_tick_interval_s": 7})

    assert isinstance(loop, BoardTickLoop)
    assert loop.interval_seconds == 7.0
    # 注册只是构造，不产生后台任务；显式调用 run_once 才执行
    assert loop.run_once(now=1_600.0).posted
    assert len(_progress_messages(db, sid)) == 1


def test_register_from_config_rejects_non_positive_interval(db: SwarmDB) -> None:
    with pytest.raises(ValueError, match="正的有限秒数"):
        BoardTickLoop(db, interval_seconds=0)


# ---------------------------------------------------------------------------
# 异步循环
# ---------------------------------------------------------------------------


async def test_run_forever_keeps_going_after_tick_exception(db: SwarmDB) -> None:
    class FlakyLoop(BoardTickLoop):
        def __init__(self) -> None:
            super().__init__(db, interval_seconds=0.01)
            self.calls = 0

        def run_once(self, now=None) -> TickResult:
            self.calls += 1
            raise RuntimeError("boom")

    loop = FlakyLoop()
    stop = asyncio.Event()
    task = asyncio.create_task(loop.run_forever(stop=stop))
    try:
        for _ in range(200):
            if loop.calls >= 3:
                break
            await asyncio.sleep(0.01)
        assert loop.calls >= 3
        assert not task.done()
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=2)


async def test_run_forever_posts_on_first_tick_and_stops_cleanly(db: SwarmDB) -> None:
    sid, _run = _seed(db)
    _post(db, sid)
    loop = BoardTickLoop(db, interval_seconds=0.01)
    stop = asyncio.Event()
    task = asyncio.create_task(loop.run_forever(stop=stop))
    try:
        for _ in range(200):
            if _progress_messages(db, sid):
                break
            await asyncio.sleep(0.01)
        assert len(_progress_messages(db, sid)) == 1
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=2)
    # 停止后不再新增
    assert len(_progress_messages(db, sid)) == 1
