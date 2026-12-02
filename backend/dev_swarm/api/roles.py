"""统一 7 角色档案与 Team Preset REST 适配层（P3-01）。

路由（全部挂在 ``/api/v1``）：

- ``GET  /roles``                         7 个角色档案（顺序 architect #1 起）
- ``GET  /roles/{role}``                  单角色档案
- ``PUT  /roles/{role}``                  局部更新（未知字段 422；红线 403）
- ``POST /roles/{role}/reset``            恢复出厂档案
- ``GET  /team-presets``                  3 套内置团队编制预设
- ``POST /team-presets/{preset_id}/apply`` 原子应用整套预设

关键 HTTP 语义：

- 对 ``architect`` / ``researcher`` / ``security`` 尝试打开 ``write_file``（以及
  其它写/删/执行工具）→ **403** ``{"detail": {"code": "WRITE_FORBIDDEN", ...}}``；
- 未知角色 → **404** ``ROLE_NOT_FOUND``；未知预设 → **404** ``PRESET_NOT_FOUND``；
- 非法 ``reasoning_effort`` / 未知字段 → **422**（Pydantic 请求模型直接拒绝）。

分层（ARCHITECTURE §2.2）：本层只做 HTTP 映射与线程隔离，**禁止** SQL、文件读写；
全部业务在 :mod:`dev_swarm.roles.profiles` / :mod:`dev_swarm.roles.team_presets`。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Literal, TypeVar

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dev_swarm.roles.profiles import (
    ROLE_ORDER,
    RolePolicyError,
    RoleProfile,
    RoleProfileStore,
    profile_revision,
)
from dev_swarm.roles.team_presets import TeamPreset, apply as apply_preset, list_presets

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["roles"])

T = TypeVar("T")


class RoleProfilePatch(BaseModel):
    """``PUT /roles/{role}`` 请求体：只允许改档案字段，role 由路径决定。

    ``extra='forbid'`` 保证拼错字段/尝试注入 ``role`` 一律 422，
    而不是静默忽略。
    """

    model_config = ConfigDict(extra="forbid")

    base_sha256: str | None = Field(default=None, max_length=64)
    provider_id: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    max_concurrent: int | None = Field(default=None, ge=1, le=16)
    timeout_seconds: int | None = Field(default=None, ge=10, le=86_400)
    max_turns: int | None = Field(default=None, ge=1, le=500)
    skill_budget_chars: int | None = Field(default=None, ge=1_000, le=1_000_000)
    tool_overrides: dict[str, bool] | None = None
    mcp_server_ids: list[str] | None = None
    custom_instructions: str | None = Field(default=None, max_length=20_000)
    spawn_key: str | None = Field(default=None, max_length=64)
    accent: str | None = Field(default=None, max_length=32)


class TeamPresetApplyOut(BaseModel):
    """``POST /team-presets/{id}/apply`` 响应：应用后的 7 个完整档案。"""

    model_config = ConfigDict(extra="forbid")

    preset_id: str
    applied: list[RoleProfile]


async def _call(fn: Callable[[RoleProfileStore], T]) -> T:
    """在 worker 线程执行同步核心逻辑（每次请求自建/自关连接）。"""

    def work() -> T:
        with RoleProfileStore() as store:
            return fn(store)

    return await asyncio.to_thread(work)


def _http_error(exc: RolePolicyError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_detail())


def _invalid_profile(exc: ValidationError, role: str) -> RolePolicyError:
    """把档案字段校验失败映射为 422（保留 Pydantic 首条错误摘要）。"""
    first = exc.errors()[0] if exc.errors() else {}
    loc = ".".join(str(part) for part in first.get("loc", ()))
    message = str(first.get("msg", "档案字段非法"))
    return RolePolicyError(
        "INVALID_PROFILE",
        f"角色 {role} 的档案非法：{loc + ': ' if loc else ''}{message}",
        hint="未知字段会被拒绝；reasoning_effort 只能是 low / medium / high。",
        status_code=422,
        role=role,
    )


# ---------------------------------------------------------------------------
# 角色档案
# ---------------------------------------------------------------------------


@router.get("/roles", response_model=list[RoleProfile])
async def list_roles() -> list[RoleProfile]:
    """返回 7 个角色档案，``architect`` 固定为 #1（与其余角色同结构）。"""
    profiles = await _call(lambda store: store.load_all())
    return list(profiles.values())


@router.get("/roles/revisions")
async def role_revisions() -> dict[str, str]:
    """7 个角色档案的乐观锁版本（sha256）。

    前端读完档案后保存自定义指令时回传其中的值；不匹配时 PUT 返回 409。
    """

    def work(store: RoleProfileStore) -> dict[str, str]:
        profiles = store.load_all()
        return {role.value: profile_revision(profiles[role.value]) for role in ROLE_ORDER}

    return await _call(work)


@router.get("/roles/{role}", response_model=RoleProfile)
async def get_role(role: str) -> RoleProfile:
    """单角色档案；未知角色 404 ``ROLE_NOT_FOUND``。"""
    try:
        return await _call(lambda store: store.get(role))
    except RolePolicyError as exc:
        raise _http_error(exc) from exc


@router.put("/roles/{role}", response_model=RoleProfile)
async def update_role(role: str, payload: RoleProfilePatch) -> RoleProfile:
    """局部更新档案。

    红线角色尝试打开 ``write_file`` 等写工具 → 403 ``WRITE_FORBIDDEN``；
    未知字段/非法枚举由请求模型直接 422；architect 与其余角色走同一路径。
    """
    patch = payload.model_dump(exclude_unset=True)
    base_sha256 = patch.pop("base_sha256", None)
    try:
        return await _call(lambda store: store.update(role, patch, base_sha256=base_sha256))
    except RolePolicyError as exc:
        raise _http_error(exc) from exc
    except ValidationError as exc:
        raise _http_error(_invalid_profile(exc, role)) from exc


@router.post("/roles/{role}/reset", response_model=RoleProfile)
async def reset_role(role: str) -> RoleProfile:
    """恢复出厂值（只影响该角色）。"""
    try:
        return await _call(lambda store: store.reset(role))
    except RolePolicyError as exc:
        raise _http_error(exc) from exc


# ---------------------------------------------------------------------------
# Team Preset
# ---------------------------------------------------------------------------


@router.get("/team-presets", response_model=list[TeamPreset])
async def get_team_presets() -> list[TeamPreset]:
    """返回 3 套内置团队编制预设（全栈均衡 / 旗舰审校 / 只读审计）。"""
    return list_presets()


@router.post("/team-presets/{preset_id}/apply", response_model=TeamPresetApplyOut)
async def apply_team_preset(preset_id: str) -> TeamPresetApplyOut:
    """原子应用整套预设：7 个档案全量校验后一次性落盘。"""

    def work(store: RoleProfileStore) -> dict[str, RoleProfile]:
        return apply_preset(preset_id, store)

    try:
        applied = await _call(work)
    except RolePolicyError as exc:
        raise _http_error(exc) from exc
    # 按 ROLE_ORDER 输出，避免 dict 顺序依赖调用方。
    ordered = [applied[role.value] for role in ROLE_ORDER]
    return TeamPresetApplyOut(preset_id=preset_id, applied=ordered)
