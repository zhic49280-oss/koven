"""RunMode 枚举 ←→ MODE_POLICY 策略表的一致性测试（AMENDMENTS A-006）。"""

from __future__ import annotations

import dataclasses

import pytest

from dev_swarm.core.mode_policy import MODE_POLICY, ModePolicy, policy_for
from dev_swarm.schemas import RunMode


def test_mode_policy_covers_every_run_mode_exactly_once() -> None:
    assert set(MODE_POLICY) == set(RunMode)
    assert len(MODE_POLICY) == len(RunMode)
    for mode, policy in MODE_POLICY.items():
        assert policy.mode is mode, f"{mode.value} 的 ModePolicy.mode 错配"
        assert isinstance(policy, ModePolicy)


def test_collab_policy_requires_full_guarded_pipeline() -> None:
    p = policy_for(RunMode.collab)
    assert p.isolated_worktree is True
    assert p.requires_verifier is True
    assert p.requires_merge is True
    assert p.requires_ui is True


def test_audit_policy_is_readonly_and_ui_optional() -> None:
    p = policy_for(RunMode.audit)
    assert p.isolated_worktree is False
    assert p.requires_verifier is False
    assert p.requires_merge is False
    assert p.requires_ui is False
    assert p.allows_parallel_cards is False


def test_goal_policy_matches_collab_but_allows_more_cards() -> None:
    p = policy_for(RunMode.goal)
    assert p.isolated_worktree is True
    assert p.requires_verifier is True
    assert p.requires_merge is True
    assert p.requires_ui is True
    assert p.max_cards_default > policy_for(RunMode.collab).max_cards_default


def test_batch_policy_is_headless_and_serial() -> None:
    p = policy_for(RunMode.batch)
    assert p.isolated_worktree is False
    assert p.requires_verifier is False
    assert p.requires_merge is False
    assert p.requires_ui is False
    assert p.allows_parallel_cards is False
    assert p.max_cards_default == 1


def test_policy_for_accepts_enum_and_string() -> None:
    assert policy_for(RunMode.batch) is MODE_POLICY[RunMode.batch]
    assert policy_for("batch") is MODE_POLICY[RunMode.batch]


@pytest.mark.parametrize("bad", ["nonsense", "", None, 42])
def test_policy_for_rejects_unknown_mode_without_fallback(bad: object) -> None:
    with pytest.raises(ValueError):
        policy_for(bad)  # type: ignore[arg-type]


def test_mode_policy_is_frozen() -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        MODE_POLICY[RunMode.batch].requires_ui = True  # type: ignore[misc]
