"""多 SwarmSession 管理 REST 适配层（P2-05）。

路由（全部挂在 ``/api/v1``）：

- ``GET    /projects/{project_id}/sessions``  项目下会话列表（含归档折叠）
- ``POST   /projects/{project_id}/sessions``  按 ``workspace_mode`` 创建会话
- ``GET    /sessions/{session_id}``           会话详情
- ``PATCH  /sessions/{session_id}``           重命名 / 状态 / 归档
- ``DELETE /sessions/{session_id}``           释放锁 → 删 Worktree → 删 DB 行
- ``GET    /sessions/{session_id}/snapshot``  Project→Session→Run→Wave→Card 聚合树

关键 HTTP 语义：非 Git 项目开启第二个 ``direct_workspace`` 写会话时，核心层抛
``LockConflict``，本层原样映射为 **409 Conflict**，``detail.hint`` 固定为
「请以只读模式加入，或等待当前写会话结束」。

分层：本层只做请求/响应映射与线程隔离，**禁止** SQL、subprocess、文件读写。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, TypeVar

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from dev_swarm.core.lock_manager import LockError
from dev_swarm.core.session_manager import SessionError, SessionManager

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["sessions"])

T = TypeVar("T")


# ---------------------------------------------------------------------------
# 请求 / 响应模型
# ---------------------------------------------------------------------------


class SessionOut(BaseModel):
    """``swarm_sessions`` 行 + 创建时的锁告警（字段与 TS ``SwarmSession`` 对齐）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    project_id: str
    title: str
    status: str = "active"
    workspace_mode: str = "isolated_worktree"
    worktree_path: str = ""
    session_branch: str = ""
    base_branch: str = ""
    base_commit_sha: str = ""
    head_commit_sha: str = ""
    grounding_status: str = "healthy"
    stale_anchor_count: int = 0
    parent_session_id: str = ""
    forked_from_turn_id: str = ""
    forked_from_wave: int | None = None
    compaction_count: int = 0
    archived_at: float | None = None
    created_at: float
    updated_at: float
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    lock_id: str = ""

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "SessionOut":
        return cls(
            id=str(record["id"]),
            project_id=str(record["project_id"]),
            title=str(record["title"]),
            status=str(record.get("status") or "active"),
            workspace_mode=str(record.get("workspace_mode") or "isolated_worktree"),
            worktree_path=str(record.get("worktree_path") or ""),
            session_branch=str(record.get("session_branch") or ""),
            base_branch=str(record.get("base_branch") or ""),
            base_commit_sha=str(record.get("base_commit_sha") or ""),
            head_commit_sha=str(record.get("head_commit_sha") or ""),
            grounding_status=str(record.get("grounding_status") or "healthy"),
            stale_anchor_count=int(record.get("stale_anchor_count") or 0),
            parent_session_id=str(record.get("parent_session_id") or ""),
            forked_from_turn_id=str(record.get("forked_from_turn_id") or ""),
            forked_from_wave=(
                int(record["forked_from_wave"]) if record.get("forked_from_wave") is not None else None
            ),
            compaction_count=int(record.get("compaction_count") or 0),
            archived_at=(
                float(record["archived_at"]) if record.get("archived_at") is not None else None
            ),
            created_at=float(record["created_at"]),
            updated_at=float(record["updated_at"]),
            warnings=list(record.get("warnings") or []),
            lock_id=str(record.get("lock_id") or ""),
        )


class SessionCreate(BaseModel):
    """``POST /projects/{id}/sessions``：隔离策略决定锁与 Worktree 行为。"""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="新 Swarm 对话", max_length=200)
    workspace_mode: str = Field(
        default="isolated_worktree",
        description="isolated_worktree（Git 写）/ readonly_head（只读）/ direct_workspace（plain 写）",
    )
    base_branch: str = Field(default="", max_length=200)
    session_branch: str = Field(default="", max_length=200)
    owner_pid: int | None = Field(default=None, description="锁持有进程 PID，缺省取 Sidecar 自身")
    ttl_s: float | None = Field(default=None, gt=0, description="心跳有效期（秒）")
    ownership: list[str] = Field(default_factory=list, description="本会话计划写入的相对路径")
    run_id: str = ""
    card_id: str = ""


