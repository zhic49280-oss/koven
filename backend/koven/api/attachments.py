"""附件上传/下载 REST 适配层（P1-07）。

- ``POST /api/v1/projects/{project_id}/attachments``：multipart（``session_id``
  表单字段 + ``file``）；魔数校验、15MB 上限与落盘全部委托
  :class:`koven.storage.AttachmentStore`，本层只做参数/HTTP 映射；
- ``GET /api/v1/attachments/{attachment_id}``：带 Bearer 鉴权（中间件已就位）
  的流式下载，``Content-Type`` 由落盘时识别出的魔数决定；
- ``DELETE /api/v1/attachments/{attachment_id}``：删除本体 + ``.meta.json``
  记录（附件没有独立 DB 表，sidecar 就是它的记录），不存在返回 404；
  磁盘错误不吞，映射 500 让调用方知道「没删掉」；
- 响应体永远只有引用元数据，**绝不出现 Base64 / ``data:`` 前缀**，避免
  SQLite 与 JSON 被图片撑爆（05 P1-07 防敷衍红线）。

分层：``api`` 只 import ``storage``，不直接读写文件（ARCHITECTURE §2）。
"""

from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from koven.storage import AppPaths, AttachmentStore, PathEscapeError
from koven.storage.attachments import (
    MAX_ATTACHMENT_BYTES,
    AttachmentError,
    AttachmentTooLargeError,
    UnsupportedAttachmentError,
)

__all__ = ["router", "AttachmentUploadResponse", "get_attachment_store"]

router = APIRouter(prefix="/api/v1", tags=["attachments"])


class AttachmentUploadResponse(BaseModel):
    """上传成功的引用元数据；``width`` / ``height`` 解析不出时为 ``null``。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    mime: str
    size: int
    width: int | None = None
    height: int | None = None


class AttachmentDeleteResponse(BaseModel):
    """删除成功的引用（只回 id + 布尔，不回文件内容）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    deleted: bool = True


def get_attachment_store() -> AttachmentStore:
    """按当前 ``KOVEN_HOME`` 解析数据根（不在 import 时创建目录）。"""
    return AttachmentStore(AppPaths())


@router.post(
    "/projects/{project_id}/attachments",
    response_model=AttachmentUploadResponse,
    status_code=200,
)
def upload_attachment(
    project_id: str,
    session_id: str = Form(..., min_length=1, max_length=128),
    file: UploadFile = File(...),
) -> AttachmentUploadResponse:
    """上传一张安全位图并落盘；非图片内容 400，超限 413（均不落盘）。"""
    payload = file.file.read(MAX_ATTACHMENT_BYTES + 1)
    if len(payload) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"file too large: {len(payload)} bytes exceeds {MAX_ATTACHMENT_BYTES} byte limit",
        )

    store = get_attachment_store()
    try:
        meta = store.save(project_id, session_id, file.filename, payload)
    except AttachmentTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except (UnsupportedAttachmentError, AttachmentError, PathEscapeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return AttachmentUploadResponse(
        id=meta.id,
        mime=meta.mime,
        size=meta.size,
        width=meta.width,
        height=meta.height,
    )


@router.get("/attachments/{attachment_id}")
def download_attachment(attachment_id: str) -> StreamingResponse:
    """流式返回原始字节；未知/非法 id 一律 404，不泄露目录结构。"""
    result = get_attachment_store().stream(attachment_id)
    if result is None:
        raise HTTPException(status_code=404, detail="attachment not found")
    meta, chunks = result
    headers = {
        "Content-Length": str(meta.size),
        "Content-Disposition": f'inline; filename="{meta.id}.{meta.ext}"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }
    return StreamingResponse(chunks, media_type=meta.mime, headers=headers)


@router.delete("/attachments/{attachment_id}", response_model=AttachmentDeleteResponse)
def delete_attachment(attachment_id: str) -> AttachmentDeleteResponse:
    """删除附件本体 + ``.meta.json`` 记录；不存在 404，磁盘失败 500（不吞错）。"""
    store = get_attachment_store()
    try:
        meta = store.delete(attachment_id)
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"failed to delete attachment {attachment_id}: {exc}",
        ) from exc
    if meta is None:
        raise HTTPException(status_code=404, detail="attachment not found")
    return AttachmentDeleteResponse(id=meta.id)
