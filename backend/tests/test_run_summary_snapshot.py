"""P0-1 验收：结果卡读 ``runs.summary_json``（v8 收口摘要）。

覆盖四条：

1. 已收口 Run：``snapshot.runs[]`` 直接回填 ``summary/files/error_code``（保序去重）；
2. 卡住的 Run：``error_code`` 原样带出，前端结果卡能显示错误码；
3. 未收口的 Run：``summary_json`` 只有 ``{"idempotency_key": ...}`` 时三项必须为空，
   不得把幂等键当摘要；
4. 坏 JSON：当作没有摘要，不抛错。

磁盘数据只落在仓库内 ``.tmp/p0s``（DEV_SWARM_HOME）与 ``.tmp/p0s-r``（项目根），
teardown 全量删除。
"""

from __future__ import annotations

import json
import shutil
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx
import pytest

from dev_swarm.api.app import create_app
from dev_swarm.core.db import SwarmDB
from dev_swarm.core.session_manager import SessionManager
from dev_swarm.runtime import handshake
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "p0s"
FIXTURE_REPOS = REPO_ROOT / ".tmp" / "p0s-r"

TOKEN = "p0s0" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
async def client(fixture_home: Path) -> AsyncIterator[httpx.AsyncClient]:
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


def _rmtree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture()
def fixture_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    _rmtree(FIXTURE_HOME)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    _rmtree(FIXTURE_HOME)


@pytest.fixture()
def project_root() -> Iterator[Path]:
    root = FIXTURE_REPOS / "repo"
    _rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    yield root
    _rmtree(FIXTURE_REPOS)


def _db() -> SwarmDB:
    return SwarmDB(AppPaths().db_path)


def _seed_run(root: Path, *, phase: str = "completed") -> tuple[str, str]:
    """建一个 plain 项目 + 会话 + Run，返回 ``(session_id, run_id)``。"""

    with _db() as db:
        project = db.create_project(name="p0s", root_path=str(root), vcs_type="plain")
        session = db.create_session(
            project_id=str(project["id"]),
            title="结果卡摘要",
            workspace_mode="direct_workspace",
        )
        run = db.create_run(
            session_id=str(session["id"]),
            title="登录修复",
            goal="修复登录态丢失",
            mode="collab",
        )
        db.update_run(str(session["id"]), str(run["id"]), phase=phase)
        return str(session["id"]), str(run["id"])


def _write_summary_json(session_id: str, run_id: str, payload: object) -> None:
    """模拟 v8 写入侧（orchestrator / batch_runner 直写该列）。"""

    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    with _db() as db:
        with db.tx() as conn:
            conn.execute(
                "UPDATE runs SET summary_json = ? WHERE id = ? AND session_id = ?",
                (text, run_id, session_id),
            )


def _snapshot_run(session_id: str) -> dict:
    with SessionManager() as manager:
        payload = manager.snapshot_tree(session_id)
    assert len(payload["runs"]) == 1, payload["runs"]
    return payload["runs"][0]


def test_snapshot_backfills_closeout_summary(
    fixture_home: Path, project_root: Path
) -> None:
    session_id, run_id = _seed_run(project_root)
    _write_summary_json(
        session_id,
        run_id,
        {
            "summary": "登录态已在 3 处修复，测试通过",
            "files": ["backend/app.py", "apps/desktop/src/auth.ts", "backend/app.py"],
            "error_code": "",
        },
    )

    run = _snapshot_run(session_id)
    assert run["phase"] == "completed"
    assert run["summary"] == "登录态已在 3 处修复，测试通过"
    assert run["files"] == ["backend/app.py", "apps/desktop/src/auth.ts"]
    assert run["error_code"] == ""


def test_snapshot_backfills_blocked_error_code(
    fixture_home: Path, project_root: Path
) -> None:
    session_id, run_id = _seed_run(project_root, phase="blocked")
    _write_summary_json(
        session_id,
        run_id,
        {"summary": "", "files": [], "error_code": "BLOCKED"},
    )

    run = _snapshot_run(session_id)
    assert run["summary"] == ""
    assert run["files"] == []
    assert run["error_code"] == "BLOCKED"


def test_unclosed_run_is_not_rendered_as_summary(
    fixture_home: Path, project_root: Path
) -> None:
    """未收口 Run 的 summary_json 只有幂等键：三项必须为空，不能当摘要。"""

    session_id, run_id = _seed_run(project_root, phase="planning")
    _write_summary_json(session_id, run_id, {"idempotency_key": "abc123def456"})

    run = _snapshot_run(session_id)
    assert run["summary"] == ""
    assert run["files"] == []
    assert run["error_code"] == ""
    # 幂等键仍在原始列里（复用逻辑要用），但不会被拍平成摘要字段。
    assert "idempotency_key" in json.loads(run["summary_json"])


def test_malformed_summary_json_is_treated_as_empty(
    fixture_home: Path, project_root: Path
) -> None:
    session_id, run_id = _seed_run(project_root)
    _write_summary_json(session_id, run_id, "{not-json")

    run = _snapshot_run(session_id)
    assert run["summary"] == ""
    assert run["files"] == []
    assert run["error_code"] == ""


async def test_snapshot_endpoint_returns_flattened_summary(
    client: httpx.AsyncClient, project_root: Path
) -> None:
    """HTTP 结果卡接口：`/snapshot` 的 run 行带拍平后的三项。"""

    project = await client.post("/api/v1/projects", json={"root_path": str(project_root)})
    assert project.status_code == 201, project.text
    created = await client.post(
        f"/api/v1/projects/{project.json()['id']}/sessions",
        json={"title": "结果卡接口", "workspace_mode": "direct_workspace"},
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]

    with _db() as db:
        run = db.create_run(session_id=session_id, title="接口摘要", goal="回填 summary")
        db.update_run(session_id, str(run["id"]), phase="completed")
    _write_summary_json(
        session_id,
        str(run["id"]),
        {"summary": "接口层已回填", "files": ["backend/app.py"], "error_code": ""},
    )

    snapshot = await client.get(f"/api/v1/sessions/{session_id}/snapshot")
    assert snapshot.status_code == 200, snapshot.text
    row = snapshot.json()["runs"][0]
    assert row["summary"] == "接口层已回填"
    assert row["files"] == ["backend/app.py"]
    assert row["error_code"] == ""
