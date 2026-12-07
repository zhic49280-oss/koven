"""``GET /api/v1/sessions/{session_id}/usage`` 的真实行为测试。

覆盖本卡契约：

1. 无 ``llm_requests`` / 无 turn 时 200 且三项指标全 ``null``（不补 0）；
2. 有成功台账时 context / cache / speed 数值正确（命中率与 t/s 按公式算）；
3. 窗口未命中目录时 ``ratio=null`` 且 ``sources.window="unavailable"``；
4. 失败行（``error_code`` 非空）不会被当成「最近成功行」，全失败也不出数值；
5. 会话不存在 404；``limit`` / 会话 id 非法 422。

数据落 ``tmp_path``（``KOVEN_HOME`` 注入），断言只读真实 SQLite 与 HTTP 响应，
不 mock 被测函数。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from koven.api.app import create_app
from koven.core.db import SwarmDB
from koven.runtime import handshake
from koven.storage import model_catalog
from koven.storage.paths import AppPaths

TOKEN = "a5c9" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

#: ``estimate_message("user", "中"*1000)`` = 1000 CJK token + 4 角色框。
TURN_TOKENS = 1004


def usage_url(session_id: str, *, limit: int | None = None) -> str:
    url = f"/api/v1/sessions/{session_id}/usage"
    return f"{url}?limit={limit}" if limit is not None else url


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


def _seed_session(database: SwarmDB, title: str = "usage") -> dict[str, Any]:
    project = database.create_project(
        name=f"usage-api-{title}", root_path=str(Path.home() / "repo" / title)
    )
    return database.create_session(project_id=project["id"], title=title)


def _seed_catalog(window: int) -> None:
    written = model_catalog.upsert_many(
        [{"provider_id": "openai", "model": "gpt-4o", "context_window": window}],
        "probe",
    )
    assert written == 1


def _row(
    database: SwarmDB,
    session_id: str,
    *,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int,
    latency_ms: int,
    provider: str = "openai",
    model: str = "gpt-4o",
    error_code: str = "",
) -> None:
    database.add_llm_request(
        session_id=session_id,
        provider=provider,
        model=model,
        purpose="chat",
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cached_tokens=cached_tokens,
        latency_ms=latency_ms,
        error_code=error_code,
    )


# ---------------------------------------------------------------------------
# (a) 无数据：200 + 全 null
# ---------------------------------------------------------------------------


def test_empty_session_returns_200_with_all_null(client: TestClient, db: SwarmDB) -> None:
    session = _seed_session(db)

    response = client.get(usage_url(session["id"]), headers=AUTH)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["context"] == {
        "used_tokens": None,
        "window": None,
        "ratio": None,
        # baseline/anchored_at_seq：没有可测内容时也是 null（不补 "estimated"）
        "baseline": None,
        "anchored_at_seq": None,
    }
    assert body["cache"] == {"prompt_tokens": None, "cached_tokens": None, "hit_ratio": None}
    assert body["speed"] == {
        "completion_tokens": None,
        "latency_ms": None,
        "tokens_per_second": None,
    }
    assert body["model"] == {"provider": "", "model": ""}
    assert body["updated_at"] is None
    assert body["sources"] == {"window": "unavailable", "usage": "llm_requests"}


# ---------------------------------------------------------------------------
# (b) 有成功台账：三项指标数值正确
# ---------------------------------------------------------------------------


def test_usage_reports_context_cache_and_speed_from_real_rows(
    client: TestClient, db: SwarmDB
) -> None:
    session = _seed_session(db)
    db.add_chat_turn(session_id=session["id"], role="user", content="中" * 1000)
    _seed_catalog(8000)
    _row(
        db,
        session["id"],
        prompt_tokens=1000,
        completion_tokens=200,
        cached_tokens=800,
        latency_ms=4000,
    )

    response = client.get(usage_url(session["id"]), headers=AUTH)

    assert response.status_code == 200, response.text
    body = response.json()

    # 上下文：token_meter 实测 1004 / 目录真实窗口 8000。
    assert body["context"]["used_tokens"] == TURN_TOKENS
    assert body["context"]["window"] == 8000
    assert body["context"]["ratio"] == pytest.approx(TURN_TOKENS / 8000.0)
    assert body["sources"] == {"window": "model_catalog", "usage": "llm_requests"}

    # 缓存：800 / 1000 = 80%。
    assert body["cache"]["prompt_tokens"] == 1000
    assert body["cache"]["cached_tokens"] == 800
    assert body["cache"]["hit_ratio"] == pytest.approx(0.8)

    # 速度：200 token / 4s = 50 t/s。
    assert body["speed"]["completion_tokens"] == 200
    assert body["speed"]["latency_ms"] == 4000
    assert body["speed"]["tokens_per_second"] == pytest.approx(50.0)

    assert body["model"] == {"provider": "openai", "model": "gpt-4o"}
    assert ISO_UTC.match(body["updated_at"]), body["updated_at"]


def test_zero_prompt_and_zero_latency_do_not_divide_by_zero(
    client: TestClient, db: SwarmDB
) -> None:
    session = _seed_session(db)
    _row(
        db,
        session["id"],
        prompt_tokens=0,
        completion_tokens=10,
        cached_tokens=0,
        latency_ms=0,
    )

    body = client.get(usage_url(session["id"]), headers=AUTH).json()

    assert body["cache"]["hit_ratio"] is None
    assert body["speed"]["tokens_per_second"] is None
    assert body["context"]["used_tokens"] is None  # 没有 turn = 尚未测量


# ---------------------------------------------------------------------------
# (c) 窗口未命中：ratio null + sources.window unavailable
# ---------------------------------------------------------------------------


def test_unknown_model_window_yields_null_ratio_and_unavailable_source(
    client: TestClient, db: SwarmDB
) -> None:
    session = _seed_session(db)
    db.add_chat_turn(session_id=session["id"], role="user", content="中" * 1000)
    # 目录里没有 seed 这条 provider/model。
    _row(
        db,
        session["id"],
        prompt_tokens=1000,
        completion_tokens=200,
        cached_tokens=800,
        latency_ms=4000,
        provider="ghost",
        model="ghost-1m",
    )

    body = client.get(usage_url(session["id"]), headers=AUTH).json()

    assert body["context"]["used_tokens"] == TURN_TOKENS  # 测量有值
    assert body["context"]["window"] is None
    assert body["context"]["ratio"] is None  # 缺窗口就不编占比
    assert body["sources"]["window"] == "unavailable"
    # 其余指标不受窗口缺失影响。
    assert body["cache"]["hit_ratio"] == pytest.approx(0.8)
    assert body["speed"]["tokens_per_second"] == pytest.approx(50.0)


# ---------------------------------------------------------------------------
# (d) 失败行不是「最近成功行」
# ---------------------------------------------------------------------------


def test_failed_rows_do_not_mask_or_fake_usage(client: TestClient, db: SwarmDB) -> None:
    session = _seed_session(db)
    _row(
        db,
        session["id"],
        prompt_tokens=1000,
        completion_tokens=200,
        cached_tokens=600,
        latency_ms=2000,
        provider="openai",
        model="gpt-4o",
    )
    # 更晚的失败行：429 重试，用量是空壳。
    _row(
        db,
        session["id"],
        prompt_tokens=0,
        completion_tokens=0,
        cached_tokens=0,
        latency_ms=0,
        provider="openai",
        model="gpt-4o",
        error_code="RATE_LIMITED",
    )

    body = client.get(usage_url(session["id"]), headers=AUTH).json()

    assert body["cache"]["prompt_tokens"] == 1000
    assert body["cache"]["cached_tokens"] == 600
    assert body["cache"]["hit_ratio"] == pytest.approx(0.6)
    assert body["speed"]["latency_ms"] == 2000
    assert body["speed"]["tokens_per_second"] == pytest.approx(100.0)

    # 全失败的新会话：不能把 error_code 行的 0 当成真实用量。
    failed_only = _seed_session(db, title="failed-only")
    _row(
        db,
        failed_only["id"],
        prompt_tokens=0,
        completion_tokens=0,
        cached_tokens=0,
        latency_ms=0,
        error_code="UPSTREAM_5XX",
    )

    failed_body = client.get(usage_url(failed_only["id"]), headers=AUTH).json()

    assert failed_body["cache"] == {
        "prompt_tokens": None,
        "cached_tokens": None,
        "hit_ratio": None,
    }
    assert failed_body["speed"] == {
        "completion_tokens": None,
        "latency_ms": None,
        "tokens_per_second": None,
    }
    assert failed_body["updated_at"] is None


# ---------------------------------------------------------------------------
# (e) 404 / 422，不抛 500
# ---------------------------------------------------------------------------


def test_unknown_session_returns_404(client: TestClient, db: SwarmDB) -> None:
    response = client.get(usage_url("sess-does-not-exist"), headers=AUTH)

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "SESSION_NOT_FOUND"


@pytest.mark.parametrize("limit", [0, -1, 501])
def test_invalid_limit_returns_422(client: TestClient, db: SwarmDB, limit: int) -> None:
    session = _seed_session(db)

    response = client.get(usage_url(session["id"], limit=limit), headers=AUTH)

    assert response.status_code == 422, response.text


def test_blank_session_id_returns_422_not_500(client: TestClient, db: SwarmDB) -> None:
    response = client.get(usage_url("%20"), headers=AUTH)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "INVALID_SESSION_ID"


def test_requires_bearer_token(client: TestClient, db: SwarmDB) -> None:
    session = _seed_session(db)

    response = client.get(usage_url(session["id"]))

    assert response.status_code == 401, response.text


def test_builtin_context_window_resolves_for_mimo_before_first_request(
    client: TestClient, db: SwarmDB
) -> None:
    project = db.create_project(name="mimo-p", root_path=str(Path.home() / "repo" / "mimo"))
    session = db.create_session(project_id=project["id"], title="mimo-s")
    db.update_session(session["id"], provider_id="xiaomi", model="mimo-v2.6-flash")

    response = client.get(usage_url(session["id"]), headers=AUTH)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["context"]["window"] == 1_048_576
    assert body["sources"]["window"] == "builtin"
    assert body["model"] == {"provider": "xiaomi", "model": "mimo-v2.6-flash"}


def test_cross_provider_context_window_resolves_via_catalog_and_hermes_table(
    client: TestClient, db: SwarmDB
) -> None:
    project = db.create_project(name="relay-p", root_path=str(Path.home() / "repo" / "relay"))
    s_builtin = db.create_session(project_id=project["id"], title="relay-mimo")
    db.update_session(s_builtin["id"], provider_id="my-relay", model="mimo-v2.6-flash")

    resp_builtin = client.get(usage_url(s_builtin["id"]), headers=AUTH)
    assert resp_builtin.status_code == 200, resp_builtin.text
    body_builtin = resp_builtin.json()
    assert body_builtin["context"]["window"] == 1_048_576
    assert body_builtin["sources"]["window"] == "builtin"

    model_catalog.upsert_many(
        [
            {
                "provider_id": "openrouter",
                "model": "acme/custom-512k",
                "base_url": "https://openrouter.ai/api/v1",
                "context_window": 524_288,
            }
        ],
        "endpoint",
    )
    s_catalog = db.create_session(project_id=project["id"], title="relay-catalog")
    db.update_session(s_catalog["id"], provider_id="my-relay", model="custom-512k")

    resp_catalog = client.get(usage_url(s_catalog["id"]), headers=AUTH)
    assert resp_catalog.status_code == 200, resp_catalog.text
    body_catalog = resp_catalog.json()
    assert body_catalog["context"]["window"] == 524_288
    assert body_catalog["sources"]["window"] == "model_catalog"
