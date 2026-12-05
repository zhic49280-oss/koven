"""三个设置键的真实接线：``approvals.destructive_commands`` / ``tools.computer_use``
/ ``sessions.auto_title``。

覆盖点（每个键都有「开/关」分支）：

1. 审批策略映射到 Guardrails 与编排器两处既有语义；``ask`` 在无人值守路径降为
   ``deny``，拦截事件的 meta 里带 ``ask->deny(no_operator)``（绝不静默放行）。
2. ``tools.computer_use`` 只翻能力标记；真实探针仍决定 ``available``，缺后端时
   依旧 ``available=false, degraded=true`` + 可读原因（不装依赖、不假绿）。
3. ``sessions.auto_title`` 开启时用首条用户消息做本地标题（≤24 字、去标点），
   关闭时保留默认标题；空消息/纯标点不崩也不编造。

测试只用临时 KOVEN_HOME、假 DB/假事件 sink，不碰真实家目录与网络。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from koven.api import capabilities as caps
from koven.api.swarm_service import SwarmService, _HarnessEvents
from koven.core.db import SwarmDB
from koven.core.orchestrator import KovenOrchestrator, _ChildRef
from koven.core.session_manager import (
    AUTO_TITLE_MAX_CHARS,
    DEFAULT_SESSION_TITLE,
    derive_title_from_message,
)
from koven.harness.executor import ToolExecutor
from koven.harness.guardrails import DESTRUCTIVE_COMMAND, Guardrails
from koven.harness.types import RunPolicy, ToolCall, ToolOutcome
from koven.storage.app_config import AppConfig, destructive_command_policy
from koven.storage.paths import AppPaths


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    return target


def _service(home: Path, config: AppConfig) -> SwarmService:
    paths = AppPaths(str(home))
    return SwarmService(paths, db=SwarmDB(paths.db_path), gateway=object(), config=config)


def _config(**sections: Any) -> AppConfig:
    return AppConfig.model_validate(sections)


def _destructive_call() -> ToolCall:
    return ToolCall(id="call-destructive", name="terminal", args={"command": "git reset --hard HEAD"})


# ---------------------------------------------------------------------------
# 1. approvals.destructive_commands
# ---------------------------------------------------------------------------


def test_destructive_policy_maps_allow_deny_and_ask_downgrade() -> None:
    assert destructive_command_policy("allow", operator_available=False) == ("allow", False, "")
    assert destructive_command_policy("deny", operator_available=False) == ("deny", True, "")
    # 有人值守：ask 原样交给审批回调。
    assert destructive_command_policy("ask", operator_available=True) == ("ask", True, "")
    # 无人值守：ask 必须降为 deny 并留下可读标记。
    assert destructive_command_policy("ask", operator_available=False) == (
        "deny",
        True,
        "ask->deny(no_operator)",
    )
    # 未知/缺失值 fail closed。
    assert destructive_command_policy(None) == ("deny", True, "")
    assert destructive_command_policy("bogus") == ("deny", True, "")


def test_chat_guardrails_allow_passes_destructive_command(home: Path) -> None:
    service = _service(home, _config(approvals={"destructive_commands": "allow"}))

    guardrails = service._chat_guardrails(RunPolicy(role="main"))

    assert guardrails._approvals == "allow"
    assert guardrails.pre_call(_destructive_call()) is None


def test_chat_guardrails_deny_blocks_with_deny_label(home: Path) -> None:
    service = _service(home, _config(approvals={"destructive_commands": "deny"}))

    verdict = service._chat_guardrails(RunPolicy(role="main")).pre_call(_destructive_call())

    assert verdict is not None
    assert verdict["code"] == DESTRUCTIVE_COMMAND
    assert verdict["approvals"] == "deny"


def test_ask_downgrade_is_visible_in_tool_completed_event(home: Path) -> None:
    """ask 在 chat（无人值守）降为 deny，事件里必须标明降级来源。"""

    service = _service(home, _config(approvals={"destructive_commands": "ask"}))
    guardrails = service._chat_guardrails(RunPolicy(role="main"))
    call = _destructive_call()

    verdict = guardrails.pre_call(call)
    assert verdict is not None and verdict["approvals"] == "ask->deny(no_operator)"

    outcome = ToolExecutor._guard_pre_call(guardrails, call)
    assert isinstance(outcome, ToolOutcome) and outcome.ok is False
    assert outcome.meta["approvals"] == "ask->deny(no_operator)"

    events: list[tuple[str, dict[str, Any]]] = []
    sink = _HarnessEvents(lambda name, payload: events.append((name, dict(payload))), "sess-1")
    sink.tool_result("sess-1", outcome)

    assert [name for name, _ in events] == ["tool.completed"]
    assert events[0][1]["approvals"] == "ask->deny(no_operator)"
    assert events[0][1]["error_code"] == DESTRUCTIVE_COMMAND


def test_service_orchestrator_receives_mapped_block_flag(home: Path) -> None:
    allow = _service(home, _config(approvals={"destructive_commands": "allow"}))
    allow.runtime = lambda: object()  # type: ignore[method-assign]
    allow._default_route = lambda: ("provider", "model")  # type: ignore[method-assign]
    allow_orch = allow.orchestrator()
    assert allow_orch.config["block_destructive_commands"] is False
    assert allow_orch.config["destructive_approvals"] == "allow"

    ask = _service(home / "ask", _config(approvals={"destructive_commands": "ask"}))
    ask.runtime = lambda: object()  # type: ignore[method-assign]
    ask._default_route = lambda: ("provider", "model")  # type: ignore[method-assign]
    ask_orch = ask.orchestrator()
    assert ask_orch.config["block_destructive_commands"] is True
    assert ask_orch.config["destructive_approvals"] == "ask->deny(no_operator)"


class _FakeBoardDB:
    def __init__(self) -> None:
        self.cards: list[dict[str, Any]] = []

    def update_card(self, session_id: str, card_id: str, **fields: Any) -> None:
        self.cards.append({"session_id": session_id, "card_id": card_id, **fields})


def _child_orchestrator(block: bool) -> tuple[KovenOrchestrator, _FakeBoardDB]:
    db = _FakeBoardDB()
    orchestrator = KovenOrchestrator(
        db,
        config={
            "block_destructive_commands": block,
            "destructive_approvals": "ask->deny(no_operator)",
        },
        evidence_gate=object(),
        verifier_flow=object(),
    )
    orchestrator._children["card-1"] = _ChildRef(
        session_id="sess-child",
        run_id="run-1",
        card_id="card-1",
        role="backend",
        worker_role="backend",
        worker_id="worker-1",
        swarm_session_id="sess-child",
    )
    return orchestrator, db


def test_orchestrator_respects_block_flag() -> None:
    allow_orch, _ = _child_orchestrator(block=False)
    assert allow_orch.pre_tool_call(session_id="sess-child", tool_name="terminal", args={"command": "git reset --hard HEAD"}) is None

    deny_orch, db = _child_orchestrator(block=True)
    verdict = deny_orch.pre_tool_call(
        session_id="sess-child", tool_name="terminal", args={"command": "git reset --hard HEAD"}
    )
    assert verdict is not None
    assert verdict["code"] == DESTRUCTIVE_COMMAND
    assert verdict["approvals"] == "ask->deny(no_operator)"
    assert db.cards and db.cards[0]["status"] == "blocked"


# ---------------------------------------------------------------------------
# 2. tools.computer_use
# ---------------------------------------------------------------------------


def _healthy_computer_use() -> dict[str, Any]:
    return {"available": True, "degraded": False, "code": "", "codes": [], "reason": ""}


def _missing_computer_use() -> dict[str, Any]:
    return {
        "available": False,
        "degraded": True,
        "code": caps.CODE_COMPUTER_USE_BACKEND_MISSING,
        "codes": [caps.CODE_COMPUTER_USE_BACKEND_MISSING],
        "reason": "未检测到 uiautomation / comtypes 后端",
    }


def _computer_use_row(config: AppConfig, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setitem(caps._BUILTIN_PROBES, "computer_use", _missing_computer_use)
    return next(item for item in caps._builtin_payload(config) if item["id"] == "computer_use")


def test_computer_use_flag_follows_config_both_branches(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    off = _computer_use_row(_config(tools={"computer_use": False}), monkeypatch)
    assert off["enabled"] is False
    # 关闭时探针结果依旧返回，但 enabled=false 不让界面假装已启用。
    assert off["available"] is False and off["degraded"] is True

    on = _computer_use_row(_config(tools={"computer_use": True}), monkeypatch)
    assert on["enabled"] is True
    # 缺后端时绝不因开关为 True 就报可用。
    assert on["available"] is False
    assert on["degraded"] is True
    assert on["code"] == caps.CODE_COMPUTER_USE_BACKEND_MISSING
    assert on["reason"]


def test_computer_use_available_still_comes_from_probe(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(caps._BUILTIN_PROBES, "computer_use", _healthy_computer_use)
    row = next(
        item
        for item in caps._builtin_payload(_config(tools={"computer_use": True}))
        if item["id"] == "computer_use"
    )
    assert row["enabled"] is True
    assert row["available"] is True and row["degraded"] is False


def test_computer_use_reads_config_yaml(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text("tools:\n  computer_use: true\n", encoding="utf-8")
    monkeypatch.setitem(caps._BUILTIN_PROBES, "computer_use", _healthy_computer_use)

    row = next(item for item in caps._builtin_payload() if item["id"] == "computer_use")

    assert row["enabled"] is True


# ---------------------------------------------------------------------------
# 3. sessions.auto_title
# ---------------------------------------------------------------------------


def test_derive_title_strips_punctuation_takes_first_line_and_truncates() -> None:
    assert derive_title_from_message("  修复配置读取 bug，谢谢！  ") == "修复配置读取 bug 谢谢"
    assert derive_title_from_message("第一行\n第二行") == "第一行"
    long_line = "一" * 40
    title = derive_title_from_message(long_line)
    assert len(title) == AUTO_TITLE_MAX_CHARS
    assert title == "一" * AUTO_TITLE_MAX_CHARS
    # 空 / 纯空白 / 纯标点：返回空串，调用方保留默认标题。
    assert derive_title_from_message("") == ""
    assert derive_title_from_message("   \n\t ") == ""
    assert derive_title_from_message("！！！，，。") == ""


def _session_fixture(home: Path) -> tuple[SwarmService, SwarmDB, dict[str, Any]]:
    paths = AppPaths(str(home))
    db = SwarmDB(paths.db_path)
    project = db.create_project(name="proj", root_path=str(home), vcs_type="plain")
    session = db.create_session(project_id=str(project["id"]), title=DEFAULT_SESSION_TITLE)
    service = SwarmService(paths, db=db, gateway=object(), config=_config())
    return service, db, session


def test_auto_title_on_first_message(home: Path) -> None:
    service, db, session = _session_fixture(home)
    service.config = _config(sessions={"auto_title": True})

    service._maybe_auto_title(session, "修复配置读取 bug，谢谢！", {"seq": 1})

    assert db.get_session(str(session["id"]))["title"] == "修复配置读取 bug 谢谢"


def test_run_turn_auto_titles_first_message(home: Path) -> None:
    """从真实入口 ``run_turn`` 验证标题钩子接在 chat 分支上。"""

    service, db, session = _session_fixture(home)
    service.config = _config(sessions={"auto_title": True})

    async def fake_chat_turn(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"ok": True, "final_text": "ok"}

    service._run_chat_turn = fake_chat_turn  # type: ignore[method-assign]

    asyncio.run(service.run_turn(str(session["id"]), "修复配置读取 bug，谢谢！\n第二行"))

    assert db.get_session(str(session["id"]))["title"] == "修复配置读取 bug 谢谢"


def test_auto_title_off_keeps_default(home: Path) -> None:
    service, db, session = _session_fixture(home)
    service.config = _config(sessions={"auto_title": False})

    service._maybe_auto_title(session, "修复配置读取 bug", {"seq": 1})

    assert db.get_session(str(session["id"]))["title"] == DEFAULT_SESSION_TITLE


def test_auto_title_ignores_later_turns_empty_messages_and_user_renames(home: Path) -> None:
    service, db, session = _session_fixture(home)
    service.config = _config(sessions={"auto_title": True})

    # 第二条消息不覆盖（只有首条消息能定标题）。
    service._maybe_auto_title(session, "第二条消息", {"seq": 2})
    assert db.get_session(str(session["id"]))["title"] == DEFAULT_SESSION_TITLE

    # 空消息 / 纯标点不崩也不编造。
    service._maybe_auto_title(session, "   ", {"seq": 1})
    service._maybe_auto_title(session, "！！！", {"seq": 1})
    assert db.get_session(str(session["id"]))["title"] == DEFAULT_SESSION_TITLE

    # 用户手动改过标题后不再覆盖（真实路径每个 add_turn 都重新读会话）。
    db.update_session(str(session["id"]), title="我的标题")
    service._maybe_auto_title(db.get_session(str(session["id"])), "修复配置读取 bug", {"seq": 1})
    assert db.get_session(str(session["id"]))["title"] == "我的标题"
