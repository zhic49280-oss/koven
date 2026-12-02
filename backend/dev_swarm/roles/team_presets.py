"""3 套内置 Team Preset（团队编制预设）与原子应用（P3-01 / 07 §6）。

预设**不复制角色定义**，只保存 ``role_id → 模型配比/推理强度/并发上限``：
换预设只改变模型与预算策略，不改变角色能力（写权限红线仍由
:mod:`dev_swarm.roles.profiles` 强制）。

原子性契约（05 P3-01 验收）：

1. 先读取当前 7 个生效档案；
2. 用预设差异逐条构造并校验新的 :class:`RoleProfile`（含写权限红线）；
3. **全部通过后**才调用 :meth:`RoleProfileStore.save_all` 一次性写 JSON + DB；
4. 任一条不合法 → 抛 :class:`RolePolicyError`，7 个档案全部保持原样（零落盘）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from dev_swarm.roles.profiles import (
    ROLE_ORDER,
    RolePolicyError,
    RoleProfile,
    RoleProfileStore,
)

__all__ = [
    "BUILT_IN_TEAM_PRESETS",
    "PresetRole",
    "TeamPreset",
    "apply",
    "get_preset",
    "list_presets",
]

ReasoningEffort = Literal["low", "medium", "high"]


class PresetRole(BaseModel):
    """单角色在预设里的差异项（只有这四项，不复制能力/技能）。"""

    model_config = ConfigDict(extra="forbid")

    provider_id: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=128)
    reasoning_effort: ReasoningEffort = "medium"
    max_concurrent: int = Field(default=1, ge=1, le=16)


class TeamPreset(BaseModel):
    """一套完整的 7 角色编制预设。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=500)
    roles: dict[str, PresetRole]
    builtin: bool = True

    @model_validator(mode="after")
    def _require_all_roles(self) -> "TeamPreset":
        expected = {role.value for role in ROLE_ORDER}
        actual = set(self.roles)
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        if missing or extra:
            parts = []
            if missing:
                parts.append(f"缺少 {', '.join(missing)}")
            if extra:
                parts.append(f"多出 {', '.join(extra)}")
            raise ValueError(f"Team Preset {self.id!r} 必须恰好覆盖 7 个角色：{'；'.join(parts)}")
        return self


def _preset(
    preset_id: str,
    name: str,
    description: str,
    rows: list[tuple[str, str, str, ReasoningEffort, int]],
) -> TeamPreset:
    return TeamPreset(
        id=preset_id,
        name=name,
        description=description,
        roles={
            role: PresetRole(
                provider_id=provider,
                model=model,
                reasoning_effort=effort,
                max_concurrent=concurrency,
            )
            for role, provider, model, effort, concurrency in rows
        },
        builtin=True,
    )


#: 内置 3 套预设（顺序即 UI 展示顺序）。
BUILT_IN_TEAM_PRESETS: Final[dict[str, TeamPreset]] = {
    "balanced": _preset(
        "balanced",
        "全栈标准均衡队",
        "默认编制：主力模型 + 中等推理强度，前后端并行，适合日常全栈交付。",
        [
            ("architect", "anthropic", "claude-sonnet-4-5", "medium", 1),
            ("researcher", "openai", "gpt-5", "medium", 2),
            ("frontend", "anthropic", "claude-sonnet-4-5", "medium", 2),
            ("backend", "openai", "gpt-5", "medium", 2),
            ("security", "google", "gemini-2.5-pro", "medium", 1),
            ("docs", "google", "gemini-2.5-flash", "low", 1),
            ("verifier", "anthropic", "claude-sonnet-4-5", "medium", 1),
        ],
    ),
    "flagship": _preset(
        "flagship",
        "旗舰高精度审校队",
        "最高推理强度 + 旗舰模型，严格串行关键角色，适合高风险重构与上线前审校。",
        [
            ("architect", "anthropic", "claude-opus-4-1", "high", 1),
            ("researcher", "openai", "gpt-5", "high", 2),
            ("frontend", "anthropic", "claude-opus-4-1", "high", 1),
            ("backend", "anthropic", "claude-opus-4-1", "high", 1),
            ("security", "google", "gemini-2.5-pro", "high", 1),
            ("docs", "openai", "gpt-5", "medium", 1),
            ("verifier", "anthropic", "claude-opus-4-1", "high", 1),
        ],
    ),
    "readonly-audit": _preset(
        "readonly-audit",
        "只读安全审计队",
        "只读审计编制：安全角色高精度、并发压到最低，开发角色只做低强度分析，不产生写操作。",
        [
            ("architect", "google", "gemini-2.5-pro", "high", 1),
            ("researcher", "google", "gemini-2.5-pro", "high", 2),
            ("frontend", "openai", "gpt-5", "low", 1),
            ("backend", "openai", "gpt-5", "low", 1),
            ("security", "anthropic", "claude-opus-4-1", "high", 1),
            ("docs", "google", "gemini-2.5-flash", "low", 1),
            ("verifier", "google", "gemini-2.5-pro", "high", 1),
        ],
    ),
}


