"""定向测试：会话 API 的 ``agent_mode`` 与 ``workspace_path``。

覆盖 Koven 会话卡的 4 条验收：

1. 创建会话写入 ``agent_mode``（缺省 chat，只接受 chat/collab）与
   ``workspace_path``（缺省 ``<Koven 家目录>/workspaces/<session_id>``，目录立即创建，
   **不**在新目录里 ``git init``）；
2. GET 详情 / 列表返回这两个字段；
3. PATCH 可改 ``agent_mode``，非法值 422；
4. 旧行（``workspace_path`` 为空）读取时按需计算并回写，不报错。

所有磁盘数据只落在仓库内 ``.tmp/am``（DEV_SWARM_HOME）与 ``.tmp/amr``（测试项目根），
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
from dev_swarm.runtime import handshake
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "am"
FIXTURE_REPOS = REPO_ROOT / ".tmp" / "amr"

TOKEN = "am00" * 16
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


async def _add_plain_project(http_client: httpx.AsyncClient, root: Path) -> dict:
    response = await http_client.post("/api/v1/projects", json={"root_path": str(root)})
    assert response.status_code == 201, response.text
    return response.json()


def _db() -> SwarmDB:
    return SwarmDB(AppPaths().db_path)


async def test_create_defaults_chat_and_creates_workspace_dir(
    client: httpx.AsyncClient, fixture_home: Path, project_root: Path
) -> None:
    project = await _add_plain_project(client, project_root)
    response = await client.post(
        f"/api/v1/projects/{project['id']}/sessions",
        json={"title": "默认聊天", "workspace_mode": "direct_workspace"},
    )
    assert response.status_code == 201, response.text
    session = response.json()

    assert session["agent_mode"] == "chat"
    workspace = Path(session["workspace_path"])
    assert workspace.is_dir()
    assert workspace.name == session["id"]
    assert workspace.parent.name == "workspaces"
    assert workspace.parent.parent == fixture_home.resolve()
    # 只建普通目录，不做 git init。
    assert not (workspace / ".git").exists()

    detail = await client.get(f"/api/v1/sessions/{session['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["agent_mode"] == "chat"
    assert detail.json()["workspace_path"] == str(workspace)

    listing = await client.get(f"/api/v1/projects/{project['id']}/sessions")
    assert listing.status_code == 200, listing.text
    rows = listing.json()
    assert len(rows) == 1
    assert rows[0]["agent_mode"] == "chat"
    assert rows[0]["workspace_path"] == str(workspace)


async def test_create_collab_and_reject_invalid(
    client: httpx.AsyncClient, project_root: Path
) -> None:
    project = await _add_plain_project(client, project_root)
    response = await client.post(
        f"/api/v1/projects/{project['id']}/sessions",
        json={"title": "协作", "workspace_mode": "direct_workspace", "agent_mode": "collab"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["agent_mode"] == "collab"

    invalid = await client.post(
        f"/api/v1/projects/{project['id']}/sessions",
        json={"workspace_mode": "readonly_head", "agent_mode": "solo"},
    )
    assert invalid.status_code == 422, invalid.text


async def test_patch_agent_mode_and_reject_invalid(
    client: httpx.AsyncClient, project_root: Path
) -> None:
    project = await _add_plain_project(client, project_root)
    created = await client.post(
        f"/api/v1/projects/{project['id']}/sessions",
        json={"title": "切换", "workspace_mode": "direct_workspace"},
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]

    switched = await client.patch(
        f"/api/v1/sessions/{session_id}", json={"agent_mode": "collab"}
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["agent_mode"] == "collab"
    assert switched.json()["workspace_path"] == created.json()["workspace_path"]

    back = await client.patch(f"/api/v1/sessions/{session_id}", json={"agent_mode": "chat"})
    assert back.status_code == 200, back.text
    assert back.json()["agent_mode"] == "chat"

    invalid = await client.patch(
        f"/api/v1/sessions/{session_id}", json={"agent_mode": "archive"}
    )
    assert invalid.status_code == 422, invalid.text

    detail = await client.get(f"/api/v1/sessions/{session_id}")
    assert detail.json()["agent_mode"] == "chat"


async def test_legacy_row_backfills_workspace_path(
    client: httpx.AsyncClient, fixture_home: Path, project_root: Path
) -> None:
    project = await _add_plain_project(client, project_root)

    # 模拟迁移前写入的旧行：workspace_path 为空串。
    with _db() as db:
        legacy = db.create_session(
            project_id=project["id"],
            title="旧会话",
            workspace_mode="readonly_head",
            workspace_path="",
        )
    assert legacy["workspace_path"] == ""

    detail = await client.get(f"/api/v1/sessions/{legacy['id']}")
    assert detail.status_code == 200, detail.text
    payload = detail.json()
    expected = fixture_home.resolve() / "workspaces" / legacy["id"]
    assert payload["workspace_path"] == str(expected)
    assert payload["agent_mode"] == "chat"
    assert expected.is_dir()

    # 回写已落库：下一次直接读 DB 不再为空。
    with _db() as db:
        stored = db.get_session(legacy["id"])
    assert stored is not None
    assert stored["workspace_path"] == str(expected)

    listing = await client.get(f"/api/v1/projects/{project['id']}/sessions")
    assert listing.status_code == 200, listing.text
    assert listing.json()[0]["workspace_path"] == str(expected)
