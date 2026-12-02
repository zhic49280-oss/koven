"""Bearer 鉴权中间件 + 一次性短效 WebSocket ticket（P1-04）。

设计约束（05 P1-04 / 03 §4.3 / 01 §4.7）：

1. 所有 ``/api/v1/*`` 请求（``/api/v1/health`` 除外）必须携带
   ``Authorization: Bearer <token>``，用 :func:`hmac.compare_digest`（封装在
   :mod:`dev_swarm.runtime.handshake`）与进程内握手 token 做常量时间比对；
   未握手（token 为 ``None``）时 fail closed。
2. 浏览器原生 ``WebSocket`` 不能带自定义 Header，因此 HTTP 侧签发一次性
   ticket：``POST /api/v1/auth/ws-ticket`` → ``secrets.token_urlsafe(24)``，
   内存表 ``{ticket: (expires_at, session_id)}``，TTL 30s，连接成功消费即删。
3. ticket 只存内存：**不写盘、不进日志、不进 SQLite**；过期条目惰性清除。
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from enum import Enum

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from dev_swarm.runtime import handshake

#: 所有 REST 路由的版本前缀。
API_PREFIX = "/api/v1"
#: 唯一免鉴权的 API 路径（Electron 主进程用它确认 READY 端口可用）。
HEALTH_PATH = f"{API_PREFIX}/health"
#: WS ticket 有效期（秒），05 P1-04 冻结为 30s。
WS_TICKET_TTL_S = 30.0


class TicketConsumeResult(str, Enum):
    """``TicketStore.consume`` 的结果；只有 ``OK`` 会删除票据。"""

    OK = "ok"
    UNKNOWN = "unknown"  # 不存在或已被消费
    EXPIRED = "expired"
    SESSION_MISMATCH = "session_mismatch"


class TicketStore:
    """一次性 WS ticket 的内存表（生产进程内单例）。

    条目结构严格为 ``{ticket: (expires_at, session_id)}``；过期清理是惰性的：
    每次签发/消费时顺手扫掉过期项，不额外起后台线程。
    """

    def __init__(self, ttl_s: float = WS_TICKET_TTL_S, clock: Callable[[], float] = time.monotonic) -> None:
        if ttl_s <= 0:
            raise ValueError("ttl_s must be positive")
        self._ttl_s = ttl_s
        self._clock = clock
        self._tickets: dict[str, tuple[float, str]] = {}
        self._lock = threading.Lock()

    @property
    def ttl_s(self) -> float:
        return self._ttl_s

    def __len__(self) -> int:
        with self._lock:
            return len(self._tickets)

    def _now(self) -> float:
        return self._clock()

    def _purge_expired(self, now: float) -> None:
        expired = [ticket for ticket, (expires_at, _) in self._tickets.items() if expires_at <= now]
        for ticket in expired:
            del self._tickets[ticket]

    def issue(self, session_id: str, ttl_s: float | None = None) -> str:
        """签发一张绑定到 ``session_id`` 的一次性 ticket。"""
        if not session_id:
            raise ValueError("session_id must be non-empty")
        ttl = self._ttl_s if ttl_s is None else ttl_s
        if ttl <= 0:
            raise ValueError("ttl_s must be positive")
        now = self._now()
        with self._lock:
            self._purge_expired(now)
            ticket = secrets.token_urlsafe(24)
            while ticket in self._tickets:  # pragma: no cover - 2^192 空间，纯防御
                ticket = secrets.token_urlsafe(24)
            self._tickets[ticket] = (now + ttl, session_id)
            return ticket

    def consume(self, ticket: str, session_id: str) -> TicketConsumeResult:
        """校验并消费 ticket；成功时立即从内存表删除。"""
        if not ticket:
            return TicketConsumeResult.UNKNOWN
        now = self._now()
        with self._lock:
            entry = self._tickets.get(ticket)
            if entry is None:
                return TicketConsumeResult.UNKNOWN
            expires_at, bound_session = entry
            if expires_at <= now:
                del self._tickets[ticket]
                return TicketConsumeResult.EXPIRED
            if bound_session != session_id:
                # 不消费：票据仍属于原 session，避免误伤合法客户端。
                return TicketConsumeResult.SESSION_MISMATCH
            del self._tickets[ticket]
            return TicketConsumeResult.OK


#: 生产进程内单例；测试可 monkeypatch ``dev_swarm.api.auth.TICKET_STORE``。
TICKET_STORE = TicketStore()


# ---------------------------------------------------------------------------
# Bearer 中间件（纯 ASGI：不缓存响应体、不干扰 WebSocket scope）
# ---------------------------------------------------------------------------


def _extract_bearer(header_value: str | None) -> str | None:
    if not header_value:
        return None
    scheme, separator, credentials = header_value.partition(" ")
    if not separator or scheme.lower() != "bearer":
        return None
    token = credentials.strip()
    return token or None


def requires_bearer(path: str) -> bool:
    """该 HTTP 路径是否需要 Bearer 鉴权（health 永远豁免）。"""
    normalized = path.rstrip("/") or "/"
    if normalized == HEALTH_PATH:
        return False
    return normalized == API_PREFIX or normalized.startswith(f"{API_PREFIX}/")


def is_authorized_header(header_value: str | None) -> bool:
    """``Authorization`` 头是否为当前进程的有效 Bearer token。"""
    return handshake.token_matches(_extract_bearer(header_value))


class BearerAuthMiddleware:
    """对 ``/api/v1/*`` 强制 Bearer 鉴权的 ASGI 中间件。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and requires_bearer(scope.get("path", "")):
            headers = Headers(scope=scope)
            if not is_authorized_header(headers.get("authorization")):
                response = JSONResponse(
                    status_code=401,
                    content={"detail": "missing or invalid bearer token"},
                    headers={"WWW-Authenticate": "Bearer"},
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


# ---------------------------------------------------------------------------
# REST 路由：签发一次性 WS ticket（自身受 Bearer 中间件保护）
# ---------------------------------------------------------------------------


class WsTicketRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=128)


class WsTicketResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket: str
    session_id: str
    expires_in: int


router = APIRouter(prefix=f"{API_PREFIX}/auth", tags=["auth"])


@router.post("/ws-ticket", response_model=WsTicketResponse)
def create_ws_ticket(payload: WsTicketRequest) -> WsTicketResponse:
    """签发一次性短效 ticket；客户端随后连接 ``/ws/events?ticket=...``。"""
    ticket = TICKET_STORE.issue(payload.session_id)
    return WsTicketResponse(
        ticket=ticket,
        session_id=payload.session_id,
        expires_in=int(WS_TICKET_TTL_S),
    )