def get_preset(preset_id: str) -> TeamPreset:
    """按 id 取内置预设；未知 id 抛 404 ``PRESET_NOT_FOUND``。"""
    key = str(preset_id or "").strip().lower()
    try:
        return BUILT_IN_TEAM_PRESETS[key]
    except KeyError as exc:
        raise RolePolicyError(
            "PRESET_NOT_FOUND",
            f"未知团队预设：{preset_id!r}",
            hint=f"可用预设：{', '.join(BUILT_IN_TEAM_PRESETS)}",
            status_code=404,
        ) from exc


def list_presets() -> list[TeamPreset]:
    """返回全部内置预设（UI 与 API 共用）。"""
    return list(BUILT_IN_TEAM_PRESETS.values())


def _coerce_preset(
    preset_id: str,
    preset: TeamPreset | Mapping[str, Any] | None,
) -> TeamPreset:
    if preset is None:
        return get_preset(preset_id)
    if isinstance(preset, TeamPreset):
        selected = preset
    else:
        try:
            selected = TeamPreset.model_validate(preset)
        except ValidationError as exc:
            raise RolePolicyError(
                "PRESET_INVALID",
                f"团队预设 {preset_id!r} 结构非法：{exc.error_count()} 项校验失败",
                hint="预设必须覆盖 7 个角色且只含 provider/model/reasoning_effort/max_concurrent。",
                status_code=422,
            ) from exc
    if selected.id != str(preset_id).strip().lower():
        raise RolePolicyError(
            "PRESET_INVALID",
            f"预设 id 不匹配：请求 {preset_id!r} / 数据 {selected.id!r}",
            status_code=422,
        )
    return selected


def apply(
    preset_id: str,
    store: RoleProfileStore | None = None,
    *,
    preset: TeamPreset | Mapping[str, Any] | None = None,
) -> dict[str, RoleProfile]:
    """原子应用一套团队预设，返回应用后的 7 个档案。

    *preset* 仅用于测试/内部调用注入变体（例如验证原子性）；正常 API 只传
    ``preset_id``。任一条档案校验失败时，JSON 与 DB **都不会被写入**。
    """
    if store is None:
        with RoleProfileStore() as owned:
            return apply(preset_id, owned, preset=preset)

    selected = _coerce_preset(preset_id, preset)
    expected_roles = {role.value for role in ROLE_ORDER}
    if set(selected.roles) != expected_roles:
        raise RolePolicyError(
            "PRESET_INVALID",
            f"预设 {selected.id!r} 必须恰好覆盖 7 个角色",
            hint="整包预设已回滚，7 个角色均未修改。",
            status_code=422,
        )
    current = store.load_all()
    next_profiles: dict[str, RoleProfile] = {}
    for role in ROLE_ORDER:
        diff = selected.roles.get(role.value)
        if diff is None:  # pragma: no cover - TeamPreset 校验已保证
            raise RolePolicyError(
                "PRESET_INVALID",
                f"预设 {selected.id!r} 缺少角色 {role.value}",
                status_code=422,
                role=role.value,
            )
        data = current[role.value].model_dump(mode="json")
        # 只覆盖四项差异；custom_instructions / tool_overrides 等用户设置保留。
        data.update(diff.model_dump(mode="json"))
        data["role"] = role.value
        try:
            next_profiles[role.value] = RoleProfile.model_validate(data)
        except (ValidationError, RolePolicyError) as exc:
            raise RolePolicyError(
                "PRESET_INVALID",
                f"预设 {selected.id!r} 中角色 {role.value} 的档案不合法：{exc}",
                hint="整包预设已回滚，7 个角色均未修改。",
                status_code=422,
                role=role.value,
            ) from exc

    # 全部校验通过后才落盘（save_all 再做一次红线自检并一次性写 JSON + DB）。
    return store.save_all(next_profiles)
