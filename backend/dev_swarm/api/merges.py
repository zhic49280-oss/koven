"""两级 Merge Queue REST 适配层（P2-06）。

路由（全部挂在 ``/api/v1``）：

- ``GET  /projects/{project_id}/merges``          项目级串行队列（FIFO，按 id 升序）
- ``POST /sessions/{session_id}/merges``          入队并立即执行一次合并
- ``POST /merges/{merge_id}/retry``               重试 conflict / failed 项
- ``POST /merges/{merge_id}/notify-architect``    冲突闭环：修复卡 + 冲突清单 + board seq

``notify-architect`` 的响应**不是纯文本**：必须带 ``conflict_files``、每文件
``conflict_snippets``（≤ 20 行）、要创建修复卡片的 ``session_id`` 与已投递的
``board_message_seq``，并全部落库到 ``merge_queue``（05 P2-06 防敷衍红线二）。

分层：本层只做请求/响应映射与线程隔离，禁止 SQL / subprocess / 文件读写；
所有 git 与状态机都在 :mod:`dev_swarm.core.merge_queue`。事件在
``asyncio.to_thread`` 返回后由本层投递到 EventBus（core 不得 import runtime）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, TypeVar

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from dev_swarm.core.merge_queue import MergeError, MergeQueue
from dev_swarm.runtime.event_bus import EVENT_BUS

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["merges"])

T = TypeVar("T")


# ---------------------------------------------------------------------------
# 请求 / 响应模型
# ---------------------------------------------------------------------------


class MergeOut(BaseModel):
    """``merge_queue`` 行 + 证据字段（冲突清单 / DoD 重跑 / 通知回执）。"""

    model_config = ConfigDict(extra="forbid")

    id: int
    project_id: str
    session_id: str
    run_id: str
    card_id: str = ""
    merge_level: str = "session_to_base"
    branch: str
    target_branch: str = ""
    base_commit_sha: str = ""
    head_commit_sha: str = ""
    merged_commit_sha: str = ""
    status: str = "queued"
    detail: str = ""
    pre_merge_sha: str = ""
    changed_files: list[str] = Field(default_factory=list)
    conflict_files: list[str] = Field(default_factory=list)
    conflict_snippets: dict[str, list[str]] = Field(default_factory=dict)
    dod_commands: list[str] = Field(default_factory=list)
    dod_rerun: bool = False
    retry_count: int = 0
    notify_seq: int | None = None
    notify: dict[str, Any] = Field(default_factory=dict)
    repair_card_id: str = ""
    created_at: float
    updated_at: float

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "MergeOut":
        return cls(
            id=int(record["id"]),
            project_id=str(record["project_id"]),
            session_id=str(record["session_id"]),
            run_id=str(record.get("run_id") or ""),
            card_id=str(record.get("card_id") or ""),
            merge_level=str(record.get("merge_level") or "session_to_base"),
            branch=str(record.get("branch") or ""),
            target_branch=str(record.get("target_branch") or ""),
            base_commit_sha=str(record.get("base_commit_sha") or ""),
            head_commit_sha=str(record.get("head_commit_sha") or ""),
            merged_commit_sha=str(record.get("merged_commit_sha") or ""),
            status=str(record.get("status") or "queued"),
            detail=str(record.get("detail") or ""),
            pre_merge_sha=str(record.get("pre_merge_sha") or ""),
            changed_files=list(record.get("changed_files") or []),
            conflict_files=list(record.get("conflict_files") or []),
            conflict_snippets=dict(record.get("conflict_snippets") or {}),
            dod_commands=[str(cmd) for cmd in (record.get("dod_commands") or [])],
            dod_rerun=bool(record.get("dod_rerun")),
            retry_count=int(record.get("retry_count") or 0),
            notify_seq=(
                int(record["notify_seq"]) if record.get("notify_seq") is not None else None
            ),
            notify=dict(record.get("notify") or {}),
            repair_card_id=str(record.get("repair_card_id") or ""),
            created_at=float(record["created_at"]),
            updated_at=float(record["updated_at"]),
        )


class MergeCreate(BaseModel):
    """``POST /sessions/{session_id}/merges``：默认二级合并，显式可走一级。"""

    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(default="", max_length=80)
    merge_level: str = Field(default="session_to_base", description="session_to_base | card_to_session")
    card_id: str = Field(default="", max_length=80)
    branch: str = Field(default="", max_length=200)
    dod_commands: list[str] | None = Field(
        default=None, description="显式覆盖 DoD；None 时依次取 run.dod_commands / project 默认值"
    )


class MergeRetry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dod_commands: list[str] | None = None


class MergeNotifyOut(BaseModel):
    """notify-architect 回执：结构化冲突清单 + 已投递 board 消息序号。"""

    model_config = ConfigDict(extra="forbid")

    merge_id: int
    project_id: str
    session_id: str
    branch: str = ""
    target_branch: str = ""
    conflict_files: list[str] = Field(default_factory=list)
    conflict_snippets: dict[str, list[str]] = Field(default_factory=dict)
    repair_card_id: str = ""
    board_message_seq: int
    board_thread_id: str = ""
    reentry: str = ""
    rebase_aborted: bool = True
    notified_at: float = 0.0
    reused: bool = False


# ---------------------------------------------------------------------------
# 线程隔离 + 事件投递
# ---------------------------------------------------------------------------


async def _run(call: Callable[[MergeQueue], T]) -> T:
    """在单线程工作线程里跑同步 merge 状态机，返回结果并在 loop 上发事件。"""

    def work() -> tuple[T, list[dict[str, Any]]]:
        with MergeQueue() as queue:
            result = call(queue)
            return result, queue.pop_events()

    result, events = await asyncio.to_thread(work)
    for event in events:
        EVENT_BUS.publish(event)
    return result


def _http_error(exc: MergeError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_detail())


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.get("/projects/{project_id}/merges", response_model=list[MergeOut])
async def list_merges(
    project_id: str,
    session_id: str = Query(default=""),
    status: str = Query(default=""),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[MergeOut]:
    try:
        records = await _run(
            lambda queue: queue.list_merges(
                project_id, session_id=session_id, status=status, limit=limit
            )
        )
    except MergeError as exc:
        raise _http_error(exc) from exc
    return [MergeOut.from_record(record) for record in records]


@router.post("/sessions/{session_id}/merges", response_model=MergeOut)
async def create_merge(session_id: str, payload: MergeCreate) -> MergeOut:
    """入队并立即执行一次合并；冲突/门禁失败以 200 + 对应 status 返回。"""
    level = str(payload.merge_level or "session_to_base").strip()
    if level not in ("session_to_base", "card_to_session"):
        raise _http_error(
            MergeError(
                "MERGE_LEVEL_INVALID",
                f"未知 merge_level：{level!r}",
                "merge_level 只能是 session_to_base 或 card_to_session。",
            )
        )
    if level == "card_to_session" and not payload.card_id:
        raise _http_error(
            MergeError(
                "MERGE_LEVEL_INVALID",
                "card_to_session 必须带 card_id",
                "一级合并按卡片入队；请从卡片抽屉点击「合入会话分支」并带上 card_id。",
            )
        )

    def call(queue: MergeQueue) -> dict[str, Any]:
        if level == "card_to_session":
            item = queue.enqueue_card_to_session(
                session_id,
                payload.card_id,
                branch=payload.branch,
                verify_commands=payload.dod_commands,
            )
        else:
            item = queue.enqueue_session_to_base(
                session_id, run_id=payload.run_id, dod_commands=payload.dod_commands
            )
        return queue.process(int(item["id"]))

    try:
        record = await _run(call)
    except MergeError as exc:
        raise _http_error(exc) from exc
    return MergeOut.from_record(record)


@router.post("/merges/{merge_id}/retry", response_model=MergeOut)
async def retry_merge(merge_id: int, payload: MergeRetry | None = None) -> MergeOut:
    commands = payload.dod_commands if payload is not None else None
    try:
        record = await _run(lambda queue: queue.retry(merge_id, dod_commands=commands))
    except MergeError as exc:
        raise _http_error(exc) from exc
    return MergeOut.from_record(record)


@router.post("/merges/{merge_id}/notify-architect", response_model=MergeNotifyOut)
async def notify_architect(merge_id: int) -> MergeNotifyOut:
    """冲突闭环：落库冲突清单 → 建修复卡 → 投递 board 唤醒，返回结构化回执。"""
    try:
        payload = await _run(lambda queue: queue.notify_architect(merge_id))
    except MergeError as exc:
        raise _http_error(exc) from exc
    return MergeNotifyOut(**payload)
