"""P3-06c 验收：7 个总控编排工具接真实编排层（真 DB + FakeAgentRuntime）。

覆盖：

1. ``init_run`` 建 Run + wave 行 + 卡（真 DB 校验）；
2. 非法 mode → ``BAD_MODE``，且不落任何 Run；
3. 缺 ``ctx.extras['orchestrator']`` → 7 个工具全部 ``ORCHESTRATOR_UNAVAILABLE``；
4. ``lock_contract`` 落契约 + ``contract_sha256`` + file_boundaries→ownership；
5. 省略 cards 但库里已有卡 → 只锁契约，不重复造卡；
6. 无卡可锁 → ``BAD_CARDS``；
7. ``dispatch_wave`` 派发 ready 卡 + 逐卡 handoff（按 attempt 幂等）；
8. 写模式无 ownership 的卡 → ``MISSING_OWNERSHIP``，零派发零消息；
9. ``depends_on`` 未完成 → 进 ``blocked_by_deps``；
10. init→lock→dispatch→advance→advance 真实链路把 Run 推到 ``completed``；
11. wave 未结算时 advance 拒绝（``advanced=False``/``wave_not_settled``）；
12. 卡片状态机：合法转换落库、非法转换 ``BAD_TRANSITION``、blocked 必填原因；
13. ``post_message`` 返回 seq 且能查回；非法 kind → ``BAD_KIND``；
14. ``status`` 计数与实际行数一致；未知 run → ``RUN_NOT_FOUND``；
15. 9 个工具全部 ``activity_kind=thinking``，且每次输出都是 <2000 字符的紧凑 JSON。

临时数据只写仓库内 ``.tmp/orch-tools-home``。
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.orchestrator import DevSwarmOrchestrator
from dev_swarm.tools import swarm_tools
from dev_swarm.tools.base import ToolContext, activity_kind_for
from fakes import FakeAgentRuntime

from orchestrator_support import make_orchestrator, make_project_session, open_db

REPO_ROOT = Path(__file__).resolve().parents[2]
HOME = REPO_ROOT / ".tmp" / "orch-tools-home"
REPO = HOME / "repo"
COORD_TOOLS = (
    "devswarm_init_run",
    "devswarm_lock_contract",
    "devswarm_dispatch_wave",
    "devswarm_advance",
    "devswarm_card_update",
    "devswarm_post_message",
    "devswarm_status",
)
CONTRACT = "# 契约\n\n范围：登录页与会话接口。\n\nDoD：pytest -q 全绿。"


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    shutil.rmtree(HOME, ignore_errors=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(HOME))
    database = open_db(HOME)
    try:
        yield database
    finally:
        database.close()
        shutil.rmtree(HOME, ignore_errors=True)


@pytest.fixture()
def session(db: SwarmDB) -> str:
    created = make_project_session(db, REPO, title="p3-06c", workspace_mode="plain")
    return str(created["session"]["id"])


@pytest.fixture()
def orch(db: SwarmDB) -> DevSwarmOrchestrator:
    return make_orchestrator(db, FakeAgentRuntime(), home=HOME)


def _ctx(
    db: SwarmDB | None,
    session_id: str,
    orch: Any = None,
    *,
    role: str = "architect",
    card_id: str = "",
) -> ToolContext:
    extras: dict[str, Any] = {}
    if db is not None:
        extras["db"] = db
    if orch is not None:
        extras["orchestrator"] = orch
    return ToolContext(
        session_id=session_id,
        worktree_path=str(REPO),
        role=role,
        card_id=card_id,
        extras=extras,
    )


def _card(
    title: str = "Card A",
    *,
    role: str = "backend",
    ownership: list[str] | None = None,
    depends_on: list[str] | None = None,
    wave: int = 1,
) -> dict[str, Any]:
    return {
        "role": role,
        "title": title,
        "goal": title,
        "ownership": list(ownership or []),
        "depends_on": list(depends_on or []),
        "wave": wave,
    }


async def _call(ctx: ToolContext, name: str, args: dict[str, Any] | None = None):
    return await swarm_tools.execute(ctx, name, args or {})


def _payload(result: Any) -> dict[str, Any]:
    body = json.loads(result.content)
    assert isinstance(body, dict)
    return body


async def _init(ctx: ToolContext, **extra: Any) -> dict[str, Any]:
    result = await _call(ctx, "devswarm_init_run", {"goal": "实现登录与会话接口", **extra})
    assert result.ok is True, result.content
    return _payload(result)


# ---------------------------------------------------------------------------
# init_run
# ---------------------------------------------------------------------------


async def test_init_run_creates_run_wave_and_cards(db: SwarmDB, session: str, orch: Any) -> None:
    result = await _call(
        _ctx(db, session, orch),
        "devswarm_init_run",
        {"goal": "实现登录", "mode": "collab", "cards": [_card(ownership=["src/api/*.py"])]},
    )

    assert result.ok is True, result.content
    assert result.activity_kind == "thinking"
    body = _payload(result)
    assert body["run_id"].startswith("run-")
    assert body["mode"] == "collab"
    assert body["phase"] == "planning"
    assert body["wave"] == 1
    assert body["card_count"] == 1
    assert len(result.content) < 2000

    run = db.get_run(session, body["run_id"])
    assert run is not None and run["goal"] == "实现登录" and run["mode"] == "collab"
    assert [wave["wave"] for wave in db.list_waves(session, body["run_id"])] == [1]
    cards = db.list_cards(session, run_id=body["run_id"])
    assert [card["id"] for card in cards] == body["card_ids"]
    assert cards[0]["ownership"] == ["src/api/*.py"]


async def test_init_run_rejects_bad_mode(db: SwarmDB, session: str, orch: Any) -> None:
    result = await _call(
        _ctx(db, session, orch), "devswarm_init_run", {"goal": "x", "mode": "turbo"}
    )

    assert result.ok is False
    assert result.error_code == "BAD_MODE"
    assert result.activity_kind == "thinking"
    assert _payload(result)["error"]["code"] == "BAD_MODE"
    assert db.list_all_runs() == []


async def test_all_coordinator_tools_require_orchestrator(db: SwarmDB, session: str) -> None:
    ctx = _ctx(db, session)  # 故意不注入 orchestrator
    for name in COORD_TOOLS:
        result = await _call(ctx, name, {"run_id": "run-x", "goal": "x", "body": "x"})
        assert result.ok is False, name
        assert result.error_code == "ORCHESTRATOR_UNAVAILABLE", name
        assert _payload(result)["error"]["code"] == "ORCHESTRATOR_UNAVAILABLE"


# ---------------------------------------------------------------------------
# lock_contract
# ---------------------------------------------------------------------------


async def test_lock_contract_creates_cards_and_returns_sha(db: SwarmDB, session: str, orch: Any) -> None:
    ctx = _ctx(db, session, orch)
    run_id = (await _init(ctx))["run_id"]

    result = await _call(
        ctx,
        "devswarm_lock_contract",
        {
            "run_id": run_id,
            "contract_md": CONTRACT,
            "cards": [_card("后端接口"), _card("前端页面", role="frontend", ownership=["src/b.ts"])],
            "file_boundaries": {"frontend": ["src/**/*.ts"], "backend": ["src/api/*.py"]},
        },
    )

    assert result.ok is True, result.content
    body = _payload(result)
    assert body["contract_sha256"] == hashlib.sha256(CONTRACT.encode("utf-8")).hexdigest()
    assert body["created"] == 2 and body["cards"] == 2
    assert body["phase"] == "running"
    assert all(len(content) < 2000 for content in (result.content,))

    run = db.get_run(session, run_id)
    assert run is not None and run["contract_md"] == CONTRACT
    cards = db.list_cards(session, run_id=run_id)
    by_role = {card["role"]: card for card in cards}
    assert by_role["backend"]["ownership"] == ["src/api/*.py"]
    assert by_role["frontend"]["ownership"] == ["src/**/*.ts"]
    assert body["ownership"][by_role["backend"]["id"]] == ["src/api/*.py"]


async def test_lock_contract_on_existing_cards_does_not_duplicate(
    db: SwarmDB, session: str, orch: Any
) -> None:
    ctx = _ctx(db, session, orch)
    created = await _init(ctx, cards=[_card("A")])
    run_id = created["run_id"]

    result = await _call(
        ctx,
        "devswarm_lock_contract",
        {"run_id": run_id, "contract_md": CONTRACT, "file_boundaries": ["src/**/*.py"]},
    )

    assert result.ok is True, result.content
    body = _payload(result)
    assert body["cards"] == 1 and body["created"] == 0
    cards = db.list_cards(session, run_id=run_id)
    assert len(cards) == 1
    assert cards[0]["ownership"] == ["src/**/*.py"]
    assert db.get_run(session, run_id)["contract_md"] == CONTRACT


async def test_lock_contract_without_any_cards_is_rejected(db: SwarmDB, session: str, orch: Any) -> None:
    ctx = _ctx(db, session, orch)
    run_id = (await _init(ctx))["run_id"]

    result = await _call(ctx, "devswarm_lock_contract", {"run_id": run_id, "contract_md": CONTRACT})

    assert result.ok is False
    assert result.error_code == "BAD_CARDS"
    assert db.get_run(session, run_id)["contract_md"] == ""


# ---------------------------------------------------------------------------
# dispatch_wave
# ---------------------------------------------------------------------------


async def test_dispatch_wave_dispatches_ready_cards_and_posts_handoff(
    db: SwarmDB, session: str, orch: Any
) -> None:
    ctx = _ctx(db, session, orch)
    run_id = (await _init(ctx))["run_id"]
    locked = await _call(
        ctx,
        "devswarm_lock_contract",
        {
            "run_id": run_id,
            "contract_md": CONTRACT,
            "cards": [_card("后端接口", ownership=["src/api/*.py"]), _card("前端页面", role="frontend", ownership=["src/b.ts"])],
        },
    )
    assert locked.ok is True, locked.content

    result = await _call(ctx, "devswarm_dispatch_wave", {"run_id": run_id})

    assert result.ok is True, result.content
    body = _payload(result)
    assert body["wave"] == 1
    assert len(body["dispatched"]) == 2
    assert body["blocked_by_deps"] == []
    assert body["handoffs"] == body["dispatched"]
    assert body["phase"] == "running"
    assert len(result.content) < 2000

    cards = db.list_cards(session, run_id=run_id)
    assert {card["status"] for card in cards} == {"developing"}
    for card in cards:
        messages = db.list_messages(session, card_id=card["id"])
        assert len(messages) == 1
        message = messages[0]
        assert message["kind"] == "handoff"
        assert message["author"] == "architect"
        assert message["to_roles"] == [card["role"]]
        assert message["meta"]["attempt"] == 1
        assert message["meta"]["ownership"] == card["ownership"]
        assert message["meta"]["contract_sha256"]

    # 等这一波真的跑完，避免留下悬空 task；再派一次不应重复发 handoff。
    await orch.wait_wave(run_id, 1)
    cards = db.list_cards(session, run_id=run_id)
    assert {card["status"] for card in cards} == {"review"}
    again = await _call(ctx, "devswarm_dispatch_wave", {"run_id": run_id})
    assert again.ok is True
    assert _payload(again)["dispatched"] == []
    for card in cards:
        handoffs = [m for m in db.list_messages(session, card_id=card["id"]) if m["kind"] == "handoff"]
        assert len(handoffs) == 1


async def test_dispatch_wave_rejects_cards_without_ownership(
    db: SwarmDB, session: str, orch: Any
) -> None:
    ctx = _ctx(db, session, orch)
    run_id = (await _init(ctx))["run_id"]
    locked = await _call(
        ctx,
        "devswarm_lock_contract",
        {"run_id": run_id, "contract_md": CONTRACT, "cards": [_card("无边界卡")]},
    )
    assert locked.ok is True, locked.content

    result = await _call(ctx, "devswarm_dispatch_wave", {"run_id": run_id})

    assert result.ok is False
    assert result.error_code == "MISSING_OWNERSHIP"
    body = _payload(result)
    assert body["error"]["code"] == "MISSING_OWNERSHIP"
    assert body["error"]["hint"]
    assert orch.active_workers(run_id) == 0
    assert db.list_cards(session, run_id=run_id)[0]["status"] == "contract"
    assert db.list_messages(session) == []


async def test_dispatch_wave_reports_dependency_blocked_cards(
    db: SwarmDB, session: str, orch: Any
) -> None:
    ctx = _ctx(db, session, orch)
    run_id = (await _init(ctx))["run_id"]
    locked = await _call(
        ctx,
        "devswarm_lock_contract",
        {"run_id": run_id, "contract_md": CONTRACT, "cards": [_card("Card A", ownership=["src/a.py"])]},
    )
    assert locked.ok is True, locked.content
    dependent = db.create_card(
        session_id=session,
        run_id=run_id,
        role="frontend",
        title="Card B",
        goal="Card B",
        wave=1,
        ownership=["src/b.ts"],
        depends_on=["Card A"],
    )

    result = await _call(ctx, "devswarm_dispatch_wave", {"run_id": run_id})

    assert result.ok is True, result.content
    body = _payload(result)
    assert len(body["dispatched"]) == 1
    assert body["blocked_by_deps"] == [{"card_id": dependent["id"], "pending": ["Card A"]}]
    assert db.get_card(session, dependent["id"])["status"] == "contract"
    await orch.wait_wave(run_id, 1)


# ---------------------------------------------------------------------------
# advance（含完整链路）
# ---------------------------------------------------------------------------


async def test_init_lock_dispatch_advance_chain_completes_run(
    db: SwarmDB, session: str, orch: Any
) -> None:
    ctx = _ctx(db, session, orch)

    init_body = await _init(ctx)
    run_id = init_body["run_id"]
    assert init_body["phase"] == "planning"

    lock = await _call(
        ctx,
        "devswarm_lock_contract",
        {"run_id": run_id, "contract_md": CONTRACT, "cards": [_card("后端接口", ownership=["src/api/*.py"])]},
    )
    assert lock.ok is True, lock.content
    assert _payload(lock)["phase"] == "running"

    dispatch = await _call(ctx, "devswarm_dispatch_wave", {"run_id": run_id})
    assert dispatch.ok is True, dispatch.content
    dispatched = _payload(dispatch)["dispatched"]
    assert len(dispatched) == 1
    await orch.wait_wave(run_id, 1)
    card_id = dispatched[0]
    assert db.get_card(session, card_id)["status"] == "review"

    first = await _call(ctx, "devswarm_advance", {"run_id": run_id})
    assert first.ok is True, first.content
    first_body = _payload(first)
    assert first_body["advanced"] is True
    assert first_body["launched_verifiers"] == [card_id]
    assert first_body["phase"] == "running"
    assert db.get_card(session, card_id)["verifier_subagent_id"]

    await orch.wait_wave(run_id, 1)
    assert db.get_card(session, card_id)["status"] == "done"

    second = await _call(ctx, "devswarm_advance", {"run_id": run_id})
    assert second.ok is True, second.content
    second_body = _payload(second)
    assert second_body["advanced"] is True
    assert second_body["phase"] == "completed"
    assert db.get_run(session, run_id)["phase"] == "completed"

    third = await _call(ctx, "devswarm_advance", {"run_id": run_id})
    assert third.ok is True
    assert _payload(third)["advanced"] is False
    assert _payload(third)["reason"] == "run_terminal"

    status = await _call(ctx, "devswarm_status", {"run_id": run_id})
    assert status.ok is True
    status_body = _payload(status)
    assert status_body["phase"] == "completed"
    assert status_body["cards"]["total"] == 1
    assert status_body["cards"]["done"] == 1
    assert status_body["waves"][0]["claimed"] == 1
    assert all(len(result.content) < 2000 for result in (lock, dispatch, first, second, status))


async def test_advance_refuses_unsettled_wave(db: SwarmDB, session: str, orch: Any) -> None:
    ctx = _ctx(db, session, orch)
    run_id = (await _init(ctx))["run_id"]
    locked = await _call(
        ctx,
        "devswarm_lock_contract",
        {"run_id": run_id, "contract_md": CONTRACT, "cards": [_card("后端接口", ownership=["src/a.py"])]},
    )
    assert locked.ok is True
    dispatched = await _call(ctx, "devswarm_dispatch_wave", {"run_id": run_id})
    assert dispatched.ok is True

    result = await _call(ctx, "devswarm_advance", {"run_id": run_id})

    assert result.ok is True
    body = _payload(result)
    assert body["advanced"] is False
    assert body["reason"] == "wave_not_settled"
    assert body["active_workers"] >= 1
    assert body["pending"]
    await orch.wait_wave(run_id, 1)


async def test_advance_moves_cursor_to_next_wave(db: SwarmDB, session: str, orch: Any) -> None:
    ctx = _ctx(db, session, orch)
    run_id = (await _init(ctx))["run_id"]
    locked = await _call(
        ctx,
        "devswarm_lock_contract",
        {
            "run_id": run_id,
            "contract_md": CONTRACT,
            "cards": [
                _card("Card A", ownership=["src/a.py"]),
                _card("Card B", role="frontend", ownership=["src/b.ts"], depends_on=["Card A"]),
            ],
        },
    )
    assert locked.ok is True, locked.content
    by_title = {card["title"]: card for card in db.list_cards(session, run_id=run_id)}
    assert by_title["Card B"]["wave"] == 2

    first = await _call(ctx, "devswarm_dispatch_wave", {"run_id": run_id})
    assert _payload(first)["dispatched"] == [by_title["Card A"]["id"]]
    await orch.wait_wave(run_id, 1)
    assert (await _call(ctx, "devswarm_advance", {"run_id": run_id})).ok is True
    await orch.wait_wave(run_id, 1)
    assert db.get_card(session, by_title["Card A"]["id"])["status"] == "done"

    promoted = await _call(ctx, "devswarm_advance", {"run_id": run_id})
    assert promoted.ok is True, promoted.content
    promoted_body = _payload(promoted)
    assert promoted_body["advanced"] is True
    assert promoted_body["next_wave"] == 2
    assert db.get_run(session, run_id)["current_wave"] == 2

    second = await _call(ctx, "devswarm_dispatch_wave", {"run_id": run_id})
    assert second.ok is True, second.content
    assert _payload(second)["dispatched"] == [by_title["Card B"]["id"]]
    await orch.wait_wave(run_id, 2)
    assert (await _call(ctx, "devswarm_advance", {"run_id": run_id})).ok is True
    await orch.wait_wave(run_id, 2)
    final = await _call(ctx, "devswarm_advance", {"run_id": run_id})

    assert final.ok is True, final.content
    assert _payload(final)["phase"] == "completed"
    assert db.get_run(session, run_id)["phase"] == "completed"


# ---------------------------------------------------------------------------
# card_update
# ---------------------------------------------------------------------------


async def _locked_card(db: SwarmDB, session: str, orch: Any) -> tuple[ToolContext, str, str]:
    ctx = _ctx(db, session, orch)
    run_id = (await _init(ctx))["run_id"]
    locked = await _call(
        ctx,
        "devswarm_lock_contract",
        {"run_id": run_id, "contract_md": CONTRACT, "cards": [_card("后端接口", ownership=["src/a.py"])]},
    )
    assert locked.ok is True, locked.content
    return ctx, run_id, db.list_cards(session, run_id=run_id)[0]["id"]


async def test_card_update_allows_legal_transitions(db: SwarmDB, session: str, orch: Any) -> None:
    ctx, _run_id, card_id = await _locked_card(db, session, orch)

    first = await _call(ctx, "devswarm_card_update", {"card_id": card_id, "status": "developing"})
    assert first.ok is True, first.content
    assert _payload(first) == {
        "card_id": card_id,
        "previous": "contract",
        "status": "developing",
        "changed": True,
        "circuit_breaker": False,
    }
    assert db.get_card(session, card_id)["status"] == "developing"

    second = await _call(ctx, "devswarm_card_update", {"card_id": card_id, "status": "review"})
    assert second.ok is True, second.content
    assert db.get_card(session, card_id)["status"] == "review"

    third = await _call(
        ctx,
        "devswarm_card_update",
        {"card_id": card_id, "status": "blocked", "summary": "缺接口文档，暂停"},
    )
    assert third.ok is True, third.content
    stored = db.get_card(session, card_id)
    assert stored["status"] == "blocked"
    assert stored["blocked_reason"] == "缺接口文档，暂停"


async def test_card_update_rejects_illegal_transition(db: SwarmDB, session: str, orch: Any) -> None:
    ctx, _run_id, card_id = await _locked_card(db, session, orch)

    result = await _call(ctx, "devswarm_card_update", {"card_id": card_id, "status": "done"})

    assert result.ok is False
    assert result.error_code == "BAD_TRANSITION"
    assert "contract" in _payload(result)["error"]["hint"]
    assert db.get_card(session, card_id)["status"] == "contract"


async def test_card_update_blocked_requires_reason(db: SwarmDB, session: str, orch: Any) -> None:
    ctx, _run_id, card_id = await _locked_card(db, session, orch)

    result = await _call(ctx, "devswarm_card_update", {"card_id": card_id, "status": "blocked"})

    assert result.ok is False
    assert result.error_code == "BAD_SUMMARY"
    assert db.get_card(session, card_id)["status"] == "contract"


# ---------------------------------------------------------------------------
# post_message / status
# ---------------------------------------------------------------------------


async def test_post_message_returns_queryable_seq(db: SwarmDB, session: str, orch: Any) -> None:
    ctx = _ctx(db, session, orch)
    run_id = (await _init(ctx))["run_id"]

    first = await _call(
        ctx,
        "devswarm_post_message",
        {"run_id": run_id, "body": "进度：契约已锁定", "to_roles": ["backend", "verifier"]},
    )
    second = await _call(
        ctx,
        "devswarm_post_message",
        {"run_id": run_id, "body": "第二条：wave 1 派发完成", "kind": "progress"},
    )

    assert first.ok is True, first.content
    assert second.ok is True, second.content
    first_body = _payload(first)
    second_body = _payload(second)
    assert isinstance(first_body["seq"], int) and first_body["seq"] > 0
    assert second_body["seq"] > first_body["seq"]
    assert first_body["thread_id"] == "session"
    assert first_body["to_roles"] == ["backend", "verifier"]

    rows = db.list_messages(session)
    assert [row["seq"] for row in rows] == [first_body["seq"], second_body["seq"]]
    assert rows[0]["body"] == "进度：契约已锁定"
    assert rows[0]["kind"] == "progress"
    assert rows[0]["run_id"] == run_id
    assert rows[0]["to_roles"] == ["backend", "verifier"]
    assert len(first.content) < 2000


async def test_post_message_rejects_bad_kind(db: SwarmDB, session: str, orch: Any) -> None:
    ctx = _ctx(db, session, orch)
    run_id = (await _init(ctx))["run_id"]

    result = await _call(ctx, "devswarm_post_message", {"run_id": run_id, "body": "x", "kind": "chat"})

    assert result.ok is False
    assert result.error_code == "BAD_KIND"
    assert db.list_messages(session) == []


async def test_status_counts_match_database_rows(db: SwarmDB, session: str, orch: Any) -> None:
    ctx = _ctx(db, session, orch)
    run_id = (await _init(ctx))["run_id"]
    await _call(
        ctx,
        "devswarm_lock_contract",
        {
            "run_id": run_id,
            "contract_md": CONTRACT,
            "cards": [
                _card("A", ownership=["a.py"]),
                _card("B", role="frontend", ownership=["b.ts"]),
                _card("C", role="docs", ownership=["docs/*.md"]),
            ],
        },
    )
    cards = db.list_cards(session, run_id=run_id)
    db.update_card(session, cards[0]["id"], status="developing")
    db.update_card(session, cards[1]["id"], status="done")

    result = await _call(ctx, "devswarm_status", {"run_id": run_id})

    assert result.ok is True, result.content
    body = _payload(result)
    assert body["run_id"] == run_id
    assert body["cards"]["total"] == 3
    assert body["cards"]["contract"] == 1
    assert body["cards"]["developing"] == 1
    assert body["cards"]["done"] == 1
    assert body["cards"]["blocked"] == 0
    assert body["waves"] == [{"wave": 1, "status": "pending", "claimed": 0}]
    assert body["cost"] == {"usd": 0.0, "requests": 0, "tokens": 0}
    assert body["active_workers"] == 0
    assert len(result.content) < 2000
    assert sum(value for key, value in body["cards"].items() if key != "total") == len(cards)


async def test_status_without_run_id_lists_session_runs(db: SwarmDB, session: str, orch: Any) -> None:
    ctx = _ctx(db, session, orch)
    run_id = (await _init(ctx))["run_id"]

    result = await _call(ctx, "devswarm_status")

    assert result.ok is True, result.content
    body = _payload(result)
    assert [run["run_id"] for run in body["runs"]] == [run_id]
    assert body["runs"][0]["cards"]["total"] == 0
    assert len(result.content) < 2000


async def test_status_unknown_run_is_structured_error(db: SwarmDB, session: str, orch: Any) -> None:
    result = await _call(_ctx(db, session, orch), "devswarm_status", {"run_id": "run-nope"})

    assert result.ok is False
    assert result.error_code == "RUN_NOT_FOUND"
    assert _payload(result)["error"]["code"] == "RUN_NOT_FOUND"


# ---------------------------------------------------------------------------
# 规格 / 输出预算
# ---------------------------------------------------------------------------


def test_nine_specs_have_thinking_activity_kind() -> None:
    names = [spec.name for spec in swarm_tools.SPECS]
    assert names == [
        "devswarm_pin_memory",
        "devswarm_submit_card_result",
        "devswarm_delegate",
        *COORD_TOOLS,
    ]
    for spec in swarm_tools.SPECS:
        assert spec.activity_kind == "thinking"
        assert spec.activity_kind == activity_kind_for(spec.name)
        assert spec.roles == ()
        assert spec.write is False
        assert spec.parameters["type"] == "object"
        assert spec.parameters["additionalProperties"] is False


async def test_every_coordinator_output_is_compact_json(
    db: SwarmDB, session: str, orch: Any
) -> None:
    ctx = _ctx(db, session, orch)
    results = []
    init = await _call(ctx, "devswarm_init_run", {"goal": "实现登录"})
    results.append(init)
    run_id = _payload(init)["run_id"]
    results.append(
        await _call(
            ctx,
            "devswarm_lock_contract",
            {"run_id": run_id, "contract_md": CONTRACT, "cards": [_card("A", ownership=["a.py"])]},
        )
    )
    results.append(await _call(ctx, "devswarm_dispatch_wave", {"run_id": run_id}))
    await orch.wait_wave(run_id, 1)
    results.append(await _call(ctx, "devswarm_advance", {"run_id": run_id}))
    results.append(await _call(ctx, "devswarm_post_message", {"run_id": run_id, "body": "进度"}))
    results.append(await _call(ctx, "devswarm_status", {"run_id": run_id}))
    card_id = db.list_cards(session, run_id=run_id)[0]["id"]
    results.append(await _call(ctx, "devswarm_card_update", {"card_id": card_id, "status": "blocked", "summary": "停"}))
    await orch.wait_wave(run_id, 1)

    assert all(result.ok for result in results), [r.content for r in results if not r.ok]
    for result in results:
        assert result.activity_kind == "thinking"
        assert len(result.content) < 2000
        parsed = json.loads(result.content)
        assert isinstance(parsed, dict) and "error" not in parsed
        # 结构化：content 与 meta 同源，且不夹带整表
        assert parsed == dict(result.meta)
