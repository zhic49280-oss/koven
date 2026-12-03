"""Harness 循环守卫测试（规格 §4.4）。

守卫是纯同步状态机，不依赖数据库/网络；这里逐条覆盖 5 条规则与 reset 语义。
"""

from __future__ import annotations

import pytest

from dev_swarm.harness.guardrails import (
    BUDGET_EXCEEDED,
    DESTRUCTIVE_COMMAND,
    MAX_TURNS,
    REPEATED_CALL,
    WRITE_FORBIDDEN,
    Guardrails,
)
from dev_swarm.harness.types import RunPolicy, ToolCall, Turn


def _call(name: str, **args: object) -> ToolCall:
    return ToolCall(id=f"call-{name}-{abs(hash(tuple(sorted(args.items()))))}", name=name, args=dict(args))


def _read(path: str = "a.py") -> ToolCall:
    return _call("read_file", path=path)


def test_repeated_call_blocked_on_third_attempt() -> None:
    guard = Guardrails(RunPolicy())
    assert guard.pre_call(_read()) is None
    assert guard.pre_call(_read()) is None
    third = guard.pre_call(_read())
    assert third is not None
    assert third["code"] == REPEATED_CALL
    assert "3" in third["reason"]
    # 第 4 次仍拒绝，不能因为已经提示过就放行。
    assert guard.pre_call(_read())["code"] == REPEATED_CALL


def test_repeated_call_resets_after_different_args() -> None:
    guard = Guardrails(RunPolicy())
    assert guard.pre_call(_read("a.py")) is None
    assert guard.pre_call(_read("a.py")) is None
    assert guard.pre_call(_read("b.py")) is None  # 计数重置
    assert guard.pre_call(_read("b.py")) is None
    assert guard.pre_call(_read("b.py"))["code"] == REPEATED_CALL


def test_max_turns_stop() -> None:
    guard = Guardrails(RunPolicy(max_turns=2))
    guard.after_turn(Turn("t1"))
    assert guard.should_stop() is None
    guard.after_turn(Turn("t2"))
    assert guard.should_stop() == "max_turns"
    assert guard.stop_code == MAX_TURNS


def test_budget_exceeded_stops_and_blocks_further_calls() -> None:
    guard = Guardrails(RunPolicy(max_cost_usd=0.01))
    guard.after_turn(Turn("t1"), total_cost_usd=0.02)
    assert guard.should_stop() == "guardrail"
    assert guard.stop_code == BUDGET_EXCEEDED
    blocked = guard.pre_call(_read())
    assert blocked is not None
    assert blocked["code"] == BUDGET_EXCEEDED


def test_destructive_command_denied_by_default() -> None:
    guard = Guardrails(RunPolicy())
    blocked = guard.pre_call(_call("run_command", command="rm -rf /"))
    assert blocked is not None
    assert blocked["code"] == DESTRUCTIVE_COMMAND
    assert blocked["needs_approval"] is False


def test_destructive_command_ask_without_handler_is_blocked() -> None:
    guard = Guardrails(RunPolicy(), approvals="ask")
    blocked = guard.pre_call(_call("run_command", command="git push --force origin main"))
    assert blocked is not None
    assert blocked["code"] == DESTRUCTIVE_COMMAND
    assert blocked["needs_approval"] is True


def test_destructive_command_ask_with_approval_passes() -> None:
    seen: list[str] = []

    def approve(call, reason):
        seen.append(reason)
        return True

    guard = Guardrails(RunPolicy(), approvals="ask", approval_handler=approve)
    assert guard.pre_call(_call("run_command", command="rm -rf /")) is None
    assert seen  # 回调确实被调用


def test_non_destructive_command_passes() -> None:
    guard = Guardrails(RunPolicy())
    assert guard.pre_call(_call("run_command", command="git status --short")) is None


def test_write_forbidden_when_allow_writes_false() -> None:
    guard = Guardrails(RunPolicy(allow_writes=False))
    blocked = guard.pre_call(_call("write_file", path="docs/a.md", content="x"))
    assert blocked is not None
    assert blocked["code"] == WRITE_FORBIDDEN


def test_write_outside_ownership_is_blocked() -> None:
    guard = Guardrails(RunPolicy(role="backend", ownership=("docs/**",)))
    blocked = guard.pre_call(_call("write_file", path="backend/app.py", content="x"))
    assert blocked is not None
    assert blocked["code"] == WRITE_FORBIDDEN
    assert blocked["path"] == "backend/app.py"

    assert guard.pre_call(_call("write_file", path="docs/guide.md", content="x")) is None


def test_write_absolute_path_is_blocked() -> None:
    guard = Guardrails(RunPolicy(ownership=("**",)))
    blocked = guard.pre_call(
        _call("write_file", path="C:/Windows/System32/drivers/etc/hosts", content="x")
    )
    assert blocked is not None
    assert blocked["code"] == WRITE_FORBIDDEN


def test_audit_mode_blocks_writes() -> None:
    guard = Guardrails(RunPolicy(role="backend", mode="audit"))
    blocked = guard.pre_call(_call("write_file", path="a.md", content="x"))
    assert blocked is not None
    assert blocked["code"] == WRITE_FORBIDDEN


def test_read_outside_ownership_is_allowed() -> None:
    guard = Guardrails(RunPolicy(role="backend", ownership=("docs/**",)))
    assert guard.pre_call(_read("backend/app.py")) is None


def test_reset_clears_state() -> None:
    guard = Guardrails(RunPolicy(max_turns=1, max_cost_usd=0.01))
    guard.pre_call(_read())
    guard.pre_call(_read())
    guard.after_turn(Turn("t1"), total_cost_usd=0.02)
    assert guard.should_stop() is not None

    guard.reset()
    assert guard.turns == 0
    assert guard.total_cost_usd == 0.0
    assert guard.should_stop() is None
    assert guard.pre_call(_read()) is None
    assert guard.pre_call(_read()) is None


def test_invalid_policy_and_approvals_rejected() -> None:
    with pytest.raises(ValueError):
        RunPolicy(max_turns=0)
    with pytest.raises(ValueError):
        RunPolicy(mode="unknown")
    with pytest.raises(ValueError):
        Guardrails(RunPolicy(), approvals="maybe")
