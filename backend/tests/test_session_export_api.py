"""``POST /api/v1/sessions/{session_id}/export`` 的真实行为测试。

覆盖本卡契约：

1. jsonl 导出成功：真实路径存在、内容 = 1 行会话头 + N 轮、``turns``/``bytes`` 与实际文件一致；
2. 缺省 body（不传 format）按 jsonl；
3. md 格式：人读标题与每轮小节；
4. 会话存在但没有轮次 → 200 + ``path=None`` / ``turns=0`` / ``reason="no_turns"``，
   **不建 exports 目录、不生成空文件**；
5. 会话不存在 → 404；
6. 非法 format → 422；
7. 写盘失败 → 500 且 detail 有可读原因（不吞异常）。

数据落 ``tmp_path``（``KOVEN_HOME`` 注入），断言只读真实文件与真实 SQLite，
不 mock 被测函数。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from koven.api.app import create_app
from koven.core.db import SwarmDB
from koven.runtime import handshake
from koven.storage.paths import AppPaths

TOKEN = "b7d2" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    target = tmp_path / "home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    handshake.set_handshake_token(TOKEN)
    try:
        yield target
    finally:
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


def export_url(session_id: str) -> str:
    return f"/api/v1/sessions/{session_id}/export"


def _seed_session(database: SwarmDB, *, title: str = "导出", turns: int = 0) -> str:
    project = database.create_project(name=f"export-{title}", root_path=str(Path.home() / "repo"))
    session = database.create_session(project_id=project["id"], title=title)
    for index in range(turns):
        database.add_chat_turn(
            session_id=session["id"],
            role="user" if index % 2 == 0 else "assistant",
            content=f"第 {index} 条消息",
        )
    return str(session["id"])


def test_export_jsonl_writes_real_file_and_reports_counts(
    client: TestClient, db: SwarmDB, home: Path
) -> None:
    session_id = _seed_session(db, title="jsonl 会话", turns=3)

    response = client.post(export_url(session_id), json={"format": "jsonl"}, headers=AUTH)

    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    assert data["session_id"] == session_id
    assert data["format"] == "jsonl"
    assert data["turns"] == 3
    assert data["reason"] is None

    exported = Path(data["path"])
    assert exported.is_absolute()
    assert exported.is_file()
    assert exported.name == f"{session_id}.jsonl"
    assert exported.parent.name.startswith("sessions-")
    assert exported.parent.parent == (home / "exports").resolve()
    assert data["bytes"] == exported.stat().st_size > 0

    lines = [line for line in exported.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1 + 3  # 1 行会话头 + 3 轮
    header = json.loads(lines[0])
    assert header["type"] == "session"
    assert header["id"] == session_id
    assert header["title"] == "jsonl 会话"
    first_turn = json.loads(lines[1])
    assert first_turn["type"] == "turn"
    assert first_turn["role"] == "user"
    assert first_turn["content"] == "第 0 条消息"


def test_export_defaults_to_jsonl_without_body(
    client: TestClient, db: SwarmDB, home: Path
) -> None:
    session_id = _seed_session(db, title="默认格式", turns=1)

    response = client.post(export_url(session_id), headers=AUTH)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["format"] == "jsonl"
    assert data["turns"] == 1
    path = Path(data["path"])
    assert path.suffix == ".jsonl"
    assert path.is_file()


def test_export_markdown_format(client: TestClient, db: SwarmDB) -> None:
    session_id = _seed_session(db, title="md 会话", turns=2)

    response = client.post(export_url(session_id), json={"format": "md"}, headers=AUTH)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["format"] == "md"
    assert data["turns"] == 2
    path = Path(data["path"])
    assert path.name == f"{session_id}.md"
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert "# md 会话" in text
    assert "## 1. user" in text
    assert "第 0 条消息" in text
    assert data["bytes"] == path.stat().st_size


def test_export_session_without_turns_writes_nothing(
    client: TestClient, db: SwarmDB, home: Path
) -> None:
    session_id = _seed_session(db, title="空会话", turns=0)

    response = client.post(export_url(session_id), json={"format": "jsonl"}, headers=AUTH)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "session_id": session_id,
        "path": None,
        "format": "jsonl",
        "turns": 0,
        "bytes": None,
        "reason": "no_turns",
    }
    # 不建目录、不生成空文件。
    assert not (home / "exports").exists()


def test_export_unknown_session_returns_404(client: TestClient) -> None:
    response = client.post(export_url("sess-missing"), json={"format": "jsonl"}, headers=AUTH)

    assert response.status_code == 404, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "SESSION_NOT_FOUND"
    assert "会话不存在" in detail["message"]


def test_export_invalid_format_returns_422(client: TestClient, db: SwarmDB) -> None:
    session_id = _seed_session(db, title="非法格式", turns=1)

    response = client.post(export_url(session_id), json={"format": "pdf"}, headers=AUTH)

    assert response.status_code == 422, response.text


def test_export_write_failure_returns_500_with_reason(
    client: TestClient, db: SwarmDB, home: Path
) -> None:
    session_id = _seed_session(db, title="写盘失败", turns=1)
    # 让 <home>/exports 变成普通文件：建目录必然失败。
    home.mkdir(parents=True, exist_ok=True)
    (home / "exports").write_text("not a directory", encoding="utf-8")

    response = client.post(export_url(session_id), json={"format": "jsonl"}, headers=AUTH)

    assert response.status_code == 500, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "EXPORT_WRITE_FAILED"
    assert "创建导出目录失败" in detail["message"]
