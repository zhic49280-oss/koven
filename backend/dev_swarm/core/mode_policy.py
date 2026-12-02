"""RunMode 策略表：编排能力的单一事实源（core 层，纯 stdlib + schemas）。

编排层**禁止**按模式写 ``if mode == ...`` 硬编码分支（门禁
``scripts/check_mode_policy.py`` 会扫描并 FAIL）；一律通过 :func:`policy_for`
读取本表开关。新增 ``RunMode`` 时必须同时新增一条 :data:`MODE_POLICY`，
否则枚举与策略表对应门禁会失败。

``batch`` 模式由 ``docs/design/AMENDMENTS.md`` A-006 纳入范围：本轮只落地
枚举 + 策略，执行器与 CLI 入口随 ``P3-04`` 落地（依赖 LLM 网关与工具沙箱）。
"""

from __future__ import annotations

from dataclasses import dataclass

from dev_swarm.schemas import RunMode

__all__ = ["ModePolicy", "MODE_POLICY", "policy_for"]


@dataclass(frozen=True)
class ModePolicy:
    """单个 ``RunMode`` 的编排能力开关（只读，禁止运行时修改）。"""

    mode: RunMode
    #: 是否为卡片创建独立 git worktree（只读/批处理模式通常为 False）
    isolated_worktree: bool
    #: 是否强制 Verifier 白纸独立验收
    requires_verifier: bool
    #: 是否走两级 Merge Queue（``card_to_session`` / ``session_to_base``）
    requires_merge: bool
    #: 是否必须由 UI 触发；False 表示允许 CLI / cron 无 UI 启动
    requires_ui: bool
    #: 是否允许规划器产出可并行执行的卡片
    allows_parallel_cards: bool
    #: 单次 Run 默认卡片上限（规划器未显式配置时使用）
    max_cards_default: int


#: 四种模式的策略；``goal`` 面向长目标，卡片上限高于 ``collab``。
MODE_POLICY: dict[RunMode, ModePolicy] = {
    RunMode.collab: ModePolicy(
        mode=RunMode.collab,
        isolated_worktree=True,
        requires_verifier=True,
        requires_merge=True,
        requires_ui=True,
        allows_parallel_cards=True,
        max_cards_default=8,
    ),
    RunMode.audit: ModePolicy(
        mode=RunMode.audit,
        isolated_worktree=False,
        requires_verifier=False,
        requires_merge=False,
        requires_ui=False,
        allows_parallel_cards=False,
        max_cards_default=1,
    ),
    RunMode.goal: ModePolicy(
        mode=RunMode.goal,
        isolated_worktree=True,
        requires_verifier=True,
        requires_merge=True,
        requires_ui=True,
        allows_parallel_cards=True,
        max_cards_default=24,
    ),
    RunMode.batch: ModePolicy(
        mode=RunMode.batch,
        isolated_worktree=False,
        requires_verifier=False,
        requires_merge=False,
        requires_ui=False,
        allows_parallel_cards=False,
        max_cards_default=1,
    ),
}


def policy_for(mode: RunMode | str) -> ModePolicy:
    """返回 ``mode`` 对应策略；未知模式抛 ``ValueError``，绝不默认回落。"""

    try:
        key = RunMode(mode)
    except ValueError:
        allowed = ", ".join(sorted(member.value for member in RunMode))
        raise ValueError(f"未知 RunMode：{mode!r}（允许值：{allowed}）") from None
    policy = MODE_POLICY.get(key)
    if policy is None:
        raise ValueError(f"RunMode {key.value!r} 缺少 MODE_POLICY 条目")
    return policy


_missing_modes = set(RunMode) - set(MODE_POLICY)
_extra_modes = set(MODE_POLICY) - set(RunMode)
assert not _missing_modes, f"MODE_POLICY 缺少模式：{sorted(m.value for m in _missing_modes)}"
assert not _extra_modes, f"MODE_POLICY 含未声明模式：{sorted(m.value for m in _extra_modes)}"
assert all(policy.mode is key for key, policy in MODE_POLICY.items()), (
    "MODE_POLICY 的 key 与 ModePolicy.mode 必须一致"
)
