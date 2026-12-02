"""Swarm 专属 Skills REST 适配层（P4-02）。

路由（全部挂在 ``/api/v1``）：

- ``GET  /skills``                       技能列表（role/stage 过滤、字数、启用状态）
- ``GET  /skills/route?role=&stage=``    按「角色 > 阶段 > 全局」路由并返回实际注入内容
- ``POST /skills/{skill_id}/enable``     启用技能（原子写 ``config/skills.json``）
- ``POST /skills/{skill_id}/disable``    禁用技能

关键 HTTP 语义：

- 未知技能 id → **404** ``SKILL_NOT_FOUND``；
- 非法 frontmatter → **422** ``MISSING_FRONTMATTER`` / ``INVALID_ROLES`` 等结构化 code；
- 未知角色 → **422** ``INVALID_ROLE``；非法预算 → **422** ``INVALID_BUDGET``。

分层（ARCHITECTURE §2.2）：本层只做 HTTP 映射与线程隔离，**禁止** SQL / 文件读写；
全部扫描、解析与落盘在 :mod:`dev_swarm.core.skills_manager`。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TypeVar

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from dev_swarm.core.skills_manager import (
    ROLE_WHITELIST,
    SkillError,
    SkillsManager,
)

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["skills"])

T = TypeVar("T")


class SkillInfo(BaseModel):
    """单个技能条目：元数据 + 字数 + 启用状态（非法技能带 ``valid=false`` 与 ``error``）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    description: str
    roles: list[str]
    stages: list[str]
    source: str
    chars: int
    enabled: bool
    valid: bool
    error: dict[str, str] | None = None
    path: str
    license_notices: str | None = None


class SkillContent(SkillInfo):
    """``load`` 结果：在 :class:`SkillInfo` 上追加正文。"""

    body: str


class RoutedSkill(BaseModel):
    """实际注入的一个技能（tier 为 role / stage / global）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    source: str
    tier: str
    chars: int
    truncated: bool


class SkippedSkill(BaseModel):
    """未注入技能及原因（disabled / role_mismatch / stage_mismatch / no_budget ...）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    reason: str


class SkillRouteOut(BaseModel):
    """路由结果：``used_chars == len(content)`` 且 ``<= budget_chars``。"""

    model_config = ConfigDict(extra="forbid")

    role: str
    stage: str
    budget_chars: int
    used_chars: int
    content: str
    skills: list[RoutedSkill]
    skipped: list[SkippedSkill]


async def _call(fn: Callable[[SkillsManager], T]) -> T:
    """在 worker 线程执行同步核心逻辑（每次请求自建 manager，读取最新磁盘状态）。"""

    def work() -> T:
        return fn(SkillsManager())

    return await asyncio.to_thread(work)


def _http_error(exc: SkillError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_detail())


def _normalize_role(role: str | None) -> str | None:
    value = str(role or "").strip().lower()
    if not value:
        return None
    if value not in ROLE_WHITELIST:
        raise _http_error(
            SkillError(
                "INVALID_ROLE",
                f"未知角色：{value}",
                hint=f"允许：{', '.join(sorted(ROLE_WHITELIST))}",
                status_code=422,
            )
        )
    return value


@router.get("/skills", response_model=list[SkillInfo])
async def list_skills(
    role: str | None = Query(default=None, max_length=64),
    stage: str | None = Query(default=None, max_length=64),
    include_builtin: bool = Query(default=True),
) -> list[dict[str, object]]:
    """列出技能：可按角色/阶段过滤，返回字数与是否启用。"""
    role_id = _normalize_role(role)
    stage_id = str(stage or "").strip().lower() or None
    return await _call(
        lambda manager: manager.list_skills(
            role=role_id, stage=stage_id, include_builtin=include_builtin
        )
    )


@router.get("/skills/route", response_model=SkillRouteOut)
async def route_skills(
    role: str = Query(min_length=1, max_length=64),
    stage: str = Query(default="develop", max_length=64),
    budget_chars: int = Query(default=48_000, ge=0, le=1_000_000),
    include_builtin: bool = Query(default=False),
) -> dict[str, object]:
    """按「角色 > 阶段 > 全局」路由并返回实际注入内容与字数。"""
    role_id = _normalize_role(role)
    assert role_id is not None  # Query(min_length=1) 已保证非空
    stage_id = str(stage or "develop").strip().lower() or "develop"
    try:
        return await _call(
            lambda manager: manager.route(
                role_id,
                stage_id,
                budget_chars,
                include_builtin=include_builtin,
            )
        )
    except SkillError as exc:
        raise _http_error(exc) from exc


@router.post("/skills/{skill_id:path}/enable", response_model=SkillInfo)
async def enable_skill(skill_id: str) -> dict[str, object]:
    """启用技能（幂等）；未知技能 404 ``SKILL_NOT_FOUND``。"""
    try:
        return await _call(lambda manager: manager.set_enabled(skill_id, True))
    except SkillError as exc:
        raise _http_error(exc) from exc


@router.post("/skills/{skill_id:path}/disable", response_model=SkillInfo)
async def disable_skill(skill_id: str) -> dict[str, object]:
    """禁用技能（幂等）：路由与列表都标记为不启用，不再注入。"""
    try:
        return await _call(lambda manager: manager.set_enabled(skill_id, False))
    except SkillError as exc:
        raise _http_error(exc) from exc
