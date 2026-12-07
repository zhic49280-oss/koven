"""Tests for the 4 v5 backend API gaps + preset deduplication."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from koven.api import swarm_service as swarm_service_module
from koven.api.app import create_app
from koven.api.swarm_service import SwarmService
from koven.core.db import SwarmDB
from koven.core.migrations import MIGRATIONS
from koven.runtime import event_bus as event_bus_module
from koven.runtime import handshake
from koven.storage.paths import AppPaths

TOKEN = "v5gap" * 10
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    target = tmp_path / "home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    bus = event_bus_module.EventBus()
    monkeypatch.setattr(event_bus_module, "EVENT_BUS", bus)
    monkeypatch.setattr(swarm_service_module, "EVENT_BUS", bus)
    SwarmService.reset_instance()
    handshake.set_handshake_token(TOKEN)
    try:
        yield target
    finally:
        SwarmService.reset_instance()
        handshake.clear_handshake_token()


@pytest.fixture()
def db(home: Path) -> Iterator[SwarmDB]:
    database = SwarmDB(AppPaths().db_path)
    try:
        yield database
    finally:
        database.close()


@pytest.fixture()
def client(home: Path) -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client


def test_migration_v17_and_project_metadata_patch(
    client: TestClient, db: SwarmDB, tmp_path: Path
) -> None:
    assert db.schema_version == max(version for version, _sql, _desc in MIGRATIONS) >= 17

    repo = tmp_path / "demo-repo"
    repo.mkdir()
    created = client.post("/api/v1/projects", json={"root_path": str(repo)}, headers=AUTH)
    assert created.status_code == 201, created.text
    pid = created.json()["id"]

    patched = client.patch(
        f"/api/v1/projects/{pid}",
        json={"name": "Renamed Studio", "icon": "foundry", "color": "#4f8df7"},
        headers=AUTH,
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["name"] == "Renamed Studio"
    assert body["icon"] == "foundry"
    assert body["color"] == "#4f8df7"

    empty_name = client.patch(
        f"/api/v1/projects/{pid}",
        json={"name": "   "},
        headers=AUTH,
    )
    assert empty_name.status_code == 400


def test_project_tree_and_file_read_with_path_guard(
    client: TestClient, tmp_path: Path
) -> None:
    repo = tmp_path / "tree-repo"
    (repo / "src").mkdir(parents=True)
    (repo / ".git").mkdir()
    (repo / ".git" / "config").write_bytes(b"[core]\n")
    (repo / "src" / "main.py").write_bytes(b"print('koven')\n")
    (repo / "src" / "logo.bin").write_bytes(b"\x89PNG\x00\x01\x02")
    outside = tmp_path / "secret.txt"
    outside.write_text("do-not-leak", encoding="utf-8")

    created = client.post("/api/v1/projects", json={"root_path": str(repo)}, headers=AUTH)
    assert created.status_code == 201, created.text
    pid = created.json()["id"]

    tree_resp = client.get(f"/api/v1/projects/{pid}/tree?max_depth=3", headers=AUTH)
    assert tree_resp.status_code == 200, tree_resp.text
    names = [node["name"] for node in tree_resp.json()["nodes"]]
    assert "src" in names
    assert ".git" not in names

    file_resp = client.get(
        f"/api/v1/projects/{pid}/file", params={"path": "src/main.py"}, headers=AUTH
    )
    assert file_resp.status_code == 200, file_resp.text
    assert file_resp.json()["content"] == "print('koven')\n"
    assert file_resp.json()["binary"] is False

    bin_resp = client.get(
        f"/api/v1/projects/{pid}/file", params={"path": "src/logo.bin"}, headers=AUTH
    )
    assert bin_resp.status_code == 200
    assert bin_resp.json()["binary"] is True
    assert bin_resp.json()["content"] == ""

    escape_tree = client.get(
        f"/api/v1/projects/{pid}/tree", params={"sub_path": "../"}, headers=AUTH
    )
    assert escape_tree.status_code == 400

    escape_file = client.get(
        f"/api/v1/projects/{pid}/file", params={"path": "../secret.txt"}, headers=AUTH
    )
    assert escape_file.status_code == 400

    git_file = client.get(
        f"/api/v1/projects/{pid}/file", params={"path": ".git/config"}, headers=AUTH
    )
    assert git_file.status_code == 403


def test_diff_comments_crud_and_path_validation(
    client: TestClient, db: SwarmDB, tmp_path: Path
) -> None:
    repo = tmp_path / "diff-repo"
    repo.mkdir()
    proj = db.create_project(name="diff-p", root_path=str(repo))
    sess = db.create_session(project_id=proj["id"], title="diff-s")
    sid = sess["id"]

    posted = client.post(
        f"/api/v1/sessions/{sid}/diff/comments",
        json={"file_path": "src/app.tsx", "line_number": 42, "body": "Check null guard"},
        headers=AUTH,
    )
    assert posted.status_code == 201, posted.text
    created = posted.json()
    assert created["file_path"] == "src/app.tsx"
    assert created["line_number"] == 42
    assert created["body"] == "Check null guard"

    listed = client.get(
        f"/api/v1/sessions/{sid}/diff/comments",
        params={"file_path": "src/app.tsx"},
        headers=AUTH,
    )
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    bad = client.post(
        f"/api/v1/sessions/{sid}/diff/comments",
        json={"file_path": "../outside.py", "line_number": 1, "body": "bad"},
        headers=AUTH,
    )
    assert bad.status_code == 400


def test_usage_by_role_measured_telemetry(
    client: TestClient, db: SwarmDB, tmp_path: Path
) -> None:
    repo = tmp_path / "usage-repo"
    repo.mkdir()
    proj = db.create_project(name="usage-p", root_path=str(repo))
    sess = db.create_session(project_id=proj["id"], title="usage-s")
    sid = sess["id"]

    empty = client.get(f"/api/v1/sessions/{sid}/usage", headers=AUTH)
    assert empty.status_code == 200
    assert empty.json()["by_role"] == []

    run = db.create_run(project_id=proj["id"], session_id=sid, title="run1", goal="g")
    card = db.create_card(
        session_id=sid,
        run_id=run["id"],
        wave=1,
        role="backend",
        title="impl",
        goal="do work",
    )
    db.add_llm_request(
        session_id=sid,
        provider="openai",
        model="gpt-4o",
        purpose="chat",
        prompt_tokens=300,
        completion_tokens=100,
        cached_tokens=50,
        latency_ms=500,
    )
    db.add_llm_request(
        session_id=sid,
        run_id=run["id"],
        card_id=card["id"],
        provider="openai",
        model="gpt-4o",
        purpose="chat",
        prompt_tokens=600,
        completion_tokens=200,
        cached_tokens=100,
        latency_ms=700,
    )
    # Failed request must be ignored in measured by_role breakdown
    db.add_llm_request(
        session_id=sid,
        run_id=run["id"],
        card_id=card["id"],
        provider="openai",
        model="gpt-4o",
        purpose="chat",
        prompt_tokens=999,
        completion_tokens=0,
        cached_tokens=0,
        latency_ms=200,
        error_code="RATE_LIMIT",
    )

    resp = client.get(f"/api/v1/sessions/{sid}/usage", headers=AUTH)
    assert resp.status_code == 200, resp.text
    by_role = {row["role"]: row for row in resp.json()["by_role"]}
    assert set(by_role) == {"architect", "backend"}
    assert by_role["architect"]["total_tokens"] == 400
    assert by_role["backend"]["total_tokens"] == 800
    assert by_role["backend"]["requests"] == 1
    assert "cost_usd" not in by_role["backend"]


def test_approval_ws_events_emitted(
    client: TestClient, db: SwarmDB, tmp_path: Path
) -> None:
    repo = tmp_path / "apr-repo"
    repo.mkdir()
    proj = db.create_project(name="apr-p", root_path=str(repo))
    sess = db.create_session(project_id=proj["id"], title="apr-s")

    service = SwarmService.instance()
    service.config.approvals.enabled = True
    gate = service.approval_gate()

    bus = event_bus_module.EVENT_BUS
    before_seq = bus.last_seq

    async def trigger_and_decide() -> None:
        task = asyncio.create_task(
            gate.request(
                session_id=sess["id"],
                tool_name="run_command",
                args={"cmd": "echo hi"},
                role="backend",
                reason="test",
            )
        )
        await asyncio.sleep(0.05)
        pending = db.list_tool_approvals(session_id=sess["id"], status="pending")
        assert len(pending) == 1
        await gate.decide(pending[0]["id"], decision="allow", scope="once", decided_by="ui")
        outcome = await task
        assert outcome.allowed is True

    asyncio.run(trigger_and_decide())

    async def collect() -> list[str]:
        sub = bus.subscribe(since_seq=before_seq)
        types: list[str] = []
        async for ev in sub:
            if isinstance(ev, dict):
                continue
            types.append(ev.type.value)
            if len(types) >= 2:
                break
        await sub.aclose()
        return types

    event_types = asyncio.run(collect())
    assert "approval.requested" in event_types
    assert "approval.decided" in event_types
