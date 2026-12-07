"""会话用量 REST（状态栏三项指标：上下文占用 / 缓存利用率 / 生成速度）。

路由（挂在 ``/api/v1``）：

- ``GET /sessions/{session_id}/usage?limit=``

语义：

- **没有数据就是 ``null``**：从未有过 ``llm_requests`` 行时 cache/speed 全 ``null``；
  会话还没有任何 turn 时 ``context.used_tokens`` 也是 ``null``（不补 0）；
- 窗口只认 ``model_catalog`` 里的真实值，查不到时 ``ratio=null`` 且
  ``sources.window="unavailable"``，前端据此显示「未知」；
- 会话不存在 → **404**；``limit`` 越界 / 会话 id 非法 → **422**；正常路径不 500。

分层：SQL 全部在 :mod:`koven.core.session_usage` 与 ``SwarmDB`` 的公共方法里，
本层只做 HTTP 映射与线程隔离（``api/`` 不得 import sqlite3）。
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from koven.core.db import SwarmDB
from koven.core.session_usage import build_session_usage
from koven.storage.paths import AppPaths

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["sessions"])


class ContextUsageOut(BaseModel):
    """上下文占用：已用 token / 真实窗口 / 占比（任一缺失即 ``null``）。"""

    model_config = ConfigDict(extra="forbid")

    used_tokens: Optional[int] = None
    window: Optional[int] = None
    ratio: Optional[float] = None
    #: ``estimated`` = 字符类别估算；``usage`` = 以 provider 回报的 prompt_tokens 为锚。
    #: UI 据此决定是否给数字加 ``~``；``None`` = 还没有任何可测内容。
    baseline: Optional[str] = None
    #: 锚点所在 turn 序号（仅 ``baseline="usage"`` 时有值）。
    anchored_at_seq: Optional[int] = None


class CacheUsageOut(BaseModel):
    """缓存利用率：最近一次成功调用的 prompt / cached 与命中率。"""

    model_config = ConfigDict(extra="forbid")

    prompt_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None
    hit_ratio: Optional[float] = None


class SpeedUsageOut(BaseModel):
    """生成速度：completion token、延迟与折算的 t/s。"""

    model_config = ConfigDict(extra="forbid")

    completion_tokens: Optional[int] = None
    latency_ms: Optional[int] = None
    tokens_per_second: Optional[float] = None


class UsageModelOut(BaseModel):
    """最近一次成功调用使用的 provider / model（无数据时为空串）。"""

    model_config = ConfigDict(extra="forbid")

    provider: str = ""
    model: str = ""


class UsageSourcesOut(BaseModel):
    """字段来源：窗口来自模型目录/内置已知规格还是不可用；台账固定 ``llm_requests``。"""

    model_config = ConfigDict(extra="forbid")

    window: Literal["model_catalog", "builtin", "unavailable"] = "unavailable"
    usage: Literal["llm_requests"] = "llm_requests"


class RoleUsageSummaryOut(BaseModel):
    """Measured per-role token aggregation (no synthetic cost/billing fields)."""

    model_config = ConfigDict(extra="forbid")

    role: str
    requests: int
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    cached_tokens: Optional[int] = None
    total_tokens: Optional[int] = None


class SessionUsageOut(BaseModel):
    """``GET /sessions/{session_id}/usage`` 的响应体。"""

    model_config = ConfigDict(extra="forbid")

    context: ContextUsageOut
    cache: CacheUsageOut
    speed: SpeedUsageOut
    model: UsageModelOut
    updated_at: Optional[str] = None
    sources: UsageSourcesOut
    by_role: list[RoleUsageSummaryOut] = Field(default_factory=list)


def _load_usage(session_id: str, lookback: int) -> Optional[dict[str, Any]]:
    """在工作线程用独立连接读库（请求结束后关闭）。"""

    db = SwarmDB(AppPaths().db_path)
    try:
        return build_session_usage(db, session_id, lookback=lookback)
    finally:
        db.close()


@router.get("/sessions/{session_id}/usage", response_model=SessionUsageOut)
async def get_session_usage(
    session_id: str,
    limit: int = Query(
        50,
        ge=1,
        le=500,
        description="在最近多少条 llm_requests 台账内回溯「最近一次成功调用」",
    ),
) -> SessionUsageOut:
    """返回会话用量快照；无数据字段为 ``null``，不补 0。"""

    try:
        payload = await asyncio.to_thread(_load_usage, session_id, limit)
    except ValueError as exc:
        # 空 / 纯空白的 session_id：属于参数非法，不是服务端错误。
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_SESSION_ID", "message": str(exc)},
        ) from exc
    if payload is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "SESSION_NOT_FOUND", "message": f"会话 {session_id} 不存在"},
        )
    return SessionUsageOut(**payload)
