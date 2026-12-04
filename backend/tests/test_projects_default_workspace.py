"""普通模式默认工作区（``id="default"``）验收。

契约（前端按此硬编码）：

- id 固定 ``"default"``；路径 ``<home>/workspaces/default``；``vcs_type="plain"``；
- ``GET /api/v1/projects`` 任何时候都包含它（每次请求幂等 ensure）；
- 重复调用不报错、不产生第二条记录；目录被删后自动重建；
- ``DELETE /api/v1/projects/default`` 被拒（400 + 人话），记录仍在。

所有磁盘操作都在仓库内 ``.tmp/``，每个用例独立数据根，teardown 全量删除。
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
from dev_swarm.core.project_manager import (
    DEFAULT_PROJECT_ID,
    ProjectError,
    ProjectManager,
    default_workspace_path,
    ensure_default_project,
    normalize_path,
)
from dev_swarm.runtime import handshake
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp"
API = "/api/v1/projects"
TOKEN = "default-ws" * 8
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
    """隔离数据根：DB / 默认工作区都落在 ``.tmp/projects-default-<uuid>``。"""
    root = TMP_ROOT / f"projects-default-{uuid.uuid4().hex}"
    root.mkdir(parents=True, exist_ok=False)
    monkeypatch.setenv("DEV_SWARM_HOME", str(root))
    yield root
    _rmtree(root)


@pytest.fixture()
def paths(home: Path) -> AppPaths:
    return AppPaths(root=home)


@pytest.fixture()
async def client(home: Path):  # noqa: ARG001 - 依赖 home 设置 DEV_SWARM_HOME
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


def _manager(paths: AppPaths) -> ProjectManager:
    return ProjectManager(db_path=paths.db_path)


def _default_rows(paths: AppPaths) -> list[dict[str, object]]:
    with _manager(paths) as manager:
        return [p for p in manager.list_projects(limit=1000) if p["id"] == DEFAULT_PROJECT_ID]


# ---------------------------------------------------------------------------
# 1. 首次创建
# ---------------------------------------------------------------------------


def test_first_call_creates_plain_project_and_directory(paths: AppPaths) -> None:
    expected = default_workspace_path(paths)
    assert not expected.exists()

    with _manager(paths) as manager:
        record = manager.ensure_default_project(paths)

    assert record["id"] == DEFAULT_PROJECT_ID
    assert record["vcs_type"] == "plain"
    assert record["default_base_branch"] == ""
    assert record["default_dod_commands"] == []
    assert record["root_path"] == normalize_path(expected)
    workspace = Path(str(record["root_path"]))
    assert workspace.is_dir()
    assert workspace.resolve() == expected.resolve()
    assert workspace == paths.root / "workspaces" / "default"
    assert len(_default_rows(paths)) == 1


def test_module_level_ensure_uses_home_when_paths_omitted(home: Path) -> None:
    record = ensure_default_project()
    assert Path(str(record["root_path"])).parent.parent == home.resolve()
    assert Path(str(record["root_path"])).name == DEFAULT_PROJECT_ID
    assert Path(str(record["root_path"])).is_dir()


def test_existing_plain_project_with_same_path_conflicts(paths: AppPaths) -> None:
    """目录已被别的项目登记（UNIQUE root_path）→ 明确 409，不重复插入、不覆盖。"""
    workspace = default_workspace_path(paths)
    workspace.mkdir(parents=True, exist_ok=True)
    with _manager(paths) as manager:
        other = manager.add_project(workspace)
        assert other["id"] != DEFAULT_PROJECT_ID

        with pytest.raises(ProjectError) as caught:
            manager.ensure_default_project(paths)
    assert caught.value.code == "DEFAULT_PROJECT_CONFLICT"
    assert caught.value.status_code == 409
    assert len(_default_rows(paths)) == 0


# ---------------------------------------------------------------------------
# 2. 重复调用幂等
# ---------------------------------------------------------------------------


def test_repeated_calls_are_idempotent_across_connections(paths: AppPaths) -> None:
    with _manager(paths) as manager:
        first = manager.ensure_default_project(paths)
    with _manager(paths) as manager:
        second = manager.ensure_default_project(paths)
    with _manager(paths) as manager:
        third = manager.ensure_default_project(paths)

    assert first["id"] == second["id"] == third["id"] == DEFAULT_PROJECT_ID
    assert first["created_at"] == second["created_at"] == third["created_at"]
    assert first["root_path"] == second["root_path"] == third["root_path"]
    rows = _default_rows(paths)
    assert len(rows) == 1
    with _manager(paths) as manager:
        assert len(manager.list_projects(limit=1000)) == 1


def test_ensure_does_not_overwrite_existing_record_fields(paths: AppPaths) -> None:
    """已存在记录只补目录，不改写字段（用户可能对默认工作区做过 init-git）。"""
    with _manager(paths) as manager:
        manager.ensure_default_project(paths)
        manager._db.update_project(DEFAULT_PROJECT_ID, name="改过的名字")
    with _manager(paths) as manager:
        record = manager.ensure_default_project(paths)
    assert record["name"] == "改过的名字"


# ---------------------------------------------------------------------------
# 3. 目录被删后自动重建
# ---------------------------------------------------------------------------


def test_deleted_directory_is_recreated_without_new_row(paths: AppPaths) -> None:
    with _manager(paths) as manager:
        first = manager.ensure_default_project(paths)
    workspace = Path(str(first["root_path"]))
    assert workspace.is_dir()

    # 连上级 workspaces 一起删：重建必须带 parents=True
    _rmtree(paths.root / "workspaces")
    assert not workspace.exists()

    with _manager(paths) as manager:
        second = manager.ensure_default_project(paths)

    assert workspace.is_dir()
    assert second["id"] == DEFAULT_PROJECT_ID
    assert second["created_at"] == first["created_at"]
    assert len(_default_rows(paths)) == 1


# ---------------------------------------------------------------------------
# 4. GET /projects 一定包含 default
# ---------------------------------------------------------------------------


async def test_get_projects_includes_default(client: httpx.AsyncClient, home: Path) -> None:
    response = await client.get(API)
    assert response.status_code == 200, response.text
    items = response.json()
    default = [item for item in items if item["id"] == DEFAULT_PROJECT_ID]
    assert len(default) == 1, items
    assert default[0]["vcs_type"] == "plain"
    assert default[0]["name"] == "默认工作区"
    assert Path(default[0]["root_path"]).is_dir()
    assert default[0]["root_path"] == normalize_path(home / "workspaces" / "default")

    # 二次请求：仍然只有一条，且时间戳不变（真正的幂等）
    again = (await client.get(API)).json()
    assert [item["id"] for item in again] == [DEFAULT_PROJECT_ID]
    assert again[0]["created_at"] == default[0]["created_at"]


async def test_get_projects_recreates_missing_directory(
    client: httpx.AsyncClient, home: Path
) -> None:
    first = (await client.get(API)).json()[0]
    workspace = Path(first["root_path"])
    _rmtree(workspace)
    assert not workspace.exists()

    second = (await client.get(API)).json()[0]
    assert workspace.is_dir()
    assert second["created_at"] == first["created_at"]


async def test_get_projects_keeps_default_alongside_user_projects(
    client: httpx.AsyncClient, home: Path
) -> None:
    user_dir = home / "user-plain"
    user_dir.mkdir(parents=True, exist_ok=True)
    added = await client.post(API, json={"root_path": str(user_dir)})
    assert added.status_code == 201, added.text

    items = (await client.get(API)).json()
    ids = {item["id"] for item in items}
    assert DEFAULT_PROJECT_ID in ids
    assert added.json()["id"] in ids
    assert len(items) == 2


# ---------------------------------------------------------------------------
# 5. 删除被拒
# ---------------------------------------------------------------------------


async def test_delete_default_is_rejected_with_human_message(
    client: httpx.AsyncClient, paths: AppPaths
) -> None:
    assert (await client.get(API)).status_code == 200

    response = await client.delete(f"{API}/{DEFAULT_PROJECT_ID}")
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "DEFAULT_PROJECT_PROTECTED"
    assert "不能删除" in detail["message"]
    assert detail["hint"]

    # 记录与目录都还在，后续 GET 仍能拿到
    after = (await client.get(API)).json()
    assert [item["id"] for item in after] == [DEFAULT_PROJECT_ID]
    assert Path(after[0]["root_path"]).is_dir()
    assert len(_default_rows(paths)) == 1


def test_manager_delete_default_raises_before_db_delete(paths: AppPaths) -> None:
    with _manager(paths) as manager:
        manager.ensure_default_project(paths)
        with pytest.raises(ProjectError) as caught:
            manager.delete_project(DEFAULT_PROJECT_ID)
        assert caught.value.status_code == 400
        assert caught.value.code == "DEFAULT_PROJECT_PROTECTED"
        assert manager.get_project(DEFAULT_PROJECT_ID) is not None
