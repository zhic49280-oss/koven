"""P3-02 验收：三协议流式、tool_call 分片拼接、错误归一化、退避/降级与 llm_requests。

全部网络用 ``httpx.MockTransport`` 模拟 SSE（不装新依赖、不连真实 API）；
所有 sqlite 落在仓库内 ``.tmp/llm-gateway-home``。
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from dev_swarm.api import providers as providers_api
from dev_swarm.api.app import create_app
from dev_swarm.core.db import SwarmDB
from dev_swarm.providers.errors import LLMError, LLMErrorCode, classify
from dev_swarm.providers.gateway import LLMGateway
from dev_swarm.providers.store import ProviderStore
from dev_swarm.providers.types import NormalizedChunk, ProviderConfig, merge_tool_calls
from dev_swarm.providers.vault import MemoryVault

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_HOME = REPO_ROOT / ".tmp" / "llm-gateway-home"
SESSION = "sess-p3-02"


def sse_frame(payload: dict[str, Any]) -> str:
    return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"


def sse_body(events: list[dict[str, Any]]) -> bytes:
    return "".join(sse_frame(event) for event in events).encode("utf-8")


class Recorder:
    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self.requests: list[dict[str, Any]] = []
        self.responses = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = request.content.decode("utf-8") if request.content else ""
        self.requests.append({"url": str(request.url), "body": body, "headers": dict(request.headers)})
        return self.responses(request)


def make_client(handler: Callable[[httpx.Request], httpx.Response]) -> tuple[httpx.AsyncClient, Recorder]:
    recorder = Recorder(handler)
    return httpx.AsyncClient(transport=httpx.MockTransport(recorder)), recorder


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch):
    shutil.rmtree(TMP_HOME, ignore_errors=True)
    TMP_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(TMP_HOME))
    database = SwarmDB(TMP_HOME / "db" / "swarm.db")
    yield database
    database.close()
    shutil.rmtree(TMP_HOME, ignore_errors=True)


def provider(provider_id: str = "openai-main", kind: str = "openai", **extra: Any) -> ProviderConfig:
    payload = {
        "id": provider_id,
        "type": kind,
        "base_url": "https://fake.local/v1",
        "default_model": extra.pop("model", "gpt-test"),
        "models": ["gpt-test"],
        "timeout_s": 5.0,
        "input_rate": 1.0,
        "output_rate": 2.0,
    }
    payload.update(extra)
    return ProviderConfig.from_dict(payload)


async def collect(gateway: LLMGateway, **kwargs: Any) -> list[NormalizedChunk]:
    chunks: list[NormalizedChunk] = []
    async for chunk in gateway.stream_chat(
        [{"role": "user", "content": "hi"}],
        [{"type": "function", "function": {"name": "write_file", "parameters": {"type": "object"}}}],
        session_id=SESSION,
        **kwargs,
    ):
        chunks.append(chunk)
    return chunks


OPENAI_TOOL_EVENTS = [
    {"choices": [{"delta": {"role": "assistant", "tool_calls": [
        {"index": 0, "id": "call_1", "type": "function",
         "function": {"name": "write_file", "arguments": "{\"path\": \"a.py\","}}]}}]},
    {"choices": [{"delta": {"tool_calls": [
        {"index": 0, "function": {"arguments": " \"content\": \"print(1)\"}"}}]}}]},
    {"choices": [{"delta": {}, "finish_reason": "tool_calls"}],
     "usage": {"prompt_tokens": 21, "completion_tokens": 7,
               "prompt_tokens_details": {"cached_tokens": 12}}},
]


async def test_openai_tool_call_fragments_merge_into_valid_json(db: SwarmDB) -> None:
    client, _ = make_client(lambda request: httpx.Response(200, content=sse_body(OPENAI_TOOL_EVENTS)))
    gateway = LLMGateway([provider()], http_client=client, recorder=db.add_llm_request)
    chunks = await collect(gateway)
    calls = merge_tool_calls(chunks)
    assert len(calls) == 1
    assert calls[0].name == "write_file"
    assert calls[0].parsed == {"path": "a.py", "content": "print(1)"}
    assert chunks[-1].kind == "done"
    await gateway.aclose()


ANTHROPIC_EVENTS = [
    {"type": "message_start", "message": {"usage": {
        "input_tokens": 30, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 50}}},
    {"type": "content_block_start", "index": 0,
     "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 0,
     "delta": {"type": "text_delta", "text": "let me "}},
    {"type": "content_block_start", "index": 1,
     "content_block": {"type": "tool_use", "id": "toolu_1", "name": "run_command", "input": {}}},
    {"type": "content_block_delta", "index": 1,
     "delta": {"type": "input_json_delta", "partial_json": "{\"cmd\":"}},
    {"type": "content_block_delta", "index": 1,
     "delta": {"type": "input_json_delta", "partial_json": " \"pytest\"}"}},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use"},
     "usage": {"output_tokens": 9}},
]


async def test_anthropic_input_json_delta_concatenates(db: SwarmDB) -> None:
    client, _ = make_client(lambda request: httpx.Response(200, content=sse_body(ANTHROPIC_EVENTS)))
    gateway = LLMGateway([provider("claude", "anthropic")], http_client=client, recorder=db.add_llm_request)
    chunks = await collect(gateway, provider_id="claude")
    calls = merge_tool_calls(chunks)
    assert calls[0].name == "run_command"
    assert calls[0].parsed == {"cmd": "pytest"}
    usage = [chunk.usage for chunk in chunks if chunk.kind == "usage"][0]
    assert usage.prompt_tokens == 80
    assert usage.cached_tokens == 50
    assert usage.completion_tokens == 9
    await gateway.aclose()


GEMINI_EVENTS = [
    {"candidates": [{"content": {"parts": [{"text": "hello "}]}}]},
    {"candidates": [{"content": {"parts": [{"text": "world"},
        {"functionCall": {"name": "read_file", "args": {"path": "README.md"}}}]},
        "finishReason": "STOP"}],
     "usageMetadata": {"promptTokenCount": 40, "candidatesTokenCount": 6,
                       "cachedContentTokenCount": 25}},
]


async def test_gemini_sse_text_and_function_call(db: SwarmDB) -> None:
    client, recorder = make_client(lambda request: httpx.Response(200, content=sse_body(GEMINI_EVENTS)))
    gateway = LLMGateway([provider("gem", "gemini")], http_client=client, recorder=db.add_llm_request)
    chunks = await collect(gateway, provider_id="gem")
    text = "".join(chunk.text for chunk in chunks if chunk.kind == "text")
    assert text == "hello world"
    calls = merge_tool_calls(chunks)
    assert calls[0].parsed == {"path": "README.md"}
    usage = [chunk.usage for chunk in chunks if chunk.kind == "usage"][0]
    assert (usage.prompt_tokens, usage.completion_tokens, usage.cached_tokens) == (40, 6, 25)
    assert "streamGenerateContent?alt=sse" in recorder.requests[0]["url"]
    await gateway.aclose()


def sequence_handler(responses: list[httpx.Response]):
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        return queue.pop(0) if queue else httpx.Response(500, content=b"exhausted")
    return handler


OPENAI_TEXT_EVENTS = [
    {"choices": [{"delta": {"content": "pong"}}]},
    {"choices": [{"delta": {}, "finish_reason": "stop"}],
     "usage": {"prompt_tokens": 5, "completion_tokens": 1,
               "prompt_tokens_details": {"cached_tokens": 2}}},
]


async def test_429_backoff_then_success_records_two_rows(db: SwarmDB) -> None:
    handler = sequence_handler([
        httpx.Response(429, json={"error": {"message": "slow down"}}),
        httpx.Response(200, content=sse_body(OPENAI_TEXT_EVENTS)),
    ])
    delays: list[float] = []
    async def fake_sleep(delay: float) -> None:
        delays.append(delay)
        await asyncio.sleep(0)
    client, _ = make_client(handler)
    gateway = LLMGateway([provider()], http_client=client, recorder=db.add_llm_request, sleep=fake_sleep)
    chunks = await collect(gateway)
    assert "".join(chunk.text for chunk in chunks if chunk.kind == "text") == "pong"
    assert len(delays) == 1 and delays[0] == pytest.approx(0.5, rel=0.2)
    rows = db.list_llm_requests(SESSION)
    assert len(rows) == 2
    assert [row["error_code"] for row in rows] == ["RATE_LIMITED", ""]
    assert [row["attempt_no"] for row in rows] == [1, 2]
    await gateway.aclose()



async def test_transport_error_resets_pool_before_retry(db: SwarmDB) -> None:
    """传输层错误后必须换新连接：否则退避重试一直打在同一条死 keep-alive 上。

    实测（P5-02 真实闭环）：worker 连续 3 次各 ~100ms 全败，
    卡被标 NETWORK_TIMEOUT；根因是连接池复用了对端已关闭的连接。
    """
    state = {"calls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["calls"] += 1
        if state["calls"] == 1:
            raise httpx.LocalProtocolError("stale keep-alive")
        return httpx.Response(200, content=sse_body(OPENAI_TEXT_EVENTS))

    created: list[httpx.AsyncClient] = []

    def factory() -> httpx.AsyncClient:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        created.append(client)
        return client

    async def fake_sleep(delay: float) -> None:
        await asyncio.sleep(0)

    gateway = LLMGateway(
        [provider()],
        http_client_factory=factory,
        recorder=db.add_llm_request,
        sleep=fake_sleep,
    )
    chunks = await collect(gateway)
    assert "".join(c.text for c in chunks if c.kind == "text") == "pong"
    assert len(created) == 2, "传输层错误后应重建客户端（连接池换新）"
    rows = db.list_llm_requests(SESSION)
    assert [row["error_code"] for row in rows] == ["NETWORK_TIMEOUT", ""]
    await gateway.aclose()

async def test_5xx_exhaustion_falls_back_and_emits_event(db: SwarmDB) -> None:
    handler = sequence_handler([httpx.Response(503, json={"error": "down"}) for _ in range(3)]
                               + [httpx.Response(200, content=sse_body(OPENAI_TEXT_EVENTS))])
    events: list[tuple[str, dict[str, Any]]] = []
    async def fake_sleep(delay: float) -> None:
        await asyncio.sleep(0)
    primary = provider(fallback_provider_id="backup", fallback_model="backup-model")
    backup = provider("backup", model="backup-model")
    client, _ = make_client(handler)
    gateway = LLMGateway([primary, backup], http_client=client,
                         recorder=db.add_llm_request, sleep=fake_sleep,
                         emit=lambda kind, payload: events.append((kind, payload)))
    chunks = await collect(gateway)
    assert chunks[-1].kind == "done"
    assert [name for name, _ in events] == ["llm.fallback.used"]
    assert events[0][1]["to_provider"] == "backup"
    rows = db.list_llm_requests(SESSION)
    assert len(rows) == 4
    assert [row["error_code"] for row in rows] == ["UPSTREAM_5XX"] * 3 + [""]
    assert [row["provider"] for row in rows] == ["openai-main"] * 3 + ["backup"]
    await gateway.aclose()


async def test_429_with_single_attempt_switches_fallback_two_rows(db: SwarmDB) -> None:
    handler = sequence_handler([
        httpx.Response(429, json={"error": {"message": "quota"}}),
        httpx.Response(200, content=sse_body(OPENAI_TEXT_EVENTS)),
    ])
    async def fake_sleep(delay: float) -> None:
        await asyncio.sleep(0)
    primary = provider(fallback_provider_id="backup", fallback_model="backup-model")
    backup = provider("backup", model="backup-model")
    client, _ = make_client(handler)
    gateway = LLMGateway([primary, backup], http_client=client, recorder=db.add_llm_request,
                         sleep=fake_sleep, max_attempts=1)
    await collect(gateway)
    rows = db.list_llm_requests(SESSION)
    assert len(rows) == 2
    assert rows[0]["provider"] == "openai-main"
    assert rows[0]["error_code"] == "RATE_LIMITED"
    assert rows[0]["attempt_no"] == 1
    assert rows[1]["provider"] == "backup"
    assert rows[1]["error_code"] == ""
    await gateway.aclose()


async def test_context_window_400_is_classified_and_not_retried(db: SwarmDB) -> None:
    handler = sequence_handler([httpx.Response(400, json={
        "error": {"code": "context_length_exceeded",
                  "message": "This model maximum context length is 8192 tokens"}})])
    client, _ = make_client(handler)
    gateway = LLMGateway([provider()], http_client=client, recorder=db.add_llm_request)
    with pytest.raises(LLMError) as caught:
        await collect(gateway)
    assert caught.value.code is LLMErrorCode.CONTEXT_WINDOW_EXCEEDED
    rows = db.list_llm_requests(SESSION)
    assert len(rows) == 1
    assert rows[0]["attempt_no"] == 1
    await gateway.aclose()


async def test_auth_failure_is_not_retried_single_row(db: SwarmDB) -> None:
    handler = sequence_handler([httpx.Response(401, json={"error": "bad key"})])
    client, _ = make_client(handler)
    gateway = LLMGateway([provider()], http_client=client, recorder=db.add_llm_request)
    with pytest.raises(LLMError) as caught:
        await collect(gateway)
    assert caught.value.code is LLMErrorCode.AUTH_FAILED
    assert caught.value.status_code == 401
    rows = db.list_llm_requests(SESSION)
    assert len(rows) == 1
    assert rows[0]["error_code"] == "AUTH_FAILED"
    assert rows[0]["attempt_no"] == 1
    await gateway.aclose()


async def test_cached_tokens_and_cost_are_persisted(db: SwarmDB) -> None:
    client, _ = make_client(lambda request: httpx.Response(200, content=sse_body(OPENAI_TEXT_EVENTS)))
    billed: list[dict[str, Any]] = []
    gateway = LLMGateway([provider()], http_client=client, recorder=db.add_llm_request,
                         cost_sink=lambda **row: billed.append(row))
    await collect(gateway)
    rows = db.list_llm_requests(SESSION)
    assert rows[0]["cached_tokens"] == 2
    assert rows[0]["prompt_tokens"] == 5
    assert rows[0]["purpose"] == "chat"
    assert billed and billed[0]["cost_usd"] > 0
    await gateway.aclose()


@pytest.mark.parametrize("status,body,expected", [
    (429, "", LLMErrorCode.RATE_LIMITED),
    (401, "", LLMErrorCode.AUTH_FAILED),
    (403, "", LLMErrorCode.AUTH_FAILED),
    (404, "", LLMErrorCode.MODEL_NOT_FOUND),
    (400, "context_length_exceeded: too long", LLMErrorCode.CONTEXT_WINDOW_EXCEEDED),
    (400, "some unrelated validation error", LLMErrorCode.UNKNOWN),
    (502, "", LLMErrorCode.UPSTREAM_5XX),
    (None, "", LLMErrorCode.UNKNOWN),
])
def test_classify_matrix(status, body, expected) -> None:
    assert classify(status, body) is expected


def test_classify_timeout_and_malformed_stream() -> None:
    assert classify(None, None, asyncio.TimeoutError()) is LLMErrorCode.NETWORK_TIMEOUT
    assert classify(None, None, httpx.ReadTimeout("slow")) is LLMErrorCode.NETWORK_TIMEOUT
    assert classify(None, None, json.JSONDecodeError("bad", "{", 0)) is LLMErrorCode.MALFORMED_STREAM


async def test_malformed_sse_frame_is_reported_as_malformed_stream(db: SwarmDB) -> None:
    client, _ = make_client(lambda request: httpx.Response(200, content=b"data: not-json\n\n"))
    gateway = LLMGateway([provider()], http_client=client, recorder=db.add_llm_request)
    with pytest.raises(LLMError) as caught:
        await collect(gateway)
    assert caught.value.code is LLMErrorCode.MALFORMED_STREAM
    await gateway.aclose()


TOKEN = "p302" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def api_env(monkeypatch: pytest.MonkeyPatch):
    from dev_swarm.runtime import handshake
    shutil.rmtree(TMP_HOME, ignore_errors=True)
    TMP_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(TMP_HOME))
    handshake.set_handshake_token(TOKEN)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, content=sse_body(OPENAI_TEXT_EVENTS))

    store = ProviderStore(vault=MemoryVault())
    store.create({"id": "p1", "name": "P1", "type": "openai",
                  "base_url": "https://fake.local/v1", "default_model": "gpt-test"}, "sk-test")
    monkeypatch.setattr(providers_api, "_store", lambda: store)
    monkeypatch.setattr(providers_api, "_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(handler)))
    client = TestClient(create_app())
    yield client, store, calls
    client.close()
    handshake.clear_handshake_token()
    shutil.rmtree(TMP_HOME, ignore_errors=True)


def test_providers_crud_masks_key(api_env) -> None:
    client, store, _ = api_env
    listed = client.get("/api/v1/providers", headers=AUTH)
    assert listed.status_code == 200
    record = listed.json()[0]
    assert record["id"] == "p1" and record["has_key"] is True
    assert "api_key" not in record
    created = client.post("/api/v1/providers", headers=AUTH, json={
        "id": "p2", "name": "P2", "type": "anthropic",
        "base_url": "https://fake.local", "default_model": "claude-test", "api_key": "sk-2"})
    assert created.status_code == 201, created.text
    updated = client.put("/api/v1/providers/p2", headers=AUTH, json={
        "name": "P2b", "type": "anthropic", "base_url": "https://fake.local",
        "default_model": "claude-test"})
    assert updated.status_code == 200 and updated.json()["name"] == "P2b"
    deleted = client.delete("/api/v1/providers/p2", headers=AUTH)
    assert deleted.status_code == 200 and deleted.json()["deleted"] is True


def test_provider_test_endpoint_returns_real_latency(api_env) -> None:
    client, _, calls = api_env
    response = client.post("/api/v1/providers/p1/test", headers=AUTH)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ok"] is True and payload["status_code"] == 200
    assert payload["model"] == "gpt-test"
    assert isinstance(payload["latency_ms"], int) and payload["latency_ms"] >= 0
    assert calls and "/chat/completions" in calls[0]


def test_provider_test_endpoint_reports_real_http_error(api_env, monkeypatch) -> None:
    client, _, _ = api_env
    monkeypatch.setattr(providers_api, "_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(401, json={"error": "invalid key"}))))
    response = client.post("/api/v1/providers/p1/test", headers=AUTH)
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is False
    assert payload["status_code"] == 401
    assert payload["error_code"] == "AUTH_FAILED"
