"""``POST /api/v1/sessions/{session_id}/prune`` 的真实行为测试。

覆盖本卡契约：

1. 只裁**可重放**的旧工具输出（默认保留最近 3 轮），占位行固定格式，
   ``by_tool`` / ``pruned_chars`` 与真实改写一致；
2. **最近 K 轮一律不动**：默认 3 轮内的工具输出逐字保留，K 可覆盖；
3. **绝不裁**：失败结果（``status != ok``）、``run_command``（证据来源）、
   ``koven_*`` 协作工具、被证据（``ev-*``）引用的输出；
4. **可审计**：每一次裁剪在 ``tool_prune_runs`` 留一行（session/turn_seq/tool/chars）；
5. ``tokens_before`` / ``tokens_after`` 来自 ``token_meter.estimate_text`` 的真实
   估算，裁完必须变小；
6. 无可裁 → ``ok=true`` + ``pruned_items=0`` + ``reason="no_prunable_outputs"``；
   会话不存在 404；参数越界 / 空 id 422。

数据全落 ``tmp_path``（``KOVEN_HOME`` 注入），轮次与工具日志都写入**确定的**
``created_at``，因此「哪条属于哪一轮」是真实可复现的，不靠 sleep。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from koven.api.app import create_app
from koven.core import token_meter
from koven.core.db import SwarmDB
from koven.runtime import handshake
from koven.storage.paths import AppPaths

TOKEN = "beef" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}

#: 每轮 user turn 的时间戳（秒），工具日志落在该轮之后一点点。
TURN_AT = [1000.0, 2000.0, 3000.0, 4000.0, 5000.0]
#: 默认保留最近 3 轮 → 只有 TURN_AT[0] / TURN_AT[1] 两轮的工具输出可裁。
KEEP = 3

WEB_SEARCH_OUTPUT = "web-search-" + "a" * 400
READ_FILE_OUTPUT = "read-file-" + "b" * 500
RECENT_SEARCH_OUTPUT = "recent-search-" + "c" * 300
RUN_COMMAND_OUTPUT = "pytest output " + "d" * 400
FAILED_OUTPUT = "[TOOL_ERROR] boom " + "e" * 400
KOVEN_OUTPUT = "card updated " + "f" * 400
EVIDENCE_OUTPUT = "[evidence_id=ev-1234abcd]\n" + "g" * 400
#: 落在「保留窗口的第一轮」（第 3 轮）——边界必须被保护，用来卡 >= 的边界错误。
BOUNDARY_OUTPUT = "boundary-search-" + "h" * 300


def prune_url(session_id: str, *, keep: int | None = None) -> str:
    url = f"/api/v1/sessions/{session_id}/prune"
    return f"{url}?keep_recent_turns={keep}" if keep is not None else url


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


def _seed_session(database: SwarmDB, title: str = "prune") -> dict[str, Any]:
    project = database.create_project(
        name=f"prune-api-{title}", root_path=str(Path.home() / "repo" / title)
    )
    return database.create_session(project_id=project["id"], title=title)


def _seed_turns(database: SwarmDB, session_id: str, count: int = 5) -> list[dict[str, Any]]:
    """写 ``count`` 个 user 轮（各带一条 architect 回复），时间戳确定递增。"""

    rows: list[dict[str, Any]] = []
    for index in range(count):
        at = TURN_AT[index]
        rows.append(
            database.add_chat_turn(
                session_id=session_id,
                role="user",
                content=f"问题 {index}",
                created_at=at,
            )
        )
        database.add_chat_turn(
            session_id=session_id,
            role="architect",
            content=f"回答 {index}",
            created_at=at + 0.5,
        )
    return rows


def _log(
    database: SwarmDB,
    session_id: str,
    *,
    tool: str,
    summary: str,
    created_at: float,
    status: str = "ok",
) -> dict[str, Any]:
    return database.log_tool_execution(
        session_id=session_id,
        actor_role="architect",
        tool_name=tool,
        result_summary=summary,
        status=status,
        duration_ms=10,
        created_at=created_at,
    )


def _seed_mixed_logs(database: SwarmDB, session_id: str) -> None:
    """旧轮（可裁）+ 最近 3 轮（不动）+ 各类排除项。"""

    # 第 1 轮（可裁）
    _log(database, session_id, tool="web_search", summary=WEB_SEARCH_OUTPUT, created_at=1500.0)
    _log(database, session_id, tool="read_file", summary=READ_FILE_OUTPUT, created_at=1600.0)
    # 第 2 轮（可裁的只有 read_file；其余是排除项）
    _log(database, session_id, tool="run_command", summary=RUN_COMMAND_OUTPUT, created_at=2500.0)
    _log(database, session_id, tool="web_search", summary=FAILED_OUTPUT, created_at=2600.0, status="error")
    _log(database, session_id, tool="koven_pin_memory", summary=KOVEN_OUTPUT, created_at=2700.0)
    _log(database, session_id, tool="web_extract", summary=EVIDENCE_OUTPUT, created_at=2800.0)
    _log(database, session_id, tool="read_file", summary=READ_FILE_OUTPUT, created_at=2900.0)
    # 第 3 轮 = 保留窗口的第一轮：可裁工具的输出也必须原样留下（>= 边界）。
    _log(database, session_id, tool="web_search", summary=BOUNDARY_OUTPUT, created_at=3500.0)
    # 第 5 轮（最近 K 轮内，一律不动）
    _log(database, session_id, tool="web_search", summary=RECENT_SEARCH_OUTPUT, created_at=5500.0)


def _summary_of(database: SwarmDB, session_id: str, tool: str, created_at: float) -> str:
    for row in database.list_tool_logs(session_id, limit=1_000_000):
        if str(row["tool_name"]) == tool and abs(float(row["created_at"]) - created_at) < 1e-6:
            return str(row["result_summary"])
    raise AssertionError(f"未找到 {tool}@{created_at} 的日志行")


# ---------------------------------------------------------------------------
# (a) 成功：只裁旧的可重放输出，占位行与审计账本都对
# ---------------------------------------------------------------------------


def test_prune_only_old_replayable_outputs(client: TestClient, db: SwarmDB) -> None:
    session = _seed_session(db)
    sid = str(session["id"])
    turns = _seed_turns(db, sid)
    _seed_mixed_logs(db, sid)

    response = client.post(prune_url(sid), headers=AUTH)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["reason"] == "pruned"
    assert body["kept_recent_turns"] == KEEP
    # 第 1 轮 web_search / read_file + 第 2 轮 read_file = 3 条。
    assert body["pruned_items"] == 3
    assert body["by_tool"] == {"read_file": 2, "web_search": 1}
    assert body["pruned_chars"] == len(WEB_SEARCH_OUTPUT) + 2 * len(READ_FILE_OUTPUT)

    # 真实 token 估算：裁完必须更小，且差值来自被裁文本。
    assert body["token_source"] == "tool_outputs"
    assert body["tokens_before"] is not None and body["tokens_after"] is not None
    assert body["tokens_after"] < body["tokens_before"]

    # 占位行格式固定，原字符数写进占位。
    placeholder = _summary_of(db, sid, "web_search", 1500.0)
    assert placeholder == f"[已裁剪 web_search：{len(WEB_SEARCH_OUTPUT)} 字符，可重新调用获取]"
    assert _summary_of(db, sid, "read_file", 1600.0).startswith("[已裁剪 read_file：")

    # 最近 3 轮内的输出逐字保留（含保留窗口的第一轮边界）。
    assert _summary_of(db, sid, "web_search", 5500.0) == RECENT_SEARCH_OUTPUT
    assert _summary_of(db, sid, "web_search", 3500.0) == BOUNDARY_OUTPUT

    # 审计：每条裁剪一行，turn_seq 指向该轮（第 1 轮 seq=1，第 2 轮 seq=3）。
    runs = db.list_tool_prune_runs(sid)
    assert len(runs) == 3
    assert [row["tool"] for row in runs] == ["web_search", "read_file", "read_file"]
    assert sorted(row["turn_seq"] for row in runs) == [
        int(turns[0]["seq"]),
        int(turns[0]["seq"]),
        int(turns[1]["seq"]),
    ]
    assert all(int(row["chars"]) > 0 for row in runs)
    assert all(float(row["created_at"]) > 0 for row in runs)


def test_prune_never_touches_excluded_outputs(client: TestClient, db: SwarmDB) -> None:
    """失败结果 / run_command / koven_* / 证据引用——逐条原样保留。"""

    session = _seed_session(db, title="excluded")
    sid = str(session["id"])
    _seed_turns(db, sid)
    _seed_mixed_logs(db, sid)

    assert client.post(prune_url(sid), headers=AUTH).status_code == 200

    assert _summary_of(db, sid, "run_command", 2500.0) == RUN_COMMAND_OUTPUT
    assert _summary_of(db, sid, "web_search", 2600.0) == FAILED_OUTPUT
    assert _summary_of(db, sid, "koven_pin_memory", 2700.0) == KOVEN_OUTPUT
    assert _summary_of(db, sid, "web_extract", 2800.0) == EVIDENCE_OUTPUT


def test_prune_is_idempotent(client: TestClient, db: SwarmDB) -> None:
    session = _seed_session(db, title="again")
    sid = str(session["id"])
    _seed_turns(db, sid)
    _seed_mixed_logs(db, sid)

    assert client.post(prune_url(sid), headers=AUTH).json()["pruned_items"] == 3

    second = client.post(prune_url(sid), headers=AUTH).json()

    assert second["ok"] is True
    assert second["pruned_items"] == 0
    assert second["reason"] == "no_prunable_outputs"
    assert second["tokens_after"] == second["tokens_before"]
    assert len(db.list_tool_prune_runs(sid)) == 3


# ---------------------------------------------------------------------------
# (b) 保留窗口可覆盖：keep=0 会连最近轮一起裁
# ---------------------------------------------------------------------------


def test_prune_keep_recent_turns_is_configurable(client: TestClient, db: SwarmDB) -> None:
    session = _seed_session(db, title="keep0")
    sid = str(session["id"])
    _seed_turns(db, sid)
    _seed_mixed_logs(db, sid)

    body = client.post(prune_url(sid, keep=0), headers=AUTH).json()

    assert body["kept_recent_turns"] == 0
    # keep=0 时最近轮的 web_search / 边界那一条都可裁 → 5 条。
    assert body["pruned_items"] == 5
    assert body["by_tool"] == {"read_file": 2, "web_search": 3}
    assert _summary_of(db, sid, "web_search", 5500.0).startswith("[已裁剪 web_search：")
    assert _summary_of(db, sid, "web_search", 3500.0).startswith("[已裁剪 web_search：")


# ---------------------------------------------------------------------------
# (c) 无可裁内容
# ---------------------------------------------------------------------------


def test_prune_without_tool_logs_returns_reason(client: TestClient, db: SwarmDB) -> None:
    session = _seed_session(db, title="empty")
    sid = str(session["id"])
    _seed_turns(db, sid)

    body = client.post(prune_url(sid), headers=AUTH).json()

    assert body["ok"] is True
    assert body["pruned_items"] == 0
    assert body["pruned_chars"] == 0
    assert body["reason"] == "no_prunable_outputs"
    assert body["by_tool"] == {}
    assert body["tokens_before"] is None  # 没有可测的工具输出面，不补 0
    assert body["tokens_after"] is None


def test_prune_when_everything_is_in_recent_turns(client: TestClient, db: SwarmDB) -> None:
    session = _seed_session(db, title="recent-only")
    sid = str(session["id"])
    _seed_turns(db, sid)
    _log(db, sid, tool="web_search", summary=RECENT_SEARCH_OUTPUT, created_at=5500.0)

    body = client.post(prune_url(sid), headers=AUTH).json()

    assert body["pruned_items"] == 0
    assert body["reason"] == "no_prunable_outputs"
    # 有可裁工具的输出，但都在保留窗口内：before/after 相等且非 null。
    assert body["tokens_before"] == body["tokens_after"]
    assert body["tokens_before"] == token_meter.estimate_text(RECENT_SEARCH_OUTPUT)
    assert _summary_of(db, sid, "web_search", 5500.0) == RECENT_SEARCH_OUTPUT
    assert db.list_tool_prune_runs(sid) == []


def test_prune_without_user_turns_uses_recent_turns_fallback(
    client: TestClient, db: SwarmDB
) -> None:
    """没有 user 轮的会话（协作/worker）不能变成「一条都裁不动」。"""

    session = _seed_session(db, title="no-user")
    sid = str(session["id"])
    for index, at in enumerate(TURN_AT):
        db.add_chat_turn(
            session_id=sid, role="architect", content=f"回答 {index}", created_at=at
        )
    _log(db, sid, tool="web_search", summary=WEB_SEARCH_OUTPUT, created_at=1500.0)

    body = client.post(prune_url(sid), headers=AUTH).json()

    assert body["pruned_items"] == 1
    assert body["reason"] == "pruned"
    assert body["by_tool"] == {"web_search": 1}
    assert db.list_tool_prune_runs(sid)[0]["turn_seq"] == int(
        db.list_turns(sid, limit=10)[0]["seq"]
    )


# ---------------------------------------------------------------------------
# (d) 404 / 422
# ---------------------------------------------------------------------------


def test_prune_unknown_session_returns_404(client: TestClient, db: SwarmDB) -> None:
    response = client.post(prune_url("sess-does-not-exist"), headers=AUTH)

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "SESSION_NOT_FOUND"


@pytest.mark.parametrize("keep", [-1, 201])
def test_prune_invalid_keep_returns_422(client: TestClient, db: SwarmDB, keep: int) -> None:
    session = _seed_session(db, title=f"keep-{keep}")

    response = client.post(prune_url(str(session["id"]), keep=keep), headers=AUTH)

    assert response.status_code == 422, response.text


def test_prune_blank_session_id_returns_422(client: TestClient, db: SwarmDB) -> None:
    response = client.post(prune_url("%20"), headers=AUTH)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "INVALID_SESSION_ID"


def test_prune_requires_bearer_token(client: TestClient, db: SwarmDB) -> None:
    session = _seed_session(db, title="auth")

    response = client.post(prune_url(str(session["id"])))

    assert response.status_code == 401, response.text
