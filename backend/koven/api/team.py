"""团队成员 REST 适配层（v16）。

路由（挂在 ``/api/v1`` 下）：

- ``GET    /team/members``              7 个内建角色 + 自定义成员（``include_archived``）
- ``POST   /team/members``              新增自定义成员（201）
- ``PATCH  /team/members/{member_id}``  局部更新（内建角色 400）
- ``DELETE /team/members/{member_id}``  归档（软删除，历史卡片/会话不受影响）

错误统一为 ``{"detail": {"code", "message", "hint"}}``：非法角色 / 非法颜色 /
空名称 → 400；未知成员 → 404；重名 / 已归档 → 409。业务与 SQL 全在
:mod:`koven.roles.team`，本层只做 HTTP 映射与线程隔离。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TypeVar

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from koven.roles.profiles import ROLE_ORDER, RolePolicyError
from koven.roles.team import RUNTIME_NOTE, TeamMemberStore

__all__ = ["router"]

router = APIRouter(prefix="/api/v1/team", tags=["team"])

T = TypeVar("T")


class TeamMemberOut(BaseModel):
    """单个团队成员。

    ``builtin=True`` 表示 7 个内建角色（``id`` 就是 RoleId）；``custom=True``
    表示 v16 落库的自定义成员。两者用同一形状，前端不必分支渲染。
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    base_role: str
    portrait: str = ""
    color: str = ""
    skills: list[str] = Field(default_factory=list)
    created_at: float | None = None
    archived: bool = False
    builtin: bool = False
    custom: bool = False


class TeamMembersOut(BaseModel):
    """``GET /team/members`` 响应。

    ``runtime_note`` 是契约的一部分：明确告诉调用方自定义成员当前不会被派活，
    避免 UI 把「成员」误当成可调度 worker。
    """

    model_config = ConfigDict(extra="forbid")

    members: list[TeamMemberOut] = Field(default_factory=list)
    runtime_note: str = RUNTIME_NOTE
    runtime_role_ids: list[str] = Field(default_factory=lambda: [role.value for role in ROLE_ORDER])


class TeamMemberCreate(BaseModel):
    """``POST /team/members`` 请求体。``base_role`` 必须是现有 RoleId。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    base_role: str = Field(min_length=1, max_length=32)
    portrait: str = Field(default="", max_length=64)
    color: str = Field(default="", max_length=32)
    skills: list[str] = Field(default_factory=list, max_length=32)


class TeamMemberPatch(BaseModel):
    """``PATCH /team/members/{id}``：只允许展示字段；``base_role`` 可改。"""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=64)
    base_role: str | None = Field(default=None, min_length=1, max_length=32)
    portrait: str | None = Field(default=None, max_length=64)
    color: str | None = Field(default=None, max_length=32)
    skills: list[str] | None = Field(default=None, max_length=32)


async def _call(fn: Callable[[TeamMemberStore], T]) -> T:
    """在 worker 线程执行同步核心逻辑（每次请求自建/自关连接）。"""

    def work() -> T:
        with TeamMemberStore() as store:
            return fn(store)

    return await asyncio.to_thread(work)


def _http_error(exc: RolePolicyError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_detail())


@router.get("/members", response_model=TeamMembersOut)
async def list_team_members(include_archived: bool = Query(default=False)) -> TeamMembersOut:
    """内建 7 角色在前（固定顺序），自定义成员按创建时间升序。"""

    members = await _call(lambda store: store.list_members(include_archived=include_archived))
    return TeamMembersOut(
        members=[TeamMemberOut(**item) for item in members],
        runtime_note=RUNTIME_NOTE,
        runtime_role_ids=[role.value for role in ROLE_ORDER],
    )


@router.post("/members", response_model=TeamMemberOut, status_code=201)
async def create_team_member(payload: TeamMemberCreate) -> TeamMemberOut:
    """新增自定义成员：同名未归档成员 409，未知 base_role / 非法颜色 400。"""

    data = payload.model_dump()
    try:
        member = await _call(lambda store: store.create(**data))
    except RolePolicyError as exc:
        raise _http_error(exc) from exc
    return TeamMemberOut(**member)


@router.patch("/members/{member_id}", response_model=TeamMemberOut)
async def update_team_member(member_id: str, payload: TeamMemberPatch) -> TeamMemberOut:
    """局部更新自定义成员；内建角色 id 走 ``PUT /roles/{role}``。"""

    patch = payload.model_dump(exclude_unset=True)
    try:
        member = await _call(lambda store: store.update(member_id, patch))
    except RolePolicyError as exc:
        raise _http_error(exc) from exc
    return TeamMemberOut(**member)


@router.delete("/members/{member_id}", response_model=TeamMemberOut)
async def archive_team_member(member_id: str) -> TeamMemberOut:
    """归档成员（软删除）：只置 ``archived=1``，不改任何历史卡片/会话。"""

    try:
        member = await _call(lambda store: store.archive(member_id))
    except RolePolicyError as exc:
        raise _http_error(exc) from exc
    return TeamMemberOut(**member)
