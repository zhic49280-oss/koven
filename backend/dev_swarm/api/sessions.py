"""多 SwarmSession 管理 REST 适配层（P2-05 / P2-07）。

路由（全部挂在 ``/api/v1``）：

- ``GET    /projects/{project_id}/sessions``  项目下会话列表（含归档折叠）
- ``POST   /projects/{project_id}/sessions``  按 ``workspace_mode`` 创建会话
- ``GET    /sessions/{session_id}``           会话详情
- ``PATCH  /sessions/{session_id}``           重命名 / 状态 / 归档
- ``DELETE /sessions/{session_id}``           释放锁 → 删 Worktree → 删 DB 行
- ``GET    /sessions/{session_id}/snapshot``  Project→Session→Run→Wave→Card + 摘要 turn
- ``POST   /sessions/{session_id}/fork``      从 turn/wave 检查点派生干净会话
- ``POST   /sessions/{session_id}/references`` 显式声明跨会话只读摘要引用
- ``GET    /sessions/{session_id}/references`` 引用列表（GET 时惰性校验 stale）
- ``GET    /sessions/{session_id}/references/{target}/turns`` 授权后只读摘要

关键 HTTP 语义：非 Git 项目开启第二个 ``direct_workspace`` 写会话时，核心层抛
``LockConflict``，本层原样映射为 **409 Conflict**，``detail.hint`` 固定为
「请以只读模式加入，或等待当前写会话结束」。

P2-07 安全语义：跨项目引用 **403 CROSS_PROJECT_REFERENCE_DENIED**；未声明引用
读取他会话 **403 REFERENCE_NOT_DECLARED**（不存在隐式读取路径）。

分层：本层只做请求/响应映射与线程隔离，**禁止** SQL、subprocess、文件读写。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, TypeVar

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from dev_swarm.core.lock_manager import LockError
from dev_swarm.core.session_fork import SessionForker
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
    # P2-07：摘要化 turn（seq/role/≤120 字）、锚点计数、记忆四分区。
    turns: list[dict[str, Any]] = Field(default_factory=list)
    anchors: dict[str, Any] = Field(default_factory=dict)
    memory: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)


class SessionForkIn(BaseModel):
    """``POST /sessions/{id}/fork``：二选一检查点 + 可选标题。"""

    model_config = ConfigDict(extra="forbid")

    from_turn_id: str | None = Field(default=None, description="从指定 chat_turn 检查点 Fork")
    from_wave: int | None = Field(default=None, ge=1, description="从 Wave 结算点 Fork")
    title: str | None = Field(default=None, max_length=200)
    inherit_memory: bool = Field(default=True, description="是否继承检查点前的三类结构化记忆")


class SessionForkOut(SessionOut):
    """新会话 + Fork 统计（继承条数 / 锚点 fresh-stale-missing / 新分支）。"""

    fork: dict[str, Any] = Field(default_factory=dict)


class SessionReferenceCreate(BaseModel):
    """``POST /sessions/{id}/references``：引用方 = 路径里的会话；目标 = 被引用会话。"""

    model_config = ConfigDict(extra="forbid")

    target_session_id: str = Field(min_length=1, description="同项目内被引用的会话 ID")
    paths: list[str] = Field(min_length=1, description="要冻结摘要的文件相对路径")
    title: str = Field(default="", max_length=200)


class SessionReferenceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    project_id: str
    target_session_id: str
    source_session_id: str
    ref_type: str
    title: str
    status: str = "valid"
    source_commit_sha: str = ""
    created_at: float
    generated_at: float | None = None
    validated_at: float | None = None
    paths: list[dict[str, Any]] = Field(default_factory=list)


class ExternalTurnsOut(BaseModel):
    """显式引用后的只读读取结果：只有 seq/角色/≤120 字摘要，没有正文。"""

    model_config = ConfigDict(extra="forbid")

    target_session_id: str
    reference_id: str
    reference_status: str = "valid"
    turns: list[dict[str, Any]] = Field(default_factory=list)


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


# ---------------------------------------------------------------------------
# P2-07：Fork / 跨会话只读引用 / 显式授权读取
# ---------------------------------------------------------------------------


@router.post("/sessions/{session_id}/fork", response_model=SessionForkOut, status_code=201)
async def fork_session(session_id: str, payload: SessionForkIn) -> SessionForkOut:
    """从检查点派生干净会话（不复制 chat_turns，继承锚点立即重算 hash）。"""
    try:
        record = await _call(
            lambda manager: SessionForker(manager).fork(
                session_id,
                from_turn_id=payload.from_turn_id,
                from_wave=payload.from_wave,
                title=payload.title,
                inherit_memory=payload.inherit_memory,
            )
        )
    except SessionError as exc:
        raise _http_error(exc) from exc
    base = SessionOut.from_record(record)
    return SessionForkOut(**base.model_dump(), fork=dict(record.get("fork") or {}))


@router.post(
    "/sessions/{session_id}/references",
    response_model=SessionReferenceOut,
    status_code=201,
)
async def create_session_reference(
    session_id: str, payload: SessionReferenceCreate
) -> SessionReferenceOut:
    """显式声明对同项目另一会话的只读引用；跨项目 → 403。"""
    try:
        record = await _call(
            lambda manager: SessionForker(manager).create_reference(
                session_id,
                target_session_id=payload.target_session_id,
                paths=payload.paths,
                title=payload.title,
            )
        )
    except SessionError as exc:
        raise _http_error(exc) from exc
    return SessionReferenceOut(**record)


@router.get("/sessions/{session_id}/references", response_model=list[SessionReferenceOut])
async def list_session_references(session_id: str) -> list[SessionReferenceOut]:
    """列出引用并做惰性校验：源文件变动的那条立即 ``stale``。"""
    try:
        records = await _call(lambda manager: SessionForker(manager).list_references(session_id))
    except SessionError as exc:
        raise _http_error(exc) from exc
    return [SessionReferenceOut(**record) for record in records]


@router.get(
    "/sessions/{session_id}/references/{target_session_id}/turns",
    response_model=ExternalTurnsOut,
)
async def read_external_turns(session_id: str, target_session_id: str) -> ExternalTurnsOut:
    """未声明引用读他会话 → 403；已声明也只返回 seq/角色/≤120 字摘要。"""
    try:
        payload = await _call(
            lambda manager: SessionForker(manager).read_external_turns(
                session_id, target_session_id
            )
        )
    except SessionError as exc:
        raise _http_error(exc) from exc
    return ExternalTurnsOut(**payload)
