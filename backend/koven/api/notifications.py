"""通知中心 REST（v15）。

路由（挂在 ``/api/v1``）：

- ``GET  /notifications``                  分页列表 + 未读数（``?session_id=&unread_only=&limit=&offset=``）
- ``POST /notifications/{id}/read``        标记单条已读（幂等）
- ``POST /notifications/read-all``         全部标已读（可按会话收窄）

语义：

- 通知是**用户收件箱**，不是 swarm 会话状态：不传 ``session_id`` 就是全量，
  传了才按会话过滤；``unread`` 与列表使用同一个过滤条件，数字不会和列表打架。
- 没有数据就是空列表 + ``unread=0``，不补假行、不编标题。
- 未知 id → 404；空 id / 越界分页 → 422（FastAPI 校验）；无 Bearer → 401（中间件）。

分层：本层只做 HTTP 映射与线程隔离，SQL 全在 :class:`koven.core.db.SwarmDB`。
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from koven.core.db import SwarmDB
from koven.storage.paths import AppPaths

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["notifications"])


# ---------------------------------------------------------------------------
# 响应模型
# ---------------------------------------------------------------------------


class NotificationOut(BaseModel):
    """一条通知（``read`` 由 ``read_at IS NOT NULL`` 派生）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    kind: str
    level: str = "info"
    title: str
    body: str = ""
    project_id: str = ""
    session_id: str = ""
    run_id: str = ""
    card_id: str = ""
    source: str = ""
    source_id: str = ""
    read: bool = False
    read_at: Optional[float] = None
    created_at: float

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "NotificationOut":
        return cls(
            id=str(record["id"]),
            kind=str(record.get("kind") or ""),
            level=str(record.get("level") or "info"),
            title=str(record.get("title") or ""),
            body=str(record.get("body") or ""),
            project_id=str(record.get("project_id") or ""),
            session_id=str(record.get("session_id") or ""),
            run_id=str(record.get("run_id") or ""),
            card_id=str(record.get("card_id") or ""),
            source=str(record.get("source") or ""),
            source_id=str(record.get("source_id") or ""),
            read=bool(record.get("read", record.get("read_at") is not None)),
            read_at=(
                float(record["read_at"]) if record.get("read_at") is not None else None
            ),
            created_at=float(record["created_at"]),
        )


class NotificationListOut(BaseModel):
    """一页通知 + 总数/未读（分页用 ``total``，角标用 ``unread``）。"""

    model_config = ConfigDict(extra="forbid")

    items: list[NotificationOut]
    total: int
    unread: int
    limit: int
    offset: int


class ReadAllOut(BaseModel):
    """``read-all`` 回执：真实更新条数 + 更新后的未读数。"""

    model_config = ConfigDict(extra="forbid")

    updated: int
    unread: int


# ---------------------------------------------------------------------------
# 线程隔离
# ---------------------------------------------------------------------------


def _open_db() -> SwarmDB:
    return SwarmDB(AppPaths().db_path)


def _list(
    session_id: str, unread_only: bool, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int, int]:
    db = _open_db()
    try:
        items = db.list_notifications(
            session_id=session_id,
            unread_only=unread_only,
            limit=limit,
            offset=offset,
        )
        total = db.count_notifications(session_id=session_id, unread_only=unread_only)
        unread = db.count_unread_notifications(session_id=session_id)
        return items, total, unread
    finally:
        db.close()


def _mark_read(notification_id: str) -> Optional[dict[str, Any]]:
    db = _open_db()
    try:
        return db.mark_notification_read(notification_id)
    finally:
        db.close()


def _mark_all(session_id: str) -> tuple[int, int]:
    db = _open_db()
    try:
        updated = db.mark_all_notifications_read(session_id=session_id)
        unread = db.count_unread_notifications(session_id=session_id)
        return updated, unread
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.get("/notifications", response_model=NotificationListOut)
async def list_notifications(
    session_id: str = Query(default="", description="可选：只看某个会话的通知"),
    unread_only: bool = Query(default=False, description="只返回未读"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> NotificationListOut:
    """分页列出通知（时间倒序）+ 未读数。"""

    items, total, unread = await asyncio.to_thread(
        _list, str(session_id or "").strip(), bool(unread_only), limit, offset
    )
    return NotificationListOut(
        items=[NotificationOut.from_record(item) for item in items],
        total=total,
        unread=unread,
        limit=limit,
        offset=offset,
    )


@router.post("/notifications/read-all", response_model=ReadAllOut)
async def mark_all_read(
    session_id: str = Query(default="", description="可选：只清某个会话的未读"),
) -> ReadAllOut:
    """把未读全部标已读，返回真实更新条数与剩余未读。"""

    updated, unread = await asyncio.to_thread(
        _mark_all, str(session_id or "").strip()
    )
    return ReadAllOut(updated=updated, unread=unread)


@router.post("/notifications/{notification_id}/read", response_model=NotificationOut)
async def mark_notification_read(notification_id: str) -> NotificationOut:
    """标记单条已读；重复调用幂等。"""

    record = await asyncio.to_thread(_mark_read, notification_id)
    if record is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "NOTIFICATION_NOT_FOUND",
                "message": f"通知 {notification_id} 不存在",
            },
        )
    return NotificationOut.from_record(record)
