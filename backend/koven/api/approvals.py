"""命令审批 REST（v15）。

路由（挂在 ``/api/v1``）：

- ``GET  /approvals``                    列出审批（默认只列 ``pending``，按请求时间升序）
- ``GET  /approvals/{id}``               单条详情（轮询/详情页）
- ``POST /approvals/{id}/decide``        ``{decision: allow|deny, scope: once|session}``

生效链路（不是只存表）：

1. 开启 ``approvals.enabled`` 后，``run_command`` / ``terminal`` 在**真正执行前**
   由 :class:`koven.core.approvals.ApprovalGate` 落一行 ``pending`` 并 ``await`` 决定；
2. 本层的 ``decide`` 调**同一个** gate 单例（``SwarmService.approval_gate()``），
   用 ``UPDATE ... WHERE status='pending'`` 的 CAS 落终态并唤醒等待中的工具调用；
3. 等待超时按拒绝处理（``APPROVAL_TIMEOUT``），显式拒绝返回 ``APPROVAL_DENIED``，
   两者都是结构化工具错误，底层执行器零调用。

语义：

- 没有等待中的工具调用时列表为空（不补假行）；
- 未知 id → 404；已被别人/超时收口 → 409 + 当前真实状态；非法 decision → 422；
- 关闭审批时列表同样为空（没人写 pending），但历史行仍可通过 ``?status=`` 回看。

分层：``api`` 只做映射；SQL 在 ``SwarmDB``，挂起/唤醒在 ``core.approvals``。
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from koven.api.swarm_service import SwarmService
from koven.core.db import SwarmDB
from koven.storage.paths import AppPaths

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["approvals"])


# ---------------------------------------------------------------------------
# 模型
# ---------------------------------------------------------------------------


class ApprovalOut(BaseModel):
    """一条工具审批（``args`` 是当时的真实入参快照）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    session_id: str = ""
    run_id: str = ""
    card_id: str = ""
    worker_id: str = ""
    role: str = ""
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""
    status: str = "pending"
    scope: str = "once"
    decided_by: str = ""
    decision_note: str = ""
    requested_at: float
    expires_at: float = 0.0
    decided_at: Optional[float] = None

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "ApprovalOut":
        return cls(
            id=str(record["id"]),
            session_id=str(record.get("session_id") or ""),
            run_id=str(record.get("run_id") or ""),
            card_id=str(record.get("card_id") or ""),
            worker_id=str(record.get("worker_id") or ""),
            role=str(record.get("role") or ""),
            tool_name=str(record.get("tool_name") or ""),
            args=dict(record.get("args") or {}),
            reason=str(record.get("reason") or ""),
            status=str(record.get("status") or "pending"),
            scope=str(record.get("scope") or "once"),
            decided_by=str(record.get("decided_by") or ""),
            decision_note=str(record.get("decision_note") or ""),
            requested_at=float(record["requested_at"]),
            expires_at=float(record.get("expires_at") or 0.0),
            decided_at=(
                float(record["decided_at"])
                if record.get("decided_at") is not None
                else None
            ),
        )


class ApprovalListOut(BaseModel):
    """审批列表 + 同范围内的待决定数。"""

    model_config = ConfigDict(extra="forbid")

    items: list[ApprovalOut]
    pending: int


class ApprovalDecisionIn(BaseModel):
    """``decide`` 请求体：只接受 allow / deny，范围一次或整个会话。"""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["allow", "deny"]
    scope: Literal["once", "session"] = "once"
    note: str = Field(default="", max_length=2000)


# ---------------------------------------------------------------------------
# 线程隔离
# ---------------------------------------------------------------------------


def _list(session_id: str, status: str, limit: int) -> tuple[list[dict[str, Any]], int]:
    db = SwarmDB(AppPaths().db_path)
    try:
        items = db.list_tool_approvals(session_id=session_id, status=status, limit=limit)
        pending = len(
            db.list_tool_approvals(
                session_id=session_id, status="pending", limit=10_000
            )
        )
        return items, pending
    finally:
        db.close()


def _get(approval_id: str) -> Optional[dict[str, Any]]:
    db = SwarmDB(AppPaths().db_path)
    try:
        return db.get_tool_approval(approval_id)
    finally:
        db.close()


def _not_found(approval_id: str) -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={
            "code": "APPROVAL_NOT_FOUND",
            "message": f"审批 {approval_id} 不存在",
        },
    )


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.get("/approvals", response_model=ApprovalListOut)
async def list_approvals(
    session_id: str = Query(default="", description="可选：只看某个会话的审批"),
    status: str = Query(default="pending", description="pending / allowed / denied / timeout / cancelled；空 = 全部"),
    limit: int = Query(default=200, ge=1, le=1000),
) -> ApprovalListOut:
    """列出审批；默认只看 ``pending``（没有等待中的调用时就是空列表）。"""

    items, pending = await asyncio.to_thread(
        _list, str(session_id or "").strip(), str(status or "").strip(), limit
    )
    return ApprovalListOut(
        items=[ApprovalOut.from_record(item) for item in items], pending=pending
    )


@router.get("/approvals/{approval_id}", response_model=ApprovalOut)
async def get_approval(approval_id: str) -> ApprovalOut:
    """单条审批详情。"""

    record = await asyncio.to_thread(_get, approval_id)
    if record is None:
        raise _not_found(approval_id)
    return ApprovalOut.from_record(record)


@router.post("/approvals/{approval_id}/decide", response_model=ApprovalOut)
async def decide_approval(
    approval_id: str, payload: ApprovalDecisionIn
) -> ApprovalOut:
    """允许/拒绝一次挂起的工具调用（唤醒等待者）。"""

    target = "allowed" if payload.decision == "allow" else "denied"
    gate = SwarmService.instance().approval_gate()
    try:
        row = await gate.decide(
            approval_id,
            decision=payload.decision,
            scope=payload.scope,
            decided_by="ui",
            note=payload.note,
        )
    except KeyError as exc:
        raise _not_found(approval_id) from exc
    except ValueError as exc:  # pydantic 已挡住，这里只防直接调用
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_DECISION", "message": str(exc)},
        ) from exc

    status = str(row.get("status") or "")
    if status != target:
        # 已被超时/取消/另一个决定收口：绝不改写，如实回报当前状态。
        raise HTTPException(
            status_code=409,
            detail={
                "code": "APPROVAL_ALREADY_DECIDED",
                "message": f"审批已经是 {status}，不能再次决定",
                "status": status,
            },
        )
    return ApprovalOut.from_record(row)
