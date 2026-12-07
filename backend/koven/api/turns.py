"""会话对话与推进 REST（P5-02 补的缺口：前端一直在打 ``POST /sessions/{id}/turns``）。

路由（全部挂在 ``/api/v1``）：

- ``POST /sessions/{session_id}/turns``                    发一条消息并驱动一轮 Architect；
- ``POST /sessions/{session_id}/runs/{run_id}/advance``    机械推进（启动 verifier / 收口 Run）。

语义：

- **不伪造成功**：模型缺 provider / 输出被证据门禁拦下时，响应里 ``ok=false`` +
  ``blocked``/``reason``，HTTP 仍是 200（前端要展示原因，不是网络错误）；
- **会话忙**：同一会话并发发消息由服务层 ``asyncio.Lock`` 串行化，不并发写同一个 Run；
- 分层：本层只做 HTTP 映射，装配在 :mod:`koven.api.swarm_service`。
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from koven.api.swarm_service import ServiceError, SwarmService

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["turns"])


class TurnAttachmentIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    mime: str = ""


class TurnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(default="", max_length=20000)
    attachments: list[TurnAttachmentIn] = Field(default_factory=list)
    mode: str = ""
    #: 本次 turn 的模型覆盖（不落库）：不传 = 用会话已存选择；传了只影响这一轮。
    provider_id: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=200)
    reasoning_effort: Literal["low", "medium", "high"] | None = Field(default=None)


class TurnOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    session_id: str
    run_id: str = ""
    mode: str = ""
    blocked: bool = False
    reason: str = ""
    rounds: int = 0
    final_text: str = ""
    turn_id: str = ""
    user_turn_id: str = ""
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    elapsed_ms: int = 0


class AdvanceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    run_id: str
    phase: str = ""
    launched_verifiers: int = 0
    completed_now: list[str] = Field(default_factory=list)
    cards: list[dict[str, Any]] = Field(default_factory=list)


def _service() -> SwarmService:
    return SwarmService.instance()


async def _run(fn: Any) -> Any:
    try:
        return await fn()
    except ServiceError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc


@router.post("/sessions/{session_id}/turns", response_model=TurnOut)
async def create_turn(session_id: str, payload: TurnIn) -> TurnOut:
    service = _service()
    attachments = [item.model_dump() for item in payload.attachments]
    record = await _run(
        lambda: service.run_turn(
            session_id,
            payload.content,
            mode=payload.mode,
            attachments=attachments,
            provider_id=payload.provider_id,
            model=payload.model,
            reasoning_effort=payload.reasoning_effort,
        )
    )
    return TurnOut(**record)


class SteerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    card_id: str = ""


class SteerOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    delivered: int = 0
    text: str = ""


@router.post("/sessions/{session_id}/steer", response_model=SteerOut)
async def steer_session(session_id: str, payload: SteerIn) -> SteerOut:
    """运行中继续发消息 = 引导当前 worker；没有在跑的 worker 时明确返回 ok=false。"""

    service = _service()
    result = await _run(lambda: service.steer_run(session_id, payload.text, card_id=payload.card_id))
    return SteerOut(**result)


class InterruptOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    run_id: str
    phase: str = ""
    cancelled_workers: int = 0
    stopped_cards: list[str] = Field(default_factory=list)


@router.post("/sessions/{session_id}/runs/{run_id}/interrupt", response_model=InterruptOut)
async def interrupt_run(session_id: str, run_id: str) -> InterruptOut:
    service = _service()
    result = await _run(lambda: service.interrupt_run(session_id, run_id))
    return InterruptOut(**result)


class CancelOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    cancelled: bool = False


@router.post("/sessions/{session_id}/cancel", response_model=CancelOut)
async def cancel_session_turn(session_id: str) -> CancelOut:
    service = _service()
    if service.db.get_session(session_id) is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "SESSION_NOT_FOUND", "message": f"会话 {session_id} 不存在"},
        )
    cancelled = service.cancel_chat_turn(session_id)
    return CancelOut(ok=True, cancelled=cancelled)


@router.post("/sessions/{session_id}/runs/{run_id}/advance", response_model=AdvanceOut)
async def advance_run(session_id: str, run_id: str) -> AdvanceOut:
    service = _service()
    if service.db.get_session(session_id) is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "SESSION_NOT_FOUND", "message": f"会话 {session_id} 不存在"},
        )
    if service.db.get_run(session_id, run_id) is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "RUN_NOT_FOUND", "message": f"Run {run_id} 不存在"},
        )
    # advance 会 asyncio.ensure_future 启动 verifier：必须在事件循环线程执行，
    # 放进 to_thread 会抛 "There is no current event loop in thread"。
    record = service.advance(session_id, run_id)
    return AdvanceOut(**record)
