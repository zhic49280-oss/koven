"""会话导出 REST：``POST /api/v1/sessions/{session_id}/export``。

前端输入框的 ``/export`` 命令走这里（CLI 侧是 ``koven sessions export <id>``）。
两端**共用** :func:`koven.core.session_export.export_session`，本层只做 HTTP 映射，
不自己渲染、不自己写盘（写盘与字节数都在 core）。

语义：

- body ``{"format": "jsonl" | "md"}``，缺省 ``jsonl``；其他值 → **422**；
- 成功：落到 ``<home>/exports/sessions-YYYYMMDD-HHMMSS/<session_id>.<ext>``，
  返回**落盘后的绝对路径**、真实轮数与真实文件大小 ``bytes``；
- 会话不存在 → **404**；
- 会话存在但没有任何轮次 → **200** + ``{"path": null, "turns": 0,
  "reason": "no_turns"}``，**不建目录、不生成空文件**；
- 写盘失败 → **500**，``detail.message`` 是可读原因（不吞异常）。
"""

from __future__ import annotations

import asyncio
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from koven.core.db import SwarmDB
from koven.core.session_export import ExportError, SessionExport, export_session
from koven.storage.paths import AppPaths

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["sessions"])

#: ``ExportError.code`` → HTTP 状态码；未列出的按 500 处理（可读 detail，不吞）。
_STATUS_BY_CODE = {
    "SESSION_NOT_FOUND": 404,
    "EXPORT_FORMAT_INVALID": 422,
    "EXPORT_SESSION_INVALID": 422,
    "EXPORT_WRITE_FAILED": 500,
}


class SessionExportIn(BaseModel):
    """导出参数；Pydantic 保证非法格式在进 handler 前就是 422。"""

    model_config = ConfigDict(extra="forbid")

    format: Literal["jsonl", "md"] = Field(
        default="jsonl", description="jsonl（机器读，默认）/ md（人读）"
    )


class SessionExportOut(BaseModel):
    """导出结果：无轮次时 ``path=None``、``bytes=None``、``reason="no_turns"``。"""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    path: Optional[str] = None
    format: Literal["jsonl", "md"] = "jsonl"
    turns: int = 0
    #: 落盘文件真实大小；没有生成文件时为 ``None``（不补 0）。
    bytes: Optional[int] = None
    #: ``no_turns`` = 会话存在但没有对话，未生成文件；正常导出为 ``None``。
    reason: Optional[str] = None


def _export(session_id: str, fmt: str) -> Optional[SessionExport]:
    """在工作线程用独立连接导出（不碰 api 层的文件 IO）。"""

    db = SwarmDB(AppPaths().db_path)
    try:
        return export_session(
            db,
            session_id,
            format=fmt,
            base_dir=AppPaths().root / "exports",
        )
    finally:
        db.close()


def _http_error(exc: ExportError) -> HTTPException:
    status = _STATUS_BY_CODE.get(exc.code, 500)
    return HTTPException(
        status_code=status,
        detail={"code": exc.code, "message": exc.message},
    )


@router.post("/sessions/{session_id}/export", response_model=SessionExportOut)
async def export_session_endpoint(
    session_id: str, payload: SessionExportIn | None = None
) -> SessionExportOut:
    """导出单个会话；无轮次返回 200 + ``reason=no_turns``，不写空文件。"""

    body = payload or SessionExportIn()
    try:
        item = await asyncio.to_thread(_export, session_id, body.format)
    except ExportError as exc:
        raise _http_error(exc) from exc

    if item is None:
        return SessionExportOut(
            session_id=session_id,
            path=None,
            format=body.format,
            turns=0,
            bytes=None,
            reason="no_turns",
        )
    return SessionExportOut(
        session_id=item.session_id,
        path=str(item.path),
        format=body.format,
        turns=item.turns,
        bytes=item.size_bytes,
        reason=None,
    )
