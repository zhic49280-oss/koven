"""P1-04 验收：Bearer 中间件、一次性 30s WS ticket、EventBus 环形缓冲。

覆盖四类拒绝路径（全部必须显式关闭，不得静默放行）：

1. ``/api/v1/*`` 无 Bearer / 错 token / 错 scheme → HTTP 401；health 豁免；
2. 同一 ticket 第二次连接 → 4401/4403；
3. ticket 过期（monkeypatch 时钟越过 TTL）→ 4401，且过期条目被惰性清除；
4. ticket 缺失/伪造 → 4401，ticket 绑定的 session 不匹配 → 4403。

另验证 2000 条环形窗：``since_seq=0`` 超窗 → ``sync.snapshot_required``；
``since_seq=1995`` 在窗内 → 补推 1996..2001；``seq`` 全局单调且不重复。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from dev_swarm.api import auth as auth_module
from dev_swarm.api.app import create_app
from dev_swarm.runtime import event_bus as event_bus_module
from dev_swarm.runtime import handshake

#: 32 字节 hex token，与 server_main 的握手格式一致。
TOKEN = "9f2c" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SESSION = "sess-p1-04"


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch):
    """每个用例独立 token / ticket 表 / 事件总线，避免跨用例串 seq。"""
    handshake.set_handshake_token(TOKEN)
    monkeypatch.setattr(
        auth_module,
        "TICKET_STORE",
        auth_module.TicketStore(ttl_s=auth_module.WS_TICKET_TTL_S),
    )
    monkeypatch.setattr(event_bus_module, "EVENT_BUS", event_bus_module.EventBus())
    with TestClient(create_app()) as test_client:
        yield test_client
    handshake.clear_handshake_token()


def issue_ticket(client: TestClient, session_id: str = SESSION) -> str:
    response = client.post("/api/v1/auth/ws-ticket", json={"session_id": session_id}, headers=AUTH)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["session_id"] == session_id
    assert payload["expires_in"] == 30
    assert len(payload["ticket"]) >= 32  # token_urlsafe(24) -> 32 chars
    return payload["ticket"]


def ws_url(ticket: str, *, session_id: str = SESSION, since_seq: int | None = None) -> str:
    url = f"/ws/events?ticket={ticket}&session_id={session_id}"
    if since_seq is not None:
        url += f"&since_seq={since_seq}"
    return url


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


def test_health_is_public_but_api_requires_bearer(client: TestClient) -> None:
    assert client.get("/api/v1/health").status_code == 200

    missing = client.get("/api/v1/projects")
    assert missing.status_code == 401, missing.text
    assert missing.headers.get("www-authenticate") == "Bearer"
    assert missing.json()["detail"]

    wrong = client.get("/api/v1/projects", headers={"Authorization": "Bearer deadbeef"})
    assert wrong.status_code == 401

    wrong_scheme = client.get("/api/v1/projects", headers={"Authorization": f"Basic {TOKEN}"})
    assert wrong_scheme.status_code == 401

    # projects 路由本身尚未实现，但正确 token 必须穿过中间件（非 401）。
    authorized = client.get("/api/v1/projects", headers=AUTH)
    assert authorized.status_code != 401, authorized.text


def test_ws_ticket_endpoint_requires_bearer(client: TestClient) -> None:
    response = client.post("/api/v1/auth/ws-ticket", json={"session_id": SESSION})
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# 2. ticket 一次性 / 3. 过期 / 4. 缺失、伪造、session 绑定
# ---------------------------------------------------------------------------


def test_ticket_can_only_be_consumed_once(client: TestClient) -> None:
    ticket = issue_ticket(client)
    with client.websocket_connect(ws_url(ticket)) as websocket:
        assert websocket is not None  # 已 accept

    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect(ws_url(ticket)):
            pass
    assert excinfo.value.code in (4401, 4403)


def test_expired_ticket_is_rejected_and_purged(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    ticket = issue_ticket(client)
    store = auth_module.TICKET_STORE
    now = store._clock()
    # 越过 30s TTL：用注入时钟，不 sleep、不依赖真实时间。
    monkeypatch.setattr(store, "_clock", lambda: now + auth_module.WS_TICKET_TTL_S + 1.0)

    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect(ws_url(ticket)):
            pass
    assert excinfo.value.code == 4401
    assert ticket not in store._tickets  # 惰性清除已生效


def test_missing_and_forged_tickets_are_rejected(client: TestClient) -> None:
    for url in (
        f"/ws/events?session_id={SESSION}",
        "/ws/events?ticket=forged-ticket&session_id=" + SESSION,
    ):
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect(url):
                pass
        assert excinfo.value.code == 4401


def test_ticket_is_bound_to_session(client: TestClient) -> None:
    ticket = issue_ticket(client, "session-a")

    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect(ws_url(ticket, session_id="session-b")):
            pass
    assert excinfo.value.code == 4403

    # session 不匹配不消费票据，原 session 仍可正常连接一次。
    with client.websocket_connect(ws_url(ticket, session_id="session-a")):
        pass


# ---------------------------------------------------------------------------
# 环形缓冲：超窗 snapshot、窗内补推、seq 单调不重复
# ---------------------------------------------------------------------------


def test_ring_window_snapshot_and_replay(client: TestClient) -> None:
    publish_many(2001)
    bus = event_bus_module.EVENT_BUS
    assert bus.last_seq == 2001
    assert bus.buffered == 2000
    assert bus.oldest_seq == 2  # seq=1 已被环形缓冲挤出

    # seq=0 已超窗 -> 必须先要求 snapshot，不得假装补推。
    ticket = issue_ticket(client)
    with client.websocket_connect(ws_url(ticket, since_seq=0)) as websocket:
        assert websocket.receive_json() == {"type": "sync.snapshot_required"}

    # seq=1995 仍在窗内 -> 补推 1996..2001（恰好 6 条）。
    ticket = issue_ticket(client)
    with client.websocket_connect(ws_url(ticket, since_seq=1995)) as websocket:
        events = [websocket.receive_json() for _ in range(6)]
    assert [event["seq"] for event in events] == list(range(1996, 2002))
    assert all(event["type"] == "llm.delta" for event in events)
    assert all(event["session_id"] == SESSION for event in events)
    assert {"seq", "ts", "project_id", "session_id", "actor", "type", "payload"} <= set(events[0])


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
