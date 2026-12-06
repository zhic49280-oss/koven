"""v16 团队成员 API 验收：迁移 / 创建 / 重名 / 非法 role / 归档 / 混合列表。

覆盖：

1. 迁移 v16 只新增 ``team_members`` 表，列与部分唯一索引符合约定，重复执行幂等；
2. ``GET /team/members`` 返回 7 个内建角色（固定顺序，``builtin=true``）+ 自定义成员
   （``custom=true``），并带 ``runtime_note`` 说明自定义成员不会被派活；
3. ``POST`` 真实落库、id 稳定（重启/再次 GET 不变）、默认颜色取 base_role 品牌色；
4. 同名（忽略大小写）409；未知 base_role / 非法颜色 / 空名称 400；
5. ``PATCH`` 更新并持久化；内建角色 400、未知成员 404、已归档 409；
6. ``DELETE`` 归档（软删除）：默认列表消失、``include_archived`` 可查、历史卡片不受影响；
7. 与 ``roles`` 接口兼容：改角色 accent 后内建成员颜色跟随，自定义成员不进 RoleId 枚举。

数据只写仓库内 ``.tmp/team-members-*``（``KOVEN_HOME`` 注入）。
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx
import pytest

from koven.api.app import create_app
from koven.core.db import SwarmDB
from koven.core.migrations import MIGRATIONS, apply_migrations, current_version
from koven.roles.profiles import ROLE_ORDER
from koven.roles.team import TeamMemberStore
from koven.runtime import handshake
from koven.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]

TOKEN = "t316" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _rmtree(path: Path) -> None:
    def _onerror(func, target, _exc):  # noqa: ANN001 - shutil 3.11 回调签名
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = REPO_ROOT / ".tmp" / f"team-members-{uuid.uuid4().hex[:10]}"
    _rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(path))
    yield path
    _rmtree(path)


@pytest.fixture()
async def client(home: Path) -> AsyncIterator[httpx.AsyncClient]:
    handshake.set_handshake_token(TOKEN)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://sidecar.test",
        headers=AUTH,
        timeout=60.0,
    ) as http_client:
        yield http_client
    handshake.clear_handshake_token()


async def _create(client: httpx.AsyncClient, **overrides) -> dict:
    payload = {
        "name": "前端小助手",
        "base_role": "frontend",
        "portrait": "fox",
        "color": "#ABCDEF",
        "skills": ["frontend/frontend-design.md"],
    }
    payload.update(overrides)
    response = await client.post("/api/v1/team/members", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 1. 迁移
# ---------------------------------------------------------------------------


def test_migration_v16_creates_team_members_table(home: Path) -> None:
    db = SwarmDB(AppPaths().db_path)
    try:
        assert db.schema_version == max(version for version, _sql, _desc in MIGRATIONS) >= 16
        conn = db.connection
        columns = [row["name"] for row in conn.execute("PRAGMA table_info('team_members')")]
        assert columns == [
            "id",
            "name",
            "base_role",
            "portrait",
            "color",
            "skills",
            "created_at",
            "archived",
        ]

        index_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_team_members_name_active'"
        ).fetchone()
        assert index_sql is not None
        assert "UNIQUE" in str(index_sql["sql"]).upper()
        assert "archived = 0" in str(index_sql["sql"])

        # 幂等：再次应用不新增版本，表结构不动。
        assert apply_migrations(conn) == []
        assert current_version(conn) == db.schema_version
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 2. 列表：7 内建 + 自定义，来源可区分
# ---------------------------------------------------------------------------


async def test_list_has_seven_builtins_and_custom_member(client: httpx.AsyncClient) -> None:
    created = await _create(client, name="安全顾问", base_role="security", color="")

    response = await client.get("/api/v1/team/members")
    assert response.status_code == 200, response.text
    body = response.json()

    members = body["members"]
    builtins = members[:7]
    assert [item["id"] for item in builtins] == [role.value for role in ROLE_ORDER]
    assert all(item["builtin"] is True and item["custom"] is False for item in builtins)
    assert all(item["base_role"] == item["id"] for item in builtins)
    # 内建角色没有创建时间，不能补 0 冒充真实时间。
    assert all(item["created_at"] is None for item in builtins)

    custom = members[7:]
    assert [item["id"] for item in custom] == [created["id"]]
    assert custom[0]["custom"] is True and custom[0]["builtin"] is False
    assert custom[0]["name"] == "安全顾问"
    assert custom[0]["base_role"] == "security"
    # 不传颜色 → 取 base_role 的品牌色（security 默认 #059669），不是空串。
    assert custom[0]["color"] == "#059669"

    assert body["runtime_role_ids"] == [role.value for role in ROLE_ORDER]
    assert "内建" in body["runtime_note"]
    assert "RoleId" in body["runtime_note"]
    assert created["id"] not in body["runtime_role_ids"]


# ---------------------------------------------------------------------------
# 3. 创建 / id 稳定 / 持久化
# ---------------------------------------------------------------------------


async def test_create_persists_and_id_is_stable(client: httpx.AsyncClient) -> None:
    created = await _create(client)
    assert created["id"].startswith("member-")
    assert len(created["id"]) == len("member-") + 12
    assert created["color"] == "#abcdef"  # 统一小写
    assert created["archived"] is False
    assert created["skills"] == ["frontend/frontend-design.md"]

    first = await client.get("/api/v1/team/members")
    second = await client.get("/api/v1/team/members")
    ids_first = [item["id"] for item in first.json()["members"]]
    ids_second = [item["id"] for item in second.json()["members"]]
    assert ids_first == ids_second
    assert created["id"] in ids_first

    # 「重启」：新 store/新连接读同一 KOVEN_HOME，id 与内容不变。
    with TeamMemberStore() as store:
        persisted = store.get_member(created["id"])
    assert persisted is not None
    assert persisted["id"] == created["id"]
    assert persisted["name"] == created["name"]
    assert persisted["created_at"] == created["created_at"]


async def test_readd_archived_name_revives_same_id(client: httpx.AsyncClient) -> None:
    created = await _create(client, name="可复活成员")
    archived = await client.delete(f"/api/v1/team/members/{created['id']}")
    assert archived.status_code == 200
    assert archived.json()["archived"] is True

    revived = await _create(client, name="可复活成员", base_role="docs")
    assert revived["id"] == created["id"]
    assert revived["archived"] is False
    assert revived["base_role"] == "docs"


# ---------------------------------------------------------------------------
# 4. 校验：重名 / 未知 role / 非法颜色 / 空名称
# ---------------------------------------------------------------------------


async def test_duplicate_name_is_case_insensitive_conflict(client: httpx.AsyncClient) -> None:
    await _create(client, name="Alice")
    response = await client.post(
        "/api/v1/team/members",
        json={"name": "  alice  ", "base_role": "backend"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "MEMBER_NAME_TAKEN"
    assert "alice" in response.json()["detail"]["message"].lower()


async def test_unknown_base_role_returns_400(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/team/members",
        json={"name": "幽灵", "base_role": "wizard"},
    )
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "INVALID_BASE_ROLE"
    assert "wizard" in detail["message"]
    assert "architect" in detail["hint"]


@pytest.mark.parametrize("bad_color", ["red", "#12", "#12345", "#GGGGGG", "rgb(1,2,3)"])
async def test_invalid_color_returns_400(client: httpx.AsyncClient, bad_color: str) -> None:
    response = await client.post(
        "/api/v1/team/members",
        json={"name": f"color-{bad_color}", "base_role": "docs", "color": bad_color},
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "INVALID_COLOR"


async def test_empty_name_returns_400(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/team/members",
        json={"name": "   ", "base_role": "docs"},
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "INVALID_MEMBER"


# ---------------------------------------------------------------------------
# 5. PATCH
# ---------------------------------------------------------------------------


async def test_patch_updates_and_persists(client: httpx.AsyncClient) -> None:
    created = await _create(client)
    response = await client.patch(
        f"/api/v1/team/members/{created['id']}",
        json={
            "name": "后端搭档",
            "base_role": "backend",
            "portrait": "owl",
            "color": "#112233",
            "skills": ["backend/tdd.md", "backend/tdd.md", "shared/debug.md"],
        },
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["id"] == created["id"]
    assert updated["name"] == "后端搭档"
    assert updated["base_role"] == "backend"
    assert updated["portrait"] == "owl"
    assert updated["color"] == "#112233"
    assert updated["skills"] == ["backend/tdd.md", "shared/debug.md"]  # 去重

    with TeamMemberStore() as store:
        assert store.get_member(created["id"])["name"] == "后端搭档"


async def test_patch_builtin_is_400_unknown_is_404(client: httpx.AsyncClient) -> None:
    builtin = await client.patch("/api/v1/team/members/backend", json={"color": "#000000"})
    assert builtin.status_code == 400, builtin.text
    assert builtin.json()["detail"]["code"] == "BUILTIN_MEMBER_IMMUTABLE"
    assert "/api/v1/roles/backend" in builtin.json()["detail"]["hint"]

    unknown = await client.patch("/api/v1/team/members/member-deadbeef", json={"name": "x"})
    assert unknown.status_code == 404, unknown.text
    assert unknown.json()["detail"]["code"] == "MEMBER_NOT_FOUND"


async def test_patch_archived_member_returns_409(client: httpx.AsyncClient) -> None:
    created = await _create(client)
    await client.delete(f"/api/v1/team/members/{created['id']}")
    response = await client.patch(
        f"/api/v1/team/members/{created['id']}", json={"name": "改名"}
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "MEMBER_ARCHIVED"


# ---------------------------------------------------------------------------
# 6. DELETE 归档 + 历史不受影响
# ---------------------------------------------------------------------------


async def test_delete_archives_and_keeps_history(client: httpx.AsyncClient) -> None:
    created = await _create(client, name="要被归档的成员", base_role="backend")

    # 造一条真实历史：项目 → 会话 → run → card，卡片的 role 是内建 backend。
    db = SwarmDB(AppPaths().db_path)
    try:
        project = db.create_project(name="p", root_path=str(REPO_ROOT / ".tmp" / "team-repo"))
        session = db.create_session(project_id=project["id"], title="历史会话")
        run = db.create_run(session_id=session["id"], title="run", goal="goal")
        card = db.create_card(
            session_id=session["id"],
            run_id=run["id"],
            role="backend",
            title="历史卡",
            goal="goal",
        )
        card_id = card["id"]
    finally:
        db.close()

    response = await client.delete(f"/api/v1/team/members/{created['id']}")
    assert response.status_code == 200, response.text
    assert response.json()["archived"] is True

    default_ids = [item["id"] for item in (await client.get("/api/v1/team/members")).json()["members"]]
    assert created["id"] not in default_ids

    with_archived = await client.get("/api/v1/team/members", params={"include_archived": "true"})
    archived = [item for item in with_archived.json()["members"] if item["id"] == created["id"]]
    assert archived and archived[0]["archived"] is True

    # 历史卡片/会话原封不动。
    db = SwarmDB(AppPaths().db_path)
    try:
        assert db.get_session(session["id"]) is not None
        assert db.find_card(card_id)["role"] == "backend"
        assert db.find_card(card_id)["title"] == "历史卡"
    finally:
        db.close()

    # 重复归档幂等。
    again = await client.delete(f"/api/v1/team/members/{created['id']}")
    assert again.status_code == 200
    assert again.json()["archived"] is True

    builtin = await client.delete("/api/v1/team/members/verifier")
    assert builtin.status_code == 400
    assert builtin.json()["detail"]["code"] == "BUILTIN_MEMBER_IMMUTABLE"


# ---------------------------------------------------------------------------
# 7. 与 roles 配置兼容
# ---------------------------------------------------------------------------


async def test_builtin_member_reflects_role_accent_and_stays_out_of_enum(
    client: httpx.AsyncClient,
) -> None:
    put = await client.put("/api/v1/roles/backend", json={"accent": "#112233"})
    assert put.status_code == 200, put.text

    body = (await client.get("/api/v1/team/members")).json()
    backend = next(item for item in body["members"] if item["id"] == "backend")
    assert backend["builtin"] is True
    assert backend["color"] == "#112233"

    created = await _create(client, name="自定义后端", base_role="backend")
    assert created["custom"] is True

    # 自定义成员不进入 RoleId 枚举，也不会出现在 /roles。
    roles = await client.get("/api/v1/roles")
    assert [item["role"] for item in roles.json()] == [role.value for role in ROLE_ORDER]
    assert created["id"] not in [item["role"] for item in roles.json()]

    # 内建角色修改仍走原接口（PATCH 团队接口被拒）。
    denied = await client.patch("/api/v1/team/members/docs", json={"accent": "#000000"})
    assert denied.status_code in (400, 422)
