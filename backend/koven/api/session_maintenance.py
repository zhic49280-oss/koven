"""会话维护 REST（手动强制折叠 / 裁剪旧工具输出）。

路由（挂在 ``/api/v1``）：

- ``POST /sessions/{session_id}/compact`` —— 强制折叠早期轮次（``force=True``）；
- ``POST /sessions/{session_id}/prune``   —— 把可重放的旧工具输出换成占位行。

语义（与 ``core.session_maintenance`` 一致，这里只做 HTTP 映射）：

- **不许静默**：``before_*`` / ``after_*`` 是 ``token_meter`` 的真实测量，没有可测
  内容时是 ``null``，不用 0 顶替；
- **不假装压了**：没有可折叠 / 可裁剪的内容时 ``ok=true`` + 计数 0 + ``reason``，
  且 ``before == after``；
- **窗口只认目录**：``compact`` 的窗口来自 ``model_catalog``，取不到就
  ``window=null`` + ``window_source="unavailable"``，绝不拿估算值当窗口；
- 会话不存在 → **404**；会话 id 非法 / 参数越界 → **422**；正常路径不 500。

分层：SQL 全在 ``SwarmDB`` / ``core`` 层，``api`` 只 import 注册表（``tools``）取
可裁工具名单，不做 IO。
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from koven.core.db import SwarmDB
from koven.core.session_maintenance import compact_session, prune_session
from koven.storage.app_config import load_config
from koven.storage.paths import AppPaths
from koven.tools.prune_policy import canonical_tool_name, prunable_tool_names

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["sessions"])


class CompactOut(BaseModel):
    """``POST /sessions/{session_id}/compact`` 的响应体。"""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    strategy: str = "fold"
    before_tokens: Optional[int] = None
    after_tokens: Optional[int] = None
    before_ratio: Optional[float] = None
    after_ratio: Optional[float] = None
    folded_turns: int = 0
    keep_recent_turns: int = 0
    window: Optional[int] = None
    window_source: str = "unavailable"
    handoff_used: bool = False
    #: ``""`` = 真的折了；``nothing_to_fold`` = 没有可折叠内容（不是失败）。
    reason: str = ""
    #: ``compaction_runs`` 主键（折叠走 started→pruned→committed 的账本）。
    compaction_run_id: Optional[int] = None


class PruneOut(BaseModel):
    """``POST /sessions/{session_id}/prune`` 的响应体。"""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    pruned_items: int = 0
    pruned_chars: int = 0
    tokens_before: Optional[int] = None
    tokens_after: Optional[int] = None
    kept_recent_turns: int = 0
    by_tool: dict[str, int] = Field(default_factory=dict)
    #: ``tokens_*`` 的测量面（工具输出，不是 ``chat_turns`` 上下文）。
    token_source: str = "tool_outputs"
    reason: str = ""


def _load_compression() -> tuple[float, int]:
    """读 ``config.compression`` 的 ``(max_context_ratio, keep_recent_turns)``。"""

    config = load_config(AppPaths(create=False))
    compression = config.compression
    return float(compression.max_context_ratio), int(compression.keep_recent_turns)


def _compact(session_id: str) -> Optional[dict[str, Any]]:
    """工作线程：读配置 + 独立连接执行折叠（请求结束即关库）。"""

    ratio, keep = _load_compression()
    db = SwarmDB(AppPaths().db_path)
    try:
        return compact_session(
            db, session_id, pressure_threshold=ratio, keep_recent_turns=keep
        )
    finally:
        db.close()


def _prune(session_id: str, keep_recent_turns: int) -> Optional[dict[str, Any]]:
    """工作线程：从注册表推导可裁工具后裁剪旧工具输出。"""

    db = SwarmDB(AppPaths().db_path)
    try:
        return prune_session(
            db,
            session_id,
            keep_recent_turns=keep_recent_turns,
            prunable_tools=prunable_tool_names(),
            canonicalize=canonical_tool_name,
        )
    finally:
        db.close()


def _not_found(session_id: str) -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={"code": "SESSION_NOT_FOUND", "message": f"会话 {session_id} 不存在"},
    )


@router.post("/sessions/{session_id}/compact", response_model=CompactOut)
async def post_session_compact(session_id: str) -> CompactOut:
    """强制折叠早期轮次；返回折叠前后真实 token 与窗口来源。"""

    try:
        payload = await asyncio.to_thread(_compact, session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_SESSION_ID", "message": str(exc)},
        ) from exc
    if payload is None:
        raise _not_found(session_id)
    return CompactOut(**payload)


@router.post("/sessions/{session_id}/prune", response_model=PruneOut)
async def post_session_prune(
    session_id: str,
    keep_recent_turns: int = Query(
        3,
        ge=0,
        le=200,
        description="最近多少轮内的工具输出一律不动（默认 3）",
    ),
) -> PruneOut:
    """裁剪可重放的旧工具输出，并把每次裁剪写入 ``tool_prune_runs`` 审计表。"""

    try:
        payload = await asyncio.to_thread(_prune, session_id, keep_recent_turns)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_SESSION_ID", "message": str(exc)},
        ) from exc
    if payload is None:
        raise _not_found(session_id)
    return PruneOut(**payload)
