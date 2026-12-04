"""B-A3 验收：会话卡「3/7 任务」真实计数。

覆盖三条：

1. ``snapshot.session.cards`` = ``{done, total}``，``done`` 只统计 ``status='done'``；
2. 空会话返回真实零 ``{done: 0, total: 0}``（不是缺省猜 0/1）；
3. 计数来自**一条** ``GROUP BY`` 聚合 SQL：会话列表批量聚合、snapshot 按会话聚合，
   都不逐卡 / 逐会话查询（无 N+1）。

所有磁盘数据只落在仓库内 ``.tmp/b3``（DEV_SWARM_HOME）与 ``.tmp/b3r``（项目根），
teardown 全量删除，不触碰用户目录。
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from dev_swarm.api.app import create_app
from dev_swarm.core.db import SwarmDB
from dev_swarm.core.session_manager import SessionManager
from dev_swarm.runtime import handshake
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "b3"
FIXTURE_REPOS = REPO_ROOT / ".tmp" / "b3r"

TOKEN = "b3aa" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _rmtree(path: Path) -> None:
    if not path.exists():
        return

    def _onerror(func, target, _exc):  # noqa: ANN001 - shutil 3.11 回调签名
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


@pytest.fixture()
def fixture_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    _rmtree(FIXTURE_HOME)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    _rmtree(FIXTURE_HOME)


@pytest.fixture()
def project_root() -> Iterator[Path]:
    root = FIXTURE_REPOS / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=False)
    yield root
    _rmtree(root)


@pytest.fixture()
async def client(fixture_home: Path):
    handshake.set_handshake_token(TOKEN)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://sidecar.test",
        headers=AUTH,
        timeout=30.0,
    ) as http_client:
        yield http_client
    handshake.clear_handshake_token()


def _db() -> SwarmDB:
    return SwarmDB(AppPaths().db_path)


async def _plain_session(http_client: httpx.AsyncClient, root: Path, title: str) -> dict:
    project = await http_client.post(
        "/api/v1/projects", json={"root_path": str(root)}
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]
    created = await http_client.post(
        f"/api/v1/projects/{project_id}/sessions",
        json={"title": title, "workspace_mode": "direct_workspace"},
    )
    assert created.status_code == 201, created.text
    return created.json()


def _seed_cards(session_id: str, statuses: list[str]) -> None:
    with _db() as db:
        run = db.create_run(session_id=session_id, title="wave-1", goal="B-A3 计数")
        for index, status in enumerate(statuses):
            db.create_card(
                session_id=session_id,
                run_id=str(run["id"]),
                role="backend",
                title=f"任务 {index + 1}",
                goal="验证会话卡计数",
                wave=1,
                status=status,
            )


async def test_snapshot_cards_counts_done_over_total(client: httpx.AsyncClient, project_root: Path) -> None:
    session = await _plain_session(client, project_root, "3/7 任务")
    _seed_cards(session["id"], ["done", "done", "developing"])

    snapshot = await client.get(f"/api/v1/sessions/{session['id']}/snapshot")
    assert snapshot.status_code == 200, snapshot.text
    cards = snapshot.json()["session"]["cards"]
    assert cards == {"done": 2, "total": 3}

    listing = await client.get(f"/api/v1/projects/{session['project_id']}/sessions")
    assert listing.status_code == 200, listing.text
    rows = {row["id"]: row for row in listing.json()}
    assert rows[session["id"]]["cards"] == {"done": 2, "total": 3}


async def test_empty_session_reports_real_zero(client: httpx.AsyncClient, project_root: Path) -> None:
    session = await _plain_session(client, project_root, "空会话")

    snapshot = await client.get(f"/api/v1/sessions/{session['id']}/snapshot")
    assert snapshot.status_code == 200, snapshot.text
    assert snapshot.json()["session"]["cards"] == {"done": 0, "total": 0}

    listing = await client.get(f"/api/v1/projects/{session['project_id']}/sessions")
    assert listing.status_code == 200, listing.text
    assert listing.json()[0]["cards"] == {"done": 0, "total": 0}

    # 详情接口不聚合：cards 缺省 None（未知），前端据此不显示，而不是显示 0/0。
    detail = await client.get(f"/api/v1/sessions/{session['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["cards"] is None


async def test_counts_use_single_aggregate_query(fixture_home: Path, project_root: Path) -> None:
    """snapshot 的计数只发一条聚合 SQL，不逐卡查询（无 N+1）。"""
    with _db() as db:
        project = db.create_project(
            name="trace", root_path=str(project_root), vcs_type="plain"
        )
        session = db.create_session(
            project_id=str(project["id"]),
            title="trace",
            workspace_mode="direct_workspace",
        )
    _seed_cards(str(session["id"]), ["done", "review", "done", "blocked"])

    with SessionManager() as manager:
        statements: list[str] = []
        manager.db._get_conn().set_trace_callback(statements.append)  # noqa: SLF001
        payload = manager.snapshot_tree(str(session["id"]))

    assert payload["session"]["cards"] == {"done": 2, "total": 4}
    aggregates = [
        sql
        for sql in statements
        if "COUNT(*)" in sql and "FROM cards" in sql and "GROUP BY session_id" in sql
    ]
    assert len(aggregates) == 1, statements
    # 没有按单卡 / 单会话的计数查询混进来。
    assert not [sql for sql in statements if "FROM cards WHERE id" in sql]


async def test_list_batches_one_query_for_many_sessions(
    fixture_home: Path, project_root: Path
) -> None:
    """会话列表：多个会话只发一条 GROUP BY 查询（分片内），不按会话逐条查。"""
    with _db() as db:
        project = db.create_project(
            name="batch", root_path=str(project_root), vcs_type="plain"
        )
        first = db.create_session(
            project_id=str(project["id"]), title="甲", workspace_mode="direct_workspace"
        )
        second = db.create_session(
            project_id=str(project["id"]), title="乙", workspace_mode="direct_workspace"
        )
    _seed_cards(str(first["id"]), ["done", "done", "done"])
    _seed_cards(str(second["id"]), ["done", "blocked"])

    with SessionManager() as manager:
        statements: list[str] = []
        manager.db._get_conn().set_trace_callback(statements.append)  # noqa: SLF001
        rows = {
            str(row["id"]): row
            for row in manager.list_sessions(str(project["id"]))
        }

    assert rows[str(first["id"])]["cards"] == {"done": 3, "total": 3}
    assert rows[str(second["id"])]["cards"] == {"done": 1, "total": 2}
    aggregates = [sql for sql in statements if "GROUP BY session_id" in sql]
    assert len(aggregates) == 1, statements