class SessionPatch(BaseModel):
    """只允许改展示字段；``workspace_mode`` / worktree 创建后不可变。"""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=200)
    status: str | None = None
    archived: bool | None = None


class SessionDeleteOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    deleted: bool = True
    locks_released: int = 0
    worktree_removed: bool = False
    worktree_path: str = ""


class SessionSnapshotOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: dict[str, Any]
    session: dict[str, Any]
    runs: list[dict[str, Any]]
    messages: list[dict[str, Any]]
    since_seq: int = 0
    snapshot_seq: int = 0


# ---------------------------------------------------------------------------
# 线程隔离与错误映射
# ---------------------------------------------------------------------------


async def _call(fn: Callable[[SessionManager], T]) -> T:
    def work() -> T:
        with SessionManager() as manager:
            return fn(manager)

    return await asyncio.to_thread(work)


def _http_error(exc: SessionError | LockError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_detail())


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.get("/projects/{project_id}/sessions", response_model=list[SessionOut])
async def list_sessions(
    project_id: str,
    include_archived: bool = Query(default=True),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[SessionOut]:
    try:
        records = await _call(
            lambda manager: manager.list_sessions(
                project_id, include_archived=include_archived, limit=limit
            )
        )
    except SessionError as exc:
        raise _http_error(exc) from exc
    return [SessionOut.from_record(record) for record in records]


@router.post("/projects/{project_id}/sessions", response_model=SessionOut, status_code=201)
async def create_session(project_id: str, payload: SessionCreate) -> SessionOut:
    """创建会话；非 Git 第二写会话返回 409（``WORKSPACE_LOCK_CONFLICT``）。"""
    try:
        record = await _call(
            lambda manager: manager.create_session(
                project_id,
                title=payload.title,
                workspace_mode=payload.workspace_mode,
                base_branch=payload.base_branch,
                session_branch=payload.session_branch,
                owner_pid=payload.owner_pid,
                ttl_s=payload.ttl_s or 120.0,
                ownership=payload.ownership,
                run_id=payload.run_id,
                card_id=payload.card_id,
            )
        )
    except (SessionError, LockError) as exc:
        raise _http_error(exc) from exc
    return SessionOut.from_record(record)


@router.get("/sessions/{session_id}", response_model=SessionOut)
async def get_session(session_id: str) -> SessionOut:
    try:
        record = await _call(lambda manager: manager.get_session(session_id))
    except SessionError as exc:
        raise _http_error(exc) from exc
    return SessionOut.from_record(record)


@router.patch("/sessions/{session_id}", response_model=SessionOut)
async def patch_session(session_id: str, payload: SessionPatch) -> SessionOut:
    try:
        record = await _call(
            lambda manager: manager.update_session(
                session_id,
                title=payload.title,
                status=payload.status,
                archived=payload.archived,
            )
        )
    except SessionError as exc:
        raise _http_error(exc) from exc
    return SessionOut.from_record(record)


@router.delete("/sessions/{session_id}", response_model=SessionDeleteOut)
async def delete_session(session_id: str) -> SessionDeleteOut:
    """固定顺序清理：锁 → Worktree → DB；失败返回结构化错误且保留记录。"""
    try:
        result = await _call(lambda manager: manager.delete_session(session_id))
    except SessionError as exc:
        raise _http_error(exc) from exc
    return SessionDeleteOut(**result)


@router.get("/sessions/{session_id}/snapshot", response_model=SessionSnapshotOut)
async def session_snapshot(
    session_id: str,
    since_seq: int = Query(default=0, ge=0),
) -> SessionSnapshotOut:
    try:
        payload = await _call(
            lambda manager: manager.snapshot_tree(session_id, since_seq=since_seq)
        )
    except SessionError as exc:
        raise _http_error(exc) from exc
    return SessionSnapshotOut(**payload)
