"""v15 通知中心：迁移、未读/分页、真实事件触发（Run 收口/熔断/合并失败）。

覆盖本卡：

1. 迁移只**追加** v15：新表/新索引存在，重复执行幂等，版本号 = ``max(MIGRATIONS)``；
2. ``GET /notifications`` 分页（``limit/offset``）+ 未读数与列表同一过滤条件；
3. ``POST /notifications/{id}/read`` 幂等、未知 id 404；``read-all`` 返回真实更新条数；
4. 通知由**真实事件**写入：
   - Run 收口（``advance`` 把 Run 置 completed）→ ``run.completed``，且重复收口不重复写；
   - 成本熔断（``record_usage`` 超限）→ ``run.failed``（``BUDGET_EXCEEDED``）；
   - 合并失败（``MergeQueue._mark_failed`` 这条生产路径）→ ``merge.failed``；
5. 无 Bearer → 401。

数据只落 ``tmp_path``（``KOVEN_HOME`` 注入），不碰真实用户目录。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from fakes import FakeAgentRuntime
from orchestrator_support import make_orchestrator, make_project_session, open_db

from koven.api.app import create_app
from koven.api.swarm_service import SwarmService
from koven.core.db import SwarmDB
from koven.core.migrations import MIGRATIONS, apply_migrations
from koven.core.merge_queue import MergeQueue
from koven.runtime import handshake
from koven.storage.paths import AppPaths

TOKEN = "b10c" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOTIFICATIONS_URL = "/api/v1/notifications"


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    target = tmp_path / "home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    handshake.set_handshake_token(TOKEN)
    SwarmService.reset_instance()
    try:
        yield target
    finally:
        handshake.clear_handshake_token()
        SwarmService.reset_instance()


@pytest.fixture()
def client(home: Path):
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def db(home: Path) -> Iterator[SwarmDB]:
    database = open_db(home)
    try:
        yield database
    finally:
        database.close()


# 迁移 ----------------------------------------------------------------------


def test_migration_v15_adds_tables_and_is_idempotent(tmp_path: Path) -> None:
    database = SwarmDB(AppPaths(str(tmp_path / "mig")).db_path)
    try:
        expected = max(version for version, _sql, _desc in MIGRATIONS)
        assert database.schema_version == expected >= 15
        # 二次执行没有任何新版本（幂等）。
        assert apply_migrations(database.connection) == []

        tables = {
            row["name"]
            for row in database.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {"notifications", "tool_approvals"} <= tables

        columns = {
            row["name"]
            for row in database.connection.execute("PRAGMA table_info(notifications)")
        }
        assert {
            "id",
            "kind",
            "level",
            "title",
            "body",
            "source",
            "source_id",
            "dedupe_key",
            "read_at",
            "created_at",
        } <= columns
    finally:
        database.close()


# 列表 / 未读 ---------------------------------------------------------------


def _seed(db: SwarmDB, count: int) -> list[dict]:
    rows = []
    for index in range(count):
        rows.append(
            db.add_notification(
                kind="test.seed",
                title=f"通知 {index}",
                body=f"body-{index}",
                session_id="sess-a" if index % 2 == 0 else "sess-b",
                created_at=1000.0 + index,
            )
        )
    return rows


def test_list_pagination_and_unread_count(client, db: SwarmDB) -> None:
    _seed(db, 5)

    first = client.get(NOTIFICATIONS_URL, headers=AUTH, params={"limit": 2, "offset": 0})
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["total"] == 5 and body["unread"] == 5
    assert [item["title"] for item in body["items"]] == ["通知 4", "通知 3"]

    second = client.get(NOTIFICATIONS_URL, headers=AUTH, params={"limit": 2, "offset": 2})
    assert [item["title"] for item in second.json()["items"]] == ["通知 2", "通知 1"]

    scoped = client.get(
        NOTIFICATIONS_URL, headers=AUTH, params={"session_id": "sess-a"}
    ).json()
    assert scoped["total"] == 3 and scoped["unread"] == 3
    assert {item["session_id"] for item in scoped["items"]} == {"sess-a"}


def test_mark_read_and_read_all(client, db: SwarmDB) -> None:
    rows = _seed(db, 3)
    target = rows[0]["id"]

    read = client.post(f"{NOTIFICATIONS_URL}/{target}/read", headers=AUTH)
    assert read.status_code == 200, read.text
    assert read.json()["read"] is True and read.json()["read_at"] is not None

    # 幂等：再读一次不改变 read_at。
    again = client.post(f"{NOTIFICATIONS_URL}/{target}/read", headers=AUTH)
    assert again.json()["read_at"] == read.json()["read_at"]

    listing = client.get(NOTIFICATIONS_URL, headers=AUTH).json()
    assert listing["unread"] == 2

    all_read = client.post(f"{NOTIFICATIONS_URL}/read-all", headers=AUTH)
    assert all_read.status_code == 200
    assert all_read.json() == {"updated": 2, "unread": 0}

    # 全部已读后再 read-all：真实更新 0 条，不虚报。
    assert client.post(f"{NOTIFICATIONS_URL}/read-all", headers=AUTH).json() == {
        "updated": 0,
        "unread": 0,
    }

    unread_only = client.get(
        NOTIFICATIONS_URL, headers=AUTH, params={"unread_only": True}
    ).json()
    assert unread_only["items"] == []


def test_unknown_notification_is_404_and_auth_required(client) -> None:
    missing = client.post(f"{NOTIFICATIONS_URL}/ntf-missing/read", headers=AUTH)
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "NOTIFICATION_NOT_FOUND"

    assert client.get(NOTIFICATIONS_URL).status_code == 401


# 真实事件触发 ---------------------------------------------------------------


def test_notification_dedupe_key_is_idempotent(db: SwarmDB) -> None:
    first = db.add_notification(kind="dup", title="第一次", dedupe_key="k-1")
    second = db.add_notification(kind="dup", title="第二次", dedupe_key="k-1")
    assert second["id"] == first["id"]
    assert second["title"] == "第一次"  # 重复触发不覆盖已有行
    assert db.count_notifications() == 1

    # 不设 dedupe 的事件每次都是新事实（手动暂停/重试失败）。
    db.add_notification(kind="plain", title="a")
    db.add_notification(kind="plain", title="b")
    assert db.count_notifications() == 3


def _orchestrator_env(home: Path, tmp_path: Path) -> SimpleNamespace:
    database = open_db(home)
    runtime = FakeAgentRuntime(project_id="proj-v15")
    root = tmp_path / "repo"
    root.mkdir()
    ctx = make_project_session(database, root)
    orch = make_orchestrator(database, runtime, home=home, repo_root=str(root))
    return SimpleNamespace(
        db=database,
        runtime=runtime,
        orch=orch,
        session=str(ctx["session"]["id"]),
        project=ctx["project"],
        root=root,
        home=home,
    )


def test_run_closeout_writes_notification_once(home: Path, tmp_path: Path) -> None:
    env = _orchestrator_env(home, tmp_path)
    try:
        created = env.orch.init_run(
            {
                "session_id": env.session,
                "title": "V15 收口",
                "goal": "close out",
                "mode": "collab",
                "cards": [
                    {
                        "role": "backend",
                        "title": "Card A",
                        "goal": "do it",
                        "wave": 1,
                        "ownership": ["src/a.py"],
                    }
                ],
            }
        )
        run = created["run"]
        cards = env.db.list_cards(env.session, run_id=run["id"])
        assert cards
        # 卡片完成（真实状态迁移），advance 才会收口 Run。
        env.db.update_card(env.session, str(cards[0]["id"]), status="done")
        result = env.orch.advance({"run_id": run["id"]})
        assert result["run"]["phase"] == "completed"

        rows = [
            row
            for row in env.db.list_notifications(session_id=env.session)
            if row["kind"] == "run.completed"
        ]
        assert len(rows) == 1
        assert rows[0]["run_id"] == run["id"]
        assert rows[0]["level"] == "success"
        assert rows[0]["source"] == "run"
        assert rows[0]["read"] is False

        # 重复收口（幂等路径）不产生第二条通知。
        env.orch.advance({"run_id": run["id"]})
        assert env.db.count_notifications(session_id=env.session, unread_only=False) == len(rows)
    finally:
        env.db.close()


def test_cost_breaker_writes_run_failed_notification(home: Path, tmp_path: Path) -> None:
    env = _orchestrator_env(home, tmp_path)
    try:
        run = env.orch.init_run(
            {
                "session_id": env.session,
                "title": "V15 熔断",
                "goal": "blow the budget",
                "mode": "collab",
                "cards": [],
                "max_run_cost_usd": 0.01,
            }
        )["run"]
        breaker = env.orch.record_usage(
            session_id=env.session,
            run_id=run["id"],
            model="m",
            input_tokens=5000,
            output_tokens=2000,
            cost_usd=0.5,
        )
        assert breaker["breaker"] is True
        rows = [
            row
            for row in env.db.list_notifications(session_id=env.session)
            if row["kind"] == "run.failed"
        ]
        assert len(rows) == 1
        assert rows[0]["level"] == "error"
        assert "BUDGET_EXCEEDED" in rows[0]["body"]
        assert rows[0]["run_id"] == run["id"]
    finally:
        env.db.close()


def test_merge_failure_writes_notification(home: Path) -> None:
    database = open_db(home)
    try:
        ctx = make_project_session(database, home / "repo")
        session_id = str(ctx["session"]["id"])
        run = database.create_run(
            session_id=session_id, title="merge run", goal="merge"
        )
        item = database.create_merge_item(
            project_id=str(ctx["project"]["id"]),
            session_id=session_id,
            run_id=str(run["id"]),
            branch="koven/sess",
            target_branch="main",
            status="queued",
        )
        queue = MergeQueue(database, paths=AppPaths(str(home), create=False))
        failed = queue._mark_failed(int(item["id"]), "MERGE_BRANCH_MISSING", "分支丢了")
        assert failed["status"] == "failed"

        rows = database.list_notifications(session_id=session_id)
        assert [row["kind"] for row in rows] == ["merge.failed"]
        assert rows[0]["level"] == "error"
        assert "MERGE_BRANCH_MISSING" in rows[0]["body"]
        assert rows[0]["source_id"] == str(item["id"])
    finally:
        database.close()
