"""B-A4 验收：打回事件聚合（card_id / reason / at / by）与快照输出。

覆盖：

1. ``card_rejections`` 只追加、不覆盖，按时间升序返回，支持 run 过滤；
2. verifier 打回与人工 ``card_update`` 打回都落事件，``by`` 字段可区分；
3. ``SessionManager.snapshot_tree`` 的 ``rejections`` 聚合真实事件。

临时数据只写仓库内 ``.tmp/rej-home``，teardown 全量删除。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.orchestrator import DevSwarmOrchestrator
from dev_swarm.core.session_manager import SessionManager
from dev_swarm.storage.paths import AppPaths
from fakes import FakeAgentRuntime

from orchestrator_support import make_orchestrator, make_project_session, open_db

REPO_ROOT = Path(__file__).resolve().parents[2]
HOME = REPO_ROOT / ".tmp" / "rej-home"
REPO = HOME / "repo"


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    shutil.rmtree(HOME, ignore_errors=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(HOME))
    database = open_db(HOME)
    try:
        yield database
    finally:
        database.close()
        shutil.rmtree(HOME, ignore_errors=True)


@pytest.fixture()
def session(db: SwarmDB) -> str:
    created = make_project_session(db, REPO, title="b-a4", workspace_mode="plain")
    return str(created["session"]["id"])


@pytest.fixture()
def orch(db: SwarmDB) -> DevSwarmOrchestrator:
    return make_orchestrator(db, FakeAgentRuntime(), home=HOME)


def _run_and_card(db: SwarmDB, session: str) -> tuple[dict, dict]:
    run = db.create_run(
        session_id=session,
        title="Run A4",
        goal="验证打回卡",
        repo_path=str(REPO),
        run_id="run-a4-0001",
    )
    card = db.create_card(
        session_id=session,
        run_id=str(run["id"]),
        role="backend",
        title="接口实现",
        goal="实现 /login",
        wave=1,
        card_id="card-a4-0001",
    )
    return run, card


def test_rejections_are_append_only_and_ordered(db: SwarmDB, session: str) -> None:
    run, card = _run_and_card(db, session)
    other_run = db.create_run(
        session_id=session,
        title="Run other",
        goal="另一轮",
        repo_path=str(REPO),
        run_id="run-a4-0002",
    )

    first = db.record_rejection(
        session_id=session,
        run_id=str(run["id"]),
        card_id=str(card["id"]),
        reason="证据不足：缺测试输出",
        author="verifier",
        created_at=100.0,
    )
    second = db.record_rejection(
        session_id=session,
        run_id=str(run["id"]),
        card_id=str(card["id"]),
        reason="接口签名不符",
        author="human",
        created_at=200.0,
    )

    assert first == {
        "card_id": card["id"],
        "reason": "证据不足：缺测试输出",
        "at": 100.0,
        "by": "verifier",
    }
    assert second["by"] == "human"

    rows = db.list_rejections(session)
    assert [row["reason"] for row in rows] == ["证据不足：缺测试输出", "接口签名不符"]
    assert [row["at"] for row in rows] == [100.0, 200.0]

    # run 过滤：其他 run 与指定 run 不串数据。
    assert db.list_rejections(session, run_id=str(run["id"])) == rows
    assert db.list_rejections(session, run_id=str(other_run["id"])) == []


def test_card_update_rejection_records_human_event(
    db: SwarmDB, session: str, orch: DevSwarmOrchestrator
) -> None:
    run, card = _run_and_card(db, session)

    result = orch.card_update(
        {
            "run_id": str(run["id"]),
            "card_id": str(card["id"]),
            "rejection_reason": "验收脚本没跑通",
        }
    )

    assert result["ok"] is True
    rows = db.list_rejections(session)
    assert len(rows) == 1
    assert rows[0]["card_id"] == card["id"]
    assert rows[0]["reason"] == "验收脚本没跑通"
    assert rows[0]["by"] == "human"


def test_verifier_rejection_records_verifier_event(
    db: SwarmDB, session: str, orch: DevSwarmOrchestrator
) -> None:
    run, card = _run_and_card(db, session)

    orch._reject_verifier_card(session, run, card, "白纸复跑失败：pytest 未通过")

    rows = db.list_rejections(session)
    assert len(rows) == 1
    assert rows[0]["card_id"] == card["id"]
    assert rows[0]["reason"] == "白纸复跑失败：pytest 未通过"
    assert rows[0]["by"] == "verifier"
    assert db.get_card(session, str(card["id"]))["rejections"] == 1


def test_snapshot_tree_includes_rejections(db: SwarmDB, session: str) -> None:
    run, card = _run_and_card(db, session)
    db.record_rejection(
        session_id=session,
        run_id=str(run["id"]),
        card_id=str(card["id"]),
        reason="覆盖声明与改动文件不一致",
        author="verifier",
        created_at=1234.5,
    )

    manager = SessionManager(db=db, paths=AppPaths(str(HOME)))
    snapshot = manager.snapshot_tree(session)

    assert snapshot["rejections"] == [
        {
            "card_id": card["id"],
            "reason": "覆盖声明与改动文件不一致",
            "at": 1234.5,
            "by": "verifier",
        }
    ]


def test_snapshot_without_rejections_returns_empty_list(db: SwarmDB, session: str) -> None:
    _run_and_card(db, session)

    manager = SessionManager(db=db, paths=AppPaths(str(HOME)))
    assert manager.snapshot_tree(session)["rejections"] == []
