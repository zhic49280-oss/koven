"""看板卡片状态 REST 适配层。

``PATCH /api/v1/cards/{card_id}``：看板拖拽列时改 ``cards.status``。

- 合法值是 ``schemas.CardStatus`` 的六个取值（``contract`` / ``developing`` /
  ``review`` / ``done`` / ``blocked`` / ``interrupted``），非法值由 Pydantic 枚举
  直接返回 **422**，不会被静默改写成别的列；
- 卡不存在（或给了 ``session_id`` 却对不上）返回 **404**，错误体是
  ``{code, message, hint}`` 结构化形状，与 ``/sessions`` 系列一致；
- 返回**更新后的整行**（字段与 DB 水合结果同形），前端可直接替换看板里的卡；
  快照 ``/sessions/{id}/snapshot`` 与 ``/projects/{id}/sessions`` 读的是同一行，
  因此下一次快照一定能读到新值。

分层：``api`` 只做请求/响应映射，跨线程调用 ``core``；不写 SQL、不碰磁盘。
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from koven.core.session_manager import SessionError, SessionManager
from koven.schemas import CardStatus

__all__ = ["router", "CardOut", "CardPatchIn"]

router = APIRouter(prefix="/api/v1", tags=["cards"])


class CardPatchIn(BaseModel):
    """``PATCH /cards/{card_id}``：目前只允许改看板状态。"""

    model_config = ConfigDict(extra="forbid")

    status: CardStatus = Field(description="目标看板列：contract/developing/review/done/blocked/interrupted")
    session_id: str | None = Field(
        default=None,
        max_length=128,
        description="可选：给了就校验卡片确实属于该会话；会话或归属不符返回 404",
    )


class CardOut(BaseModel):
    """``cards`` 行（DB 水合后形状）：看板直接渲染，字段名与快照里的卡片一致。"""

    # extra="allow"：DAL 以后加列（如 snapshot 补的 ``evidence_count``）不会把响应打红。
    model_config = ConfigDict(extra="allow")

    id: str
    session_id: str
    run_id: str
    wave: int = 1
    role: str = ""
    stage: str = "develop"
    ui_mode: str = "app"
    title: str = ""
    goal: str = ""
    status: str = CardStatus.contract.value
    #: DB 水合把 ``*_json`` 列解析成列表/对象；字段名与快照里的卡片保持一致。
    ownership: list[str] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    handle: dict[str, Any] = Field(default_factory=dict)
    attempt: int = 0
    rejections: int = 0
    last_rejection_reason: str = ""
    blocked_reason: str = ""
    human_reply: str = ""
    subagent_id: str = ""
    verifier_subagent_id: str = ""
    child_session_id: str = ""
    correlation_id: str = ""
    worktree_path: str = ""
    worktree_branch: str = ""
    base_commit_sha: str = ""
    head_commit_sha: str = ""
    #: none / verified / missing / stale（卡状态之外的另一条轴，不在这里改写）。
    evidence_status: str = "none"
    summary: str = ""
    last_activity_at: float = 0.0
    created_at: float = 0.0
    updated_at: float = 0.0

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "CardOut":
        return cls(
            id=str(record["id"]),
            session_id=str(record.get("session_id") or ""),
            run_id=str(record.get("run_id") or ""),
            wave=int(record.get("wave") or 1),
            role=str(record.get("role") or ""),
            stage=str(record.get("stage") or "develop"),
            ui_mode=str(record.get("ui_mode") or "app"),
            title=str(record.get("title") or ""),
            goal=str(record.get("goal") or ""),
            status=str(record.get("status") or CardStatus.contract.value),
            ownership=list(record.get("ownership") or []),
            depends_on=list(record.get("depends_on") or []),
            handle=dict(record.get("handle") or {}),
            attempt=int(record.get("attempt") or 0),
            rejections=int(record.get("rejections") or 0),
            last_rejection_reason=str(record.get("last_rejection_reason") or ""),
            blocked_reason=str(record.get("blocked_reason") or ""),
            human_reply=str(record.get("human_reply") or ""),
            subagent_id=str(record.get("subagent_id") or ""),
            verifier_subagent_id=str(record.get("verifier_subagent_id") or ""),
            child_session_id=str(record.get("child_session_id") or ""),
            correlation_id=str(record.get("correlation_id") or ""),
            worktree_path=str(record.get("worktree_path") or ""),
            worktree_branch=str(record.get("worktree_branch") or ""),
            base_commit_sha=str(record.get("base_commit_sha") or ""),
            head_commit_sha=str(record.get("head_commit_sha") or ""),
            evidence_status=str(record.get("evidence_status") or "none"),
            summary=str(record.get("summary") or ""),
            last_activity_at=float(record.get("last_activity_at") or 0.0),
            created_at=float(record.get("created_at") or 0.0),
            updated_at=float(record.get("updated_at") or 0.0),
        )


def _http_error(exc: SessionError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_detail())


@router.patch("/cards/{card_id}", response_model=CardOut)
async def patch_card(card_id: str, payload: CardPatchIn) -> CardOut:
    """改单张看板卡的状态列，返回更新后的整行。"""

    def work() -> dict[str, Any]:
        with SessionManager() as manager:
            return manager.update_card_status(
                card_id,
                status=payload.status.value,
                session_id=payload.session_id or "",
            )

    try:
        record = await asyncio.to_thread(work)
    except SessionError as exc:
        raise _http_error(exc) from exc
    return CardOut.from_record(record)
