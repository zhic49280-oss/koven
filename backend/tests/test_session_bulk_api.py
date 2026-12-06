"""会话批量操作（``POST /api/v1/sessions/batch``）验收。

覆盖：

1. ``delete``：多个会话真的被删（GET 404 / 库行消失），**中间夹一个不存在的
   id 也不影响其他条**，结果顺序 = 请求顺序；
2. ``archive``：走 PATCH 的 ``archived=True`` 语义（``archived_at`` 有值、行还在）；
3. 非法 ``action`` / 空 ``ids`` → 422；
4. 重复 id 只执行一次（不会第二次假 404 把结果染红）。

数据只落在仓库内 ``.tmp/batch-api-*``，不碰用户目录。
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from koven.api.app import create_app
from koven.core.db import SwarmDB
from koven.runtime import handshake
from koven.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "batch-api-home"
FIXTURE_REPOS = REPO_ROOT / ".tmp" / "batch-api-repos"

TOKEN = "b8aa" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
MISSING = "sess-does-not-exist"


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
    monkeypatch.setenv("KOVEN_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    _rmtree(FIXTURE_HOME)


@pytest.fixture()
def project_root() -> Iterator[Path]:
    root = FIXTURE_REPOS / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=False)
    yield root
    _rmtree(root)


@pytest.fixture()
def client(fixture_home: Path) -> Iterator[TestClient]:
    handshake.set_handshake_token(TOKEN)
    with TestClient(create_app()) as test_client:
        test_client.headers.update(AUTH)
        yield test_client
    handshake.clear_handshake_token()


def _db() -> SwarmDB:
    return SwarmDB(AppPaths().db_path)


def _project(client: TestClient, root: Path) -> str:
    response = client.post("/api/v1/projects", json={"root_path": str(root)})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _session(client: TestClient, project_id: str, title: str) -> str:
    """只读会话：同一非 Git 项目可并行多个（``direct_workspace`` 有项目级互斥锁）。"""
    response = client.post(
        f"/api/v1/projects/{project_id}/sessions",
        json={"title": title, "workspace_mode": "readonly_head"},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _results(response) -> list[dict]:  # noqa: ANN001 - TestClient Response
    assert response.status_code == 200, response.text
    return response.json()["results"]


# ---------------------------------------------------------------------------
# 1. delete：逐条真实删除 + 部分失败不影响其他
# ---------------------------------------------------------------------------


def test_batch_delete_removes_sessions_and_isolates_failure(
    client: TestClient, project_root: Path
) -> None:
    project_id = _project(client, project_root)
    first = _session(client, project_id, "删一")
    second = _session(client, project_id, "删二")
    survivor = _session(client, project_id, "别动我")

    response = client.post(
        "/api/v1/sessions/batch",
        json={"ids": [first, MISSING, second], "action": "delete"},
    )
    results = _results(response)
    assert [item["id"] for item in results] == [first, MISSING, second]
    assert [item["ok"] for item in results] == [True, False, True]
    assert results[1]["code"] == "SESSION_NOT_FOUND"
    assert results[1]["error"], "失败条必须带真实原因，不能只给 ok=false"
    assert results[0]["error"] is None

    assert client.get(f"/api/v1/sessions/{first}").status_code == 404
    assert client.get(f"/api/v1/sessions/{second}").status_code == 404
    assert client.get(f"/api/v1/sessions/{survivor}").status_code == 200
    with _db() as db:
        assert db.get_session(first) is None
        assert db.get_session(second) is None
        assert db.get_session(survivor) is not None


def test_batch_delete_reports_every_missing_id(client: TestClient, project_root: Path) -> None:
    """全都不存在时整批仍是 200 + 每条失败，而不是把请求打成 500。"""
    response = client.post(
        "/api/v1/sessions/batch",
        json={"ids": [MISSING, "sess-also-missing"], "action": "delete"},
    )
    results = _results(response)
    assert [item["ok"] for item in results] == [False, False]
    assert {item["code"] for item in results} == {"SESSION_NOT_FOUND"}


# ---------------------------------------------------------------------------
# 2. archive：等同 PATCH archived=true
# ---------------------------------------------------------------------------


def test_batch_archive_keeps_rows_and_sets_archived_at(
    client: TestClient, project_root: Path
) -> None:
    project_id = _project(client, project_root)
    target = _session(client, project_id, "归档我")
    other = _session(client, project_id, "留着")

    results = _results(
        client.post(
            "/api/v1/sessions/batch",
            json={"ids": [target, MISSING], "action": "archive"},
        )
    )
    assert [item["ok"] for item in results] == [True, False]
    assert results[1]["code"] == "SESSION_NOT_FOUND"

    archived = client.get(f"/api/v1/sessions/{target}")
    assert archived.status_code == 200, archived.text
    payload = archived.json()
    assert payload["archived_at"] is not None
    # PATCH 语义：归档不改 status（status 仍是 active，靠 archived_at 折叠）。
    assert payload["status"] == "active"

    listing = client.get(f"/api/v1/projects/{project_id}/sessions")
    assert listing.status_code == 200, listing.text
    rows = {row["id"]: row for row in listing.json()}
    assert rows[target]["archived_at"] is not None
    assert rows[other]["archived_at"] is None


# ---------------------------------------------------------------------------
# 3. 参数校验
# ---------------------------------------------------------------------------


def test_batch_rejects_unknown_action(client: TestClient) -> None:
    response = client.post(
        "/api/v1/sessions/batch", json={"ids": ["sess-x"], "action": "explode"}
    )
    assert response.status_code == 422, response.text


def test_batch_rejects_empty_ids(client: TestClient) -> None:
    response = client.post("/api/v1/sessions/batch", json={"ids": [], "action": "delete"})
    assert response.status_code == 422, response.text


def test_batch_rejects_extra_fields(client: TestClient) -> None:
    """契约外的字段直接 422，避免前端以为某个没接线的开关生效了。"""
    response = client.post(
        "/api/v1/sessions/batch",
        json={"ids": ["sess-x"], "action": "delete", "force": True},
    )
    assert response.status_code == 422, response.text


# ---------------------------------------------------------------------------
# 4. 重复 id：只执行一次
# ---------------------------------------------------------------------------


def test_batch_dedupes_repeated_ids(client: TestClient, project_root: Path) -> None:
    project_id = _project(client, project_root)
    sid = _session(client, project_id, "重复")
    results = _results(
        client.post(
            "/api/v1/sessions/batch", json={"ids": [sid, sid], "action": "delete"}
        )
    )
    assert len(results) == 1
    assert results[0]["ok"] is True
