"""P1-04 验收：Bearer 中间件、一次性 30s WS ticket、EventBus 环形缓冲。

覆盖四类拒绝路径（全部必须显式关闭，不得静默放行）：

1. ``/api/v1/*`` 无 Bearer / 错 token / 错 scheme → HTTP 401；health 豁免；
2. 同一 ticket 第二次连接 → 4401/4403；
3. ticket 过期（monkeypatch 时钟越过 TTL）→ 4401，且过期条目被惰性清除；
4. ticket 缺失/伪造 → 4401，ticket 绑定的 session 不匹配 → 4403。

另验证 2000 条环形窗：``since_seq=0`` 超窗 → ``sync.snapshot_required``；
``since_seq=1995`` 在窗内 → 补推 1996..2001；``seq`` 全局单调且不重复。

传输层（B-D14）：**不使用** ``starlette.testclient.TestClient``。它把每个
WS 会话放进独立线程的 portal，退出时依次执行 ``close()`` → ``portal.call(
cs.cancel)`` → ``fut.result()``；高负载下（GIL 争用）取消投递可能抢在
``CancelScope`` 吸收之前落到 asyncio Task 上，于是 task 以 cancelled 结束，
``fut.result()`` 抛 ``concurrent.futures.CancelledError``（Python 3.11 里
``concurrent.futures.TimeoutError`` 与内建 ``TimeoutError`` 同为别名，历史
报错同一处退出栈）。这是测试器跨线程收尾的竞态，不是业务逻辑超时，因此
调大超时无用。

现在的做法：HTTP 走 ``httpx.ASGITransport``（同 ``tests/oauth_support.py``），
WS 用下面的 :class:`AsgiWebSocket` 在**测试自己的事件循环**里直接驱动
ASGI app——只有 asyncio 队列，没有线程、没有 portal、没有隐式超时。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import urllib.parse
from typing import Any, AsyncIterator

import httpx
import pytest
from starlette.websockets import WebSocketDisconnect

from dev_swarm.api import auth as auth_module
from dev_swarm.api.app import create_app
from dev_swarm.runtime import event_bus as event_bus_module
from dev_swarm.runtime import handshake

#: 32 字节 hex token，与 server_main 的握手格式一致。
TOKEN = "9f2c" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SESSION = "sess-p1-04"

#: 单步等待上限。只作为「链路卡死」的快速失败保护：app 与测试在同一
#: 事件循环里，正常收/发是微秒级微任务，这个值不参与同步语义，也不承担
#: 负载余量（调大它不会让任何用例从红变绿）。
STEP_TIMEOUT_S = 10.0

_ASGI = {"version": "3.0", "spec_version": "2.3"}


async def _drain_queue(queue: "asyncio.Queue[dict[str, Any]]") -> dict[str, Any]:
    return await asyncio.wait_for(queue.get(), STEP_TIMEOUT_S)


class AsgiWebSocket:
    """在测试事件循环内直接驱动 FastAPI 的 WebSocket 端点。

    语义与 ``starlette.testclient.WebSocketTestSession`` 对齐：``__aenter__``
    等到 ``websocket.accept`` 才返回；accept 之前收到 ``websocket.close``
    （票据非法）→ 抛 :class:`WebSocketDisconnect`（沿用其 ``code``）。
    """

    def __init__(self, app: Any, path: str, query: str = "") -> None:
        self._app = app
        self._scope: dict[str, Any] = {
            "type": "websocket",
            "asgi": _ASGI,
            "http_version": "1.1",
            "path": path,
            "raw_path": path.encode(),
            "root_path": "",
            "scheme": "ws",
            "query_string": query.encode(),
            "headers": [(b"host", b"testserver")],
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
            "subprotocols": [],
            "state": {},
        }
        self._to_app: "asyncio.Queue[dict[str, Any]]" = asyncio.Queue()
        self._from_app: "asyncio.Queue[dict[str, Any]]" = asyncio.Queue()
        self._task: "asyncio.Task[None] | None" = None
        self.close_code: int | None = None

    # -- ASGI 回调 ---------------------------------------------------------
    async def _receive(self) -> dict[str, Any]:
        return await self._to_app.get()

    async def _send(self, message: dict[str, Any]) -> None:
        # 无界队列：app 的 send 永不阻塞，避免测试侧读得慢时反压 app。
        self._from_app.put_nowait(message)

    async def _next_message(self) -> dict[str, Any]:
        """取一条 app→测试的消息；app 先结束则立刻抛它真实的异常。

        这样 app 内崩溃/自断不会退化成「等 10s 超时」，红点直指业务原因。
        """
        if self._task is None:
            return await _drain_queue(self._from_app)
        getter: "asyncio.Future[dict[str, Any]]" = asyncio.ensure_future(
            self._from_app.get()
        )
        try:
            done, _ = await asyncio.wait(
                {getter, self._task},
                timeout=STEP_TIMEOUT_S,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if getter in done:
                return getter.result()
            if not done:  # pragma: no cover - 卡死时快速失败
                raise AssertionError(
                    f"ASGI app 在 {STEP_TIMEOUT_S}s 内既未发消息也未结束"
                )
        finally:
            if not getter.done():
                getter.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await getter
        # app 已结束且队列里没有更多消息。
        if self._task.cancelled():  # pragma: no cover - 不应发生
            raise AssertionError("ASGI app 协程被取消，未再发送消息")
        exc = self._task.exception()
        if exc is not None:
            raise exc
        raise AssertionError("ASGI app 已自行结束，未再发送消息")

    # -- 生命周期 ---------------------------------------------------------
    async def __aenter__(self) -> "AsgiWebSocket":
        self._to_app.put_nowait({"type": "websocket.connect"})
        self._task = asyncio.create_task(
            self._app(self._scope, self._receive, self._send),
            name="asgi-ws-test-session",
        )
        message = await self._next_message()
        if message["type"] == "websocket.close":
            code = int(message.get("code", 1000))
            self.close_code = code
            await self._finish()
            raise WebSocketDisconnect(code=code, reason=message.get("reason", ""))
        assert message["type"] == "websocket.accept", message
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if self._task is not None and not self._task.done():
            self._to_app.put_nowait({"type": "websocket.disconnect", "code": 1000})
        # 测试体已经红着的时候别再被收尾异常盖住真实原因。
        await self._finish(surface=exc_type is None)
        return False

    async def _finish(self, *, surface: bool = True) -> None:
        """等 app 协程结束；app 自身抛异常时原样上抛（不吞成假绿）。"""
        if self._task is None:
            return
        try:
            await asyncio.wait_for(self._task, STEP_TIMEOUT_S)
        except asyncio.TimeoutError:  # pragma: no cover - 卡死时快速失败
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            raise AssertionError(
                f"ASGI app 未在 {STEP_TIMEOUT_S}s 内结束（websocket 未收尾）"
            ) from None
        except asyncio.CancelledError:  # pragma: no cover - 不应发生
            self._task.cancel()
            raise
        except Exception:
            self._task.exception()  # 已取出，避免 "never retrieved" 噪音
            if surface:
                raise

    # -- 读取 -------------------------------------------------------------
    async def receive_json(self) -> Any:
        message = await self._next_message()
        if message["type"] == "websocket.close":
            code = int(message.get("code", 1000))
            self.close_code = code
            raise WebSocketDisconnect(code=code, reason=message.get("reason", ""))
        assert message["type"] == "websocket.send", message
        return json.loads(message["text"])


class Sidecar:
    """被测 app + 进程内 HTTP 客户端 + WS 工厂。"""

    def __init__(self, app: Any, http: httpx.AsyncClient) -> None:
        self.app = app
        self.http = http

    async def issue_ticket(self, session_id: str = SESSION) -> str:
        response = await self.http.post(
            "/api/v1/auth/ws-ticket", json={"session_id": session_id}, headers=AUTH
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["session_id"] == session_id
        assert payload["expires_in"] == 30
        assert len(payload["ticket"]) >= 32  # token_urlsafe(24) -> 32 chars
        return payload["ticket"]

    def ws(
        self,
        ticket: str,
        *,
        session_id: str = SESSION,
        since_seq: int | None = None,
    ) -> AsgiWebSocket:
        params: dict[str, Any] = {"ticket": ticket, "session_id": session_id}
        if since_seq is not None:
            params["since_seq"] = since_seq
        return AsgiWebSocket(self.app, "/ws/events", urllib.parse.urlencode(params))


@contextlib.asynccontextmanager
async def _lifespan(app: Any) -> AsyncIterator[None]:
    """等价于 ``with TestClient(app)``：真的跑一遍 startup/shutdown。"""
    inbox: "asyncio.Queue[dict[str, Any]]" = asyncio.Queue()
    outbox: "asyncio.Queue[dict[str, Any]]" = asyncio.Queue()
    task = asyncio.create_task(
        app({"type": "lifespan", "asgi": _ASGI, "state": {}}, inbox.get, outbox.put),
        name="asgi-lifespan",
    )
    try:
        inbox.put_nowait({"type": "lifespan.startup"})
        message = await _drain_queue(outbox)
        if message["type"] == "lifespan.startup.failed":
            raise RuntimeError(f"app startup failed: {message.get('message', '')}")
        assert message["type"] == "lifespan.startup.complete", message
        yield
    finally:
        if not task.done():
            inbox.put_nowait({"type": "lifespan.shutdown"})
            with contextlib.suppress(asyncio.TimeoutError):
                message = await _drain_queue(outbox)
                assert message["type"] in (
                    "lifespan.shutdown.complete",
                    "lifespan.shutdown.failed",
                ), message
        # app 已自己结束就直接收（异常原样上抛），不要再等满超时。
        await asyncio.wait_for(task, STEP_TIMEOUT_S)


@pytest.fixture()
async def client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Sidecar]:
    """每个用例独立 token / ticket 表 / 事件总线，避免跨用例串 seq。"""
    handshake.set_handshake_token(TOKEN)
    monkeypatch.setattr(
        auth_module,
        "TICKET_STORE",
        auth_module.TicketStore(ttl_s=auth_module.WS_TICKET_TTL_S),
    )
    monkeypatch.setattr(event_bus_module, "EVENT_BUS", event_bus_module.EventBus())
    app = create_app()
    async with _lifespan(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://sidecar.test",
            timeout=STEP_TIMEOUT_S,
        ) as http:
            yield Sidecar(app, http)
    handshake.clear_handshake_token()


def publish_many(count: int, *, session_id: str = SESSION) -> None:
    bus = event_bus_module.EVENT_BUS
    for index in range(count):
        bus.publish(
            {
                "project_id": "proj-p1-04",
                "session_id": session_id,
                "actor": "system",
                "type": "llm.delta",  # 高频事件只进环形缓冲，不落库
                "payload": {"index": index},
            }
        )


# ---------------------------------------------------------------------------
# 1. Bearer 中间件
# ---------------------------------------------------------------------------


async def test_health_is_public_but_api_requires_bearer(client: Sidecar) -> None:
    assert (await client.http.get("/api/v1/health")).status_code == 200

    missing = await client.http.get("/api/v1/projects")
    assert missing.status_code == 401, missing.text
    assert missing.headers.get("www-authenticate") == "Bearer"
    assert missing.json()["detail"]

    wrong = await client.http.get(
        "/api/v1/projects", headers={"Authorization": "Bearer deadbeef"}
    )
    assert wrong.status_code == 401

    wrong_scheme = await client.http.get(
        "/api/v1/projects", headers={"Authorization": f"Basic {TOKEN}"}
    )
    assert wrong_scheme.status_code == 401

    # projects 路由本身尚未实现，但正确 token 必须穿过中间件（非 401）。
    authorized = await client.http.get("/api/v1/projects", headers=AUTH)
    assert authorized.status_code != 401, authorized.text


async def test_ws_ticket_endpoint_requires_bearer(client: Sidecar) -> None:
    response = await client.http.post(
        "/api/v1/auth/ws-ticket", json={"session_id": SESSION}
    )
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# 2. ticket 一次性 / 3. 过期 / 4. 缺失、伪造、session 绑定
# ---------------------------------------------------------------------------


async def test_ticket_can_only_be_consumed_once(client: Sidecar) -> None:
    ticket = await client.issue_ticket()

    async with client.ws(ticket):
        pass  # 已 accept

    with pytest.raises(WebSocketDisconnect) as excinfo:
        async with client.ws(ticket):
            pass
    assert excinfo.value.code in (4401, 4403)


async def test_expired_ticket_is_rejected_and_purged(
    client: Sidecar, monkeypatch: pytest.MonkeyPatch
) -> None:
    ticket = await client.issue_ticket()
    store = auth_module.TICKET_STORE
    now = store._clock()
    # 越过 30s TTL：用注入时钟，不 sleep、不依赖真实时间。
    monkeypatch.setattr(store, "_clock", lambda: now + auth_module.WS_TICKET_TTL_S + 1.0)

    with pytest.raises(WebSocketDisconnect) as excinfo:
        async with client.ws(ticket):
            pass
    assert excinfo.value.code == 4401
    assert ticket not in store._tickets  # 惰性清除已生效


async def test_missing_and_forged_tickets_are_rejected(client: Sidecar) -> None:
    for ticket, session_id in (
        (None, SESSION),
        ("forged-ticket", SESSION),
    ):
        params: dict[str, Any] = {"session_id": session_id}
        if ticket is not None:
            params["ticket"] = ticket
        session = AsgiWebSocket(
            client.app, "/ws/events", urllib.parse.urlencode(params)
        )
        with pytest.raises(WebSocketDisconnect) as excinfo:
            async with session:
                pass
        assert excinfo.value.code == 4401


async def test_ticket_is_bound_to_session(client: Sidecar) -> None:
    ticket = await client.issue_ticket("session-a")

    with pytest.raises(WebSocketDisconnect) as excinfo:
        async with client.ws(ticket, session_id="session-b"):
            pass
    assert excinfo.value.code == 4403

    # session 不匹配不消费票据，原 session 仍可正常连接一次。
    async with client.ws(ticket, session_id="session-a"):
        pass


# ---------------------------------------------------------------------------
# 环形缓冲：超窗 snapshot、窗内补推、seq 单调不重复
# ---------------------------------------------------------------------------


async def test_ring_window_snapshot_and_replay(client: Sidecar) -> None:
    publish_many(2001)
    bus = event_bus_module.EVENT_BUS
    assert bus.last_seq == 2001
    assert bus.buffered == 2000
    assert bus.oldest_seq == 2  # seq=1 已被环形缓冲挤出

    # seq=0 已超窗 -> 必须先要求 snapshot，不得假装补推。
    ticket = await client.issue_ticket()
    async with client.ws(ticket, since_seq=0) as websocket:
        assert await websocket.receive_json() == {"type": "sync.snapshot_required"}

    # seq=1995 仍在窗内 -> 补推 1996..2001（恰好 6 条）。
    ticket = await client.issue_ticket()
    events: list[dict[str, Any]] = []
    async with client.ws(ticket, since_seq=1995) as websocket:
        events = [await websocket.receive_json() for _ in range(6)]
    assert [event["seq"] for event in events] == list(range(1996, 2002))
    assert all(event["type"] == "llm.delta" for event in events)
    assert all(event["session_id"] == SESSION for event in events)
    assert {"seq", "ts", "project_id", "session_id", "actor", "type", "payload"} <= set(
        events[0]
    )


async def test_live_stream_after_accept(client: Sidecar) -> None:
    """连接建立后新事件必须推送到已接受的 socket（不是只测补推）。"""
    ticket = await client.issue_ticket()
    event: dict[str, Any] | None = None
    async with client.ws(ticket) as websocket:
        publish_many(1)
        event = await websocket.receive_json()
    assert event is not None
    assert event["seq"] == 1
    assert event["type"] == "llm.delta"
    assert event["payload"] == {"index": 0}


def test_event_bus_seq_is_monotonic_and_unique() -> None:
    bus = event_bus_module.EventBus(capacity=50)
    seqs = []
    for index in range(120):
        event = bus.publish(
            {
                "project_id": "proj-p1-04",
                "session_id": SESSION,
                "actor": "system",
                "type": "tool.started",
                "payload": {"index": index},
            }
        )
        seqs.append(event.seq)

    assert seqs == list(range(1, 121))
    assert len(set(seqs)) == 120
    assert bus.buffered == 50
    assert bus.oldest_seq == 71


async def test_subscribe_replays_backlog_then_streams_live() -> None:
    bus = event_bus_module.EventBus()
    bus.publish(
        {
            "project_id": "proj-p1-04",
            "session_id": SESSION,
            "actor": "system",
            "type": "run.updated",
            "payload": {"n": 1},
        }
    )
    stream = bus.subscribe(0)
    first = await anext(stream)
    assert isinstance(first, event_bus_module.WsEventEnvelope)
    assert first.seq == 1

    bus.publish(
        {
            "project_id": "proj-p1-04",
            "session_id": SESSION,
            "actor": "system",
            "type": "run.updated",
            "payload": {"n": 2},
        }
    )
    second = await anext(stream)
    assert isinstance(second, event_bus_module.WsEventEnvelope)
    assert second.seq == 2
    await stream.aclose()
    assert bus.subscriber_count() == 0
