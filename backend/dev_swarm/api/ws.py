"""WebSocket 实时事件端点（P1-04）。

连接流程（03 §4.3 / 05 P1-04）：

1. 校验查询参数 ``ticket`` + ``session_id``：缺失/未知/已用/过期 → ``4401``，
   票据不属于该 session → ``4403``；**绝不静默放行**。
2. 票据消费成功后才 ``accept()``。
3. 带 ``since_seq`` 且仍在 2000 条环形窗口内 → 先补推增量；超窗 → 先发
   ``{"type": "sync.snapshot_required"}``，前端收到后调用
   ``GET /api/v1/sessions/{id}/snapshot`` 全量校准。
4. 之后持续推送 :class:`~dev_swarm.schemas.WsEventEnvelope`（``model_dump``
   后的 JSON）。``llm.delta`` 同样只走这条内存通道，不落 SQLite。
"""

from __future__ import annotations

import asyncio
import contextlib

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from dev_swarm.api import auth as auth_module
from dev_swarm.runtime import event_bus as event_bus_module
from dev_swarm.schemas import WsEventEnvelope

#: 票据缺失/未知/已消费/过期（应用自定义关闭码，4000-4999 私有区间）。
#: 注意：ASGI 在 ``accept()`` 之前 close 时，uvicorn 会把握手拒绝映射成 HTTP 403
#: （05 P1-04 的验收写作 “4001/403”）；TestClient 仍能观察到这里的 4401/4403。
WS_CLOSE_TICKET_INVALID = 4401
#: 票据存在但不属于该 session_id。
WS_CLOSE_TICKET_SESSION_MISMATCH = 4403

router = APIRouter(tags=["ws"])


def _consume_ticket(ticket: str | None, session_id: str | None) -> int | None:
    """返回 ``None`` 表示通过；否则返回应使用的 WebSocket 关闭码。"""
    if not ticket or not session_id:
        return WS_CLOSE_TICKET_INVALID
    result = auth_module.TICKET_STORE.consume(ticket, session_id)
    if result is auth_module.TicketConsumeResult.OK:
        return None
    if result is auth_module.TicketConsumeResult.SESSION_MISMATCH:
        return WS_CLOSE_TICKET_SESSION_MISMATCH
    return WS_CLOSE_TICKET_INVALID


async def _send_item(websocket: WebSocket, item: WsEventEnvelope | dict[str, str]) -> None:
    if isinstance(item, WsEventEnvelope):
        await websocket.send_json(item.model_dump(mode="json"))
    else:
        await websocket.send_json(item)


async def _pump_events(websocket: WebSocket, since_seq: int | None) -> None:
    """把订阅流写到 socket，直到客户端断开或发送失败。"""
    async for item in event_bus_module.EVENT_BUS.subscribe(since_seq):
        await _send_item(websocket, item)


async def _watch_disconnect(websocket: WebSocket) -> None:
    """读取客户端帧只为感知 ``websocket.disconnect``（客户端内容一律忽略）。"""
    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
    except (WebSocketDisconnect, RuntimeError):
        return


@router.websocket("/ws/events")
async def ws_events(
    websocket: WebSocket,
    ticket: str | None = None,
    session_id: str | None = None,
    since_seq: int | None = None,
) -> None:
    close_code = _consume_ticket(ticket, session_id)
    if close_code is not None:
        await websocket.close(code=close_code)
        return

    await websocket.accept()

    pump = asyncio.create_task(_pump_events(websocket, since_seq), name="ws-events-pump")
    watcher = asyncio.create_task(_watch_disconnect(websocket), name="ws-events-watch")
    try:
        done, pending = await asyncio.wait({pump, watcher}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            # 发送失败（客户端已断）不该冒泡成 500；取消由 finally 统一收敛。
            with contextlib.suppress(WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
                task.result()
    finally:
        for task in (pump, watcher):
            if not task.done():
                task.cancel()
        await asyncio.gather(pump, watcher, return_exceptions=True)
