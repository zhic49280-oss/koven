"""F6 验收：snapshot 成员状态（presence / last_active_at）。

覆盖：

1. ``architect`` 恒 online；chat 会话无 Run 时其余角色一律 offline（无依据不猜 online）；
2. 没有真实数据的角色 ``last_active_at`` 必须是 ``None``（不补 0）；
3. 会话有 Run 或 ``agent_mode=collab`` → 其余角色 online；
4. ``last_active_at`` 只来自 cards / board_messages / llm_requests 的真实行；
5. ``SessionSnapshotOut`` 接受该字段，旧调用方缺字段时按空列表处理。

临时数据只写仓库内 ``.tmp/members-home``，teardown 全量删除。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from koven.api.sessions import SessionSnapshotOut
from koven.core.db import SwarmDB
from koven.core.session_manager import SessionManager
from koven.schemas import RoleId
from koven.storage.paths import AppPaths

from orchestrator_support import make_project_session, open_db

REPO_ROOT = Path(__file__).resolve().parents[2]
HOME = REPO_ROOT / ".tmp" / "members-home"
REPO = HOME / "repo"


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    shutil.rmtree(HOME, ignore_errors=True)
    monkeypatch.setenv("KOVEN_HOME", str(HOME))
    database = open_db(HOME)
    try:
        yield database
    finally:
        database.close()
        shutil.rmtree(HOME, ignore_errors=True)


@pytest.fixture()
def session(db: SwarmDB) -> str:
    created = make_project_session(db, REPO, title="f6-members", workspace_mode="plain")
    return str(created["session"]["id"])


def _manager(db: SwarmDB) -> SessionManager:
    return SessionManager(db=db, paths=AppPaths(str(HOME)))


def _members(db: SwarmDB, session: str) -> list[dict]:
    return _manager(db).snapshot_tree(session)["members"]


def test_architect_always_online_and_empty_chat_members_offline(
    db: SwarmDB, session: str
) -> None:
    members = _members(db, session)

    assert [item["role"] for item in members] == [role.value for role in RoleId]
    assert len(members) == 7
    by_role = {item["role"]: item for item in members}
    assert by_role["architect"]["presence"] == "online"
    for role in RoleId:
        if role.value == "architect":
            continue
        assert by_role[role.value]["presence"] == "offline"
    # 没有任何 cards / board / llm 行 → 全是 null，不补 0。
    assert all(item["last_active_at"] is None for item in members)


def test_run_context_makes_other_members_online_and_uses_card_time(
    db: SwarmDB, session: str
) -> None:
    run = db.create_run(
        session_id=session,
        title="F6 run",
        goal="成员状态",
        repo_path=str(REPO),
        run_id="run-f6-0001",
    )
    card = db.create_card(
        session_id=session,
        run_id=str(run["id"]),
        role="backend",
        title="实现接口",
        goal="实现 /members",
        card_id="card-f6-0001",
    )

    by_role = {item["role"]: item for item in _members(db, session)}

    assert all(item["presence"] == "online" for item in by_role.values())
    assert by_role["backend"]["last_active_at"] == card["updated_at"]
    # 没有卡/消息的角色仍为 null，而不是拿会话时间冒充。
    assert by_role["security"]["last_active_at"] is None


def test_collab_agent_mode_makes_members_online_without_runs(db: SwarmDB, session: str) -> None:
    project_id = str(db.get_session(session)["project_id"])
    collab = db.create_session(
        project_id=project_id,
        title="F6 collab",
        workspace_mode="plain",
        agent_mode="collab",
    )

    by_role = {item["role"]: item for item in _members(db, str(collab["id"]))}

    assert all(item["presence"] == "online" for item in by_role.values())


def test_last_active_at_comes_only_from_real_rows(db: SwarmDB, session: str) -> None:
    message = db.post_message(
        session_id=session,
        author="docs",
        kind="note",
        body="文档已更新",
    )
    db.add_llm_request(
        session_id=session,
        provider="example",
        model="example-model",
        purpose="chat",
    )
    llm_row = db.list_llm_requests(session)[-1]

    by_role = {item["role"]: item for item in _members(db, session)}

    assert by_role["docs"]["last_active_at"] == message["created_at"]
    assert by_role["architect"]["last_active_at"] == llm_row["created_at"]
    assert by_role["frontend"]["last_active_at"] is None


def test_snapshot_model_accepts_members_and_defaults_to_empty(db: SwarmDB, session: str) -> None:
    payload = _manager(db).snapshot_tree(session)

    out = SessionSnapshotOut(**payload)
    assert [item.role for item in out.members] == [role.value for role in RoleId]
    assert out.members[0].presence == "online"

    legacy = {key: value for key, value in payload.items() if key != "members"}
    assert SessionSnapshotOut(**legacy).members == []
