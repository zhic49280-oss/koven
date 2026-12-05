"""``POST /api/v1/sessions/{session_id}/compact`` 的真实行为测试。

覆盖本卡契约：

1. 有可折叠内容 + 目录里能查到窗口：真折、真数字（``before > after``）、
   ``window`` 来自 ``model_catalog``、``folded_turns`` 与 ``chat_turns`` 的
   ``is_compacted`` 一致、``compaction_runs`` 走到 ``committed``；
2. **无窗口不假装成功**：``window=null`` + ``window_source="unavailable"`` +
   两个 ``ratio`` 都是 ``null``（不拿估算值当窗口），但折叠本身是真发生的
   （``is_compacted`` 可回读）且 ``before - after`` 与释放量一致；
3. 没有可折叠内容：``ok=true`` + ``folded_turns=0`` + ``reason="nothing_to_fold"``，
   且 ``before == after``（不假装压了）；
4. 会话不存在 404；空会话 id 422。

数据全落 ``tmp_path``（``KOVEN_HOME`` 注入），断言只读真实 SQLite 与 HTTP 响应。
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from koven.api.app import create_app
from koven.core import token_meter
from koven.core.db import SwarmDB
from koven.core.session_maintenance import compact_session
from koven.runtime import handshake
from koven.storage import model_catalog
from koven.storage.paths import AppPaths

TOKEN = "c0de" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}

#: ``estimate_message("user", "中" * 1000)`` = 1000 CJK token + 4 角色框。
TURN_TOKENS = 1004
#: 折叠夹具：20 轮 → 保留最近 12 轮（config 默认），保护头 2 轮 → 折 6 轮。
TOTAL_TURNS = 20
EXPECTED_FOLDED = 6
KEEP_RECENT_TURNS = 12


def compact_url(session_id: str) -> str:
    return f"/api/v1/sessions/{session_id}/compact"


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


def _seed_session(database: SwarmDB, title: str = "compact") -> dict[str, Any]:
    project = database.create_project(
        name=f"compact-api-{title}", root_path=str(Path.home() / "repo" / title)
    )
    return database.create_session(project_id=project["id"], title=title)


def _seed_turns(database: SwarmDB, session_id: str, count: int = TOTAL_TURNS) -> None:
    """交替写 user / architect 轮，内容够长以便折叠真的释放 token。"""

    for index in range(count):
        role = "user" if index % 2 == 0 else "architect"
        database.add_chat_turn(
            session_id=session_id, role=role, content=f"{index:03d}" + "中" * 1000
        )


def _seed_window(window: int) -> None:
    written = model_catalog.upsert_many(
        [{"provider_id": "openai", "model": "gpt-4o", "context_window": window}],
        "probe",
    )
    assert written == 1


def _usage_row(database: SwarmDB, session_id: str) -> None:
    database.add_llm_request(
        session_id=session_id,
        provider="openai",
        model="gpt-4o",
        purpose="chat",
        prompt_tokens=1000,
        completion_tokens=100,
        cached_tokens=0,
        latency_ms=1000,
    )


def _measure(database: SwarmDB, session_id: str) -> int:
    return int(token_meter.TokenMeter(database).measure(session_id).total_tokens)


def _compacted_ids(database: SwarmDB, session_id: str) -> list[str]:
    return [
        str(turn["id"])
        for turn in database.list_turns(session_id, limit=1_000_000)
        if int(turn.get("is_compacted") or 0) == 1
    ]


# ---------------------------------------------------------------------------
# (a) 成功：真折叠 + 真实数字 + 目录窗口
# ---------------------------------------------------------------------------


def test_compact_folds_and_reports_real_tokens(client: TestClient, db: SwarmDB) -> None:
    session = _seed_session(db)
    sid = str(session["id"])
    _seed_turns(db, sid)
    _seed_window(8000)
    _usage_row(db, sid)
    before = _measure(db, sid)

    response = client.post(compact_url(sid), headers=AUTH)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["strategy"] == "fold"
    assert body["window"] == 8000
    assert body["window_source"] == "model_catalog"
    assert body["keep_recent_turns"] == KEEP_RECENT_TURNS
    assert body["folded_turns"] == EXPECTED_FOLDED
    assert body["reason"] == ""
    assert body["handoff_used"] is False

    # 真实数字：before 来自 token_meter，after 真的更小。
    assert body["before_tokens"] == before
    assert body["after_tokens"] is not None
    assert body["after_tokens"] < body["before_tokens"]
    assert body["before_ratio"] == pytest.approx(before / 8000.0)
    assert body["after_ratio"] == pytest.approx(body["after_tokens"] / 8000.0)

    # 折叠真的落库：恰好 EXPECTED_FOLDED 行被标 is_compacted。
    assert len(_compacted_ids(db, sid)) == EXPECTED_FOLDED

    # 写前日志走到了 committed，且不是 failed。
    runs = db.list_compaction_runs(sid)
    assert runs, "折叠必须留下 compaction_runs 记录"
    latest = runs[-1]
    assert str(latest.get("stage") or "") == "committed"
    assert int(latest.get("shadowed_from_seq") or 0) >= 3
    assert int(latest.get("shadowed_to_seq") or 0) >= int(latest.get("shadowed_from_seq") or 0)


def test_compact_second_call_reports_nothing_to_fold(client: TestClient, db: SwarmDB) -> None:
    """折叠完再折一次：没有可选轮次 → 计数 0 + reason，不重复压。"""

    session = _seed_session(db, title="twice")
    sid = str(session["id"])
    _seed_turns(db, sid)
    _seed_window(8000)
    _usage_row(db, sid)
    assert client.post(compact_url(sid), headers=AUTH).status_code == 200

    response = client.post(compact_url(sid), headers=AUTH)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["folded_turns"] == 0
    assert body["reason"] == "nothing_to_fold"
    # 没压就不许改数字。
    assert body["after_tokens"] == body["before_tokens"]


# ---------------------------------------------------------------------------
# (b) 无窗口：null 窗口 + null 比例，但折叠仍真实发生
# ---------------------------------------------------------------------------


def test_compact_without_catalog_window_does_not_fake_ratios(
    client: TestClient, db: SwarmDB
) -> None:
    session = _seed_session(db, title="no-window")
    sid = str(session["id"])
    _seed_turns(db, sid)
    # 台账用的是目录里没有的 provider/model：窗口必须 unavailable。
    db.add_llm_request(
        session_id=sid,
        provider="ghost",
        model="ghost-1m",
        purpose="chat",
        prompt_tokens=1000,
        completion_tokens=10,
        cached_tokens=0,
        latency_ms=1000,
    )
    before = _measure(db, sid)

    response = client.post(compact_url(sid), headers=AUTH)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["window"] is None
    assert body["window_source"] == "unavailable"
    # 没有窗口就不许有比例（不拿估算值当窗口）。
    assert body["before_ratio"] is None
    assert body["after_ratio"] is None
    # 但折叠是真发生的：token 真的降了，且 is_compacted 可回读。
    assert body["folded_turns"] == EXPECTED_FOLDED
    assert body["before_tokens"] == before
    assert body["after_tokens"] < body["before_tokens"]
    assert len(_compacted_ids(db, sid)) == EXPECTED_FOLDED


def test_compact_without_window_and_nothing_to_fold(client: TestClient, db: SwarmDB) -> None:
    """无窗口 + 没有可折叠内容：三个 null/0 都要如实给，不能编一个比例。"""

    session = _seed_session(db, title="no-window-empty")
    sid = str(session["id"])
    _seed_turns(db, sid, count=3)  # 3 轮 < 保护头 2 + 保留 12

    body = client.post(compact_url(sid), headers=AUTH).json()

    assert body["ok"] is True
    assert body["window"] is None
    assert body["window_source"] == "unavailable"
    assert body["before_ratio"] is None
    assert body["after_ratio"] is None
    assert body["folded_turns"] == 0
    assert body["reason"] == "nothing_to_fold"
    assert body["after_tokens"] == body["before_tokens"]
    assert _compacted_ids(db, sid) == []


# ---------------------------------------------------------------------------
# (c) 空会话：没有 turn 就没有可测 token（null，不是 0）
# ---------------------------------------------------------------------------


def test_compact_empty_session_returns_nulls(client: TestClient, db: SwarmDB) -> None:
    session = _seed_session(db, title="empty")

    body = client.post(compact_url(str(session["id"])), headers=AUTH).json()

    assert body["ok"] is True
    assert body["folded_turns"] == 0
    assert body["reason"] == "nothing_to_fold"
    assert body["before_tokens"] is None
    assert body["after_tokens"] is None


# ---------------------------------------------------------------------------
# (d) 并发：同一会话的两个 compact 串行，不会重复折叠
# ---------------------------------------------------------------------------


def test_concurrent_compact_is_serialized(home: Path, db: SwarmDB) -> None:
    """两个线程同时折同一会话：一个真折，另一个拿到 nothing_to_fold。

    ``compaction_runs`` 只记阶段、不提供互斥，因此这里验的是进程内会话锁：
    若没有锁，两个线程会各自读到「未折叠」的候选集并重复标记。
    """

    session = _seed_session(db, title="concurrent")
    sid = str(session["id"])
    _seed_turns(db, sid)
    _seed_window(8000)
    _usage_row(db, sid)

    results: list[dict[str, Any]] = []
    barrier = threading.Barrier(2)

    def worker() -> None:
        database = SwarmDB(AppPaths().db_path)
        try:
            barrier.wait(timeout=5)
            payload = compact_session(
                database, sid, pressure_threshold=0.75, keep_recent_turns=KEEP_RECENT_TURNS
            )
            results.append(payload or {})
        finally:
            database.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert len(results) == 2, results
    assert sorted(int(item.get("folded_turns") or 0) for item in results) == [0, EXPECTED_FOLDED]
    # 只有一次折叠：6 行被标记，而不是 12 行。
    assert len(_compacted_ids(db, sid)) == EXPECTED_FOLDED


# ---------------------------------------------------------------------------
# (e) 404 / 422
# ---------------------------------------------------------------------------


def test_compact_unknown_session_returns_404(client: TestClient, db: SwarmDB) -> None:
    response = client.post(compact_url("sess-does-not-exist"), headers=AUTH)

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "SESSION_NOT_FOUND"


def test_compact_blank_session_id_returns_422(client: TestClient, db: SwarmDB) -> None:
    response = client.post(compact_url("%20"), headers=AUTH)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "INVALID_SESSION_ID"


def test_compact_requires_bearer_token(client: TestClient, db: SwarmDB) -> None:
    session = _seed_session(db, title="auth")

    response = client.post(compact_url(str(session["id"])))

    assert response.status_code == 401, response.text
