"""看板卡片状态 PATCH（``PATCH /api/v1/cards/{card_id}``）验收。

覆盖：

1. 成功改列 → 204 之外的真实 200 + 更新后的整行，且**快照读到新值**；
2. 卡不存在 → 404 ``CARD_NOT_FOUND``；
3. 会话对不上 / 会话不存在 → 404（不误改别的会话的卡）；
4. 非法 ``status`` → 422，且库里那一行保持原值（不是先写坏再报错）。

数据只落在仓库内 ``.tmp/cards-api-*``，不碰用户目录。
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
from koven.core.session_manager import SessionError, SessionManager
from koven.runtime import handshake
from koven.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "cards-api-home"
FIXTURE_REPOS = REPO_ROOT / ".tmp" / "cards-api-repos"

TOKEN = "c7aa" * 16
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
    project = client.post("/api/v1/projects", json={"root_path": str(root)})
    assert project.status_code == 201, project.text
    return str(project.json()["id"])


def _session(
    client: TestClient, project_id: str, title: str = "看板", *, mode: str = "readonly_head"
) -> dict:
    """只读会话可并行多个（不加写锁），足够覆盖看板 PATCH 的会话归属校验。"""
    created = client.post(
        f"/api/v1/projects/{project_id}/sessions",
        json={"title": title, "workspace_mode": mode},
    )
    assert created.status_code == 201, created.text
    return created.json()


def _seed_card(session_id: str, *, status: str = "contract") -> dict:
    with _db() as db:
        run = db.create_run(session_id=session_id, title="wave-1", goal="看板状态")
        return db.create_card(
            session_id=session_id,
            run_id=str(run["id"]),
            role="backend",
            title="拖到 done 的任务",
            goal="验证 PATCH /cards/{id}",
            wave=1,
            status=status,
        )


def _snapshot_card(client: TestClient, session_id: str, card_id: str) -> dict:
    snapshot = client.get(f"/api/v1/sessions/{session_id}/snapshot")
    assert snapshot.status_code == 200, snapshot.text
    for run in snapshot.json()["runs"]:
        for wave in run["waves"]:
            for card in wave["cards"]:
                if card["id"] == card_id:
                    return card
    raise AssertionError(f"snapshot 里找不到卡片 {card_id}")


# ---------------------------------------------------------------------------
# 1. 成功改列
# ---------------------------------------------------------------------------


def test_patch_card_status_returns_updated_row_and_snapshot_sees_it(
    client: TestClient, project_root: Path
) -> None:
    project_id = _project(client, project_root)
    session = _session(client, project_id)
    card = _seed_card(str(session["id"]))

    response = client.patch(f"/api/v1/cards/{card['id']}", json={"status": "done"}, headers=AUTH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == card["id"]
    assert body["session_id"] == session["id"]
    assert body["status"] == "done"
    # 只改状态：别的字段原样保留（不是整行重写）。
    assert body["title"] == "拖到 done 的任务"
    assert body["role"] == "backend"
    assert body["wave"] == 1

    assert _snapshot_card(client, session["id"], card["id"])["status"] == "done"

    with _db() as db:
        assert str(db.find_card(card["id"])["status"]) == "done"


def test_patch_card_accepts_every_legal_status(client: TestClient, project_root: Path) -> None:
    session = _session(client, _project(client, project_root), "全列")
    card = _seed_card(str(session["id"]))
    for status in ("developing", "review", "blocked", "interrupted", "contract", "done"):
        response = client.patch(
            f"/api/v1/cards/{card['id']}",
            json={"status": status, "session_id": session["id"]},
            headers=AUTH,
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == status


# ---------------------------------------------------------------------------
# 2. 404：卡不存在 / 会话对不上
# ---------------------------------------------------------------------------


def test_patch_unknown_card_is_404(client: TestClient) -> None:
    response = client.patch("/api/v1/cards/card-does-not-exist", json={"status": "done"}, headers=AUTH)
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "CARD_NOT_FOUND"


def test_patch_card_with_wrong_session_is_404(client: TestClient, project_root: Path) -> None:
    project_id = _project(client, project_root)
    first = _session(client, project_id, "甲")
    second = _session(client, project_id, "乙")
    card = _seed_card(str(first["id"]))

    response = client.patch(
        f"/api/v1/cards/{card['id']}",
        json={"status": "done", "session_id": second["id"]},
        headers=AUTH,
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "CARD_NOT_FOUND"

    response = client.patch(
        f"/api/v1/cards/{card['id']}",
        json={"status": "done", "session_id": "sess-missing"},
        headers=AUTH,
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "SESSION_NOT_FOUND"

    with _db() as db:
        assert str(db.find_card(card["id"])["status"]) == "contract"


# ---------------------------------------------------------------------------
# 3. 非法值：422，且不落库
# ---------------------------------------------------------------------------


def test_patch_invalid_status_is_422_and_row_untouched(
    client: TestClient, project_root: Path
) -> None:
    session = _session(client, _project(client, project_root), "非法值")
    card = _seed_card(str(session["id"]))

    response = client.patch(
        f"/api/v1/cards/{card['id']}", json={"status": "flying"}, headers=AUTH
    )
    assert response.status_code == 422, response.text

    with _db() as db:
        assert str(db.find_card(card["id"])["status"]) == "contract"


def test_patch_missing_status_is_422(client: TestClient, project_root: Path) -> None:
    session = _session(client, _project(client, project_root), "缺字段")
    card = _seed_card(str(session["id"]))
    response = client.patch(f"/api/v1/cards/{card['id']}", json={}, headers=AUTH)
    assert response.status_code == 422, response.text


# ---------------------------------------------------------------------------
# 4. 核心层兜底：直接调用也拒绝非法值（不是只靠 API 的 422）
# ---------------------------------------------------------------------------


def test_core_update_card_status_rejects_invalid_value(
    fixture_home: Path, project_root: Path
) -> None:
    with _db() as db:
        project = db.create_project(name="core", root_path=str(project_root), vcs_type="plain")
        session = db.create_session(
            project_id=str(project["id"]), title="core", workspace_mode="direct_workspace"
        )
    card = _seed_card(str(session["id"]))

    with SessionManager() as manager:
        with pytest.raises(SessionError) as excinfo:
            manager.update_card_status(card["id"], status="flying")
        assert excinfo.value.code == "CARD_STATUS_INVALID"
        assert excinfo.value.status_code == 400
        with pytest.raises(SessionError) as missing:
            manager.update_card_status("card-missing", status="done")
        assert missing.value.code == "CARD_NOT_FOUND"
        assert missing.value.status_code == 404
