"""B-B1：LLM 调用的成本/重试/降级策略（假供应商，不联网）。

三类错误各一组断言：

1. **可重试**：429 / 5xx / 超时 → 指数退避 + jitter，最多 3 次；4xx 不重试。
2. **上下文超限**：``CONTEXT_WINDOW_EXCEEDED`` → 强制压缩后重发**一次**；
   再超窗即失败，不会无限压缩/重试。
3. **工具调用格式错误**：参数非法 JSON → 回灌纠错，最多 2 次；仍失败则
   worker 终态 ``MALFORMED_TOOL_CALL``。

另外断言成功/失败调用都把 token 用量与耗时写进 ``llm_requests``。
"""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

import httpx
import pytest

from dev_swarm.core.db import SwarmDB
from dev_swarm.providers.errors import LLMError, LLMErrorCode
from dev_swarm.providers.gateway import LLMGateway
from dev_swarm.providers.types import NormalizedChunk, ProviderConfig, TokenUsage
from dev_swarm.runtime.interfaces import WorkerTaskSpec
from dev_swarm.runtime.worker_loop import (
    MAX_TOOL_CALL_CORRECTIONS,
    LocalWorkerLoop,
    WorkerBudget,
)

SESSION = "sess-bb1"


# ---------------------------------------------------------------------------
# 夹具 / 假供应商
# ---------------------------------------------------------------------------


@pytest.fixture()
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SwarmDB]:
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(home))
    (tmp_path / "repo").mkdir(exist_ok=True)
    database = SwarmDB(tmp_path / "db" / "swarm.db")
    project = database.create_project(name="bb1", root_path=str(tmp_path / "repo"))
    database.create_session(project_id=str(project["id"]), title="bb1", session_id=SESSION)
    try:
        yield database
    finally:
        database.close()


def _sse(events: list[dict[str, Any]]) -> bytes:
    return "".join("data: " + json.dumps(event, ensure_ascii=False) + "\n\n" for event in events).encode()


TEXT_EVENTS = [
    {"choices": [{"delta": {"content": "pong"}}]},
    {"choices": [{"delta": {}, "finish_reason": "stop"}],
     "usage": {"prompt_tokens": 11, "completion_tokens": 3,
               "prompt_tokens_details": {"cached_tokens": 4}}},
]
TEXT_BODY = _sse(TEXT_EVENTS)


def _provider(**extra: Any) -> ProviderConfig:
    payload = {
        "id": "fake-openai",
        "type": "openai",
        "base_url": "https://fake.local/v1",
        "default_model": "fake-model",
        "models": ["fake-model"],
        "timeout_s": 5.0,
    }
    payload.update(extra)
    return ProviderConfig.from_dict(payload)


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    calls: list[httpx.Request] = []

    def wrapper(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    return httpx.AsyncClient(transport=httpx.MockTransport(wrapper)), calls


def _sequence(responses: list[httpx.Response]) -> Callable[[httpx.Request], httpx.Response]:
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        return queue.pop(0) if queue else httpx.Response(500, json={"error": "exhausted"})

    return handler


async def _collect(gateway: LLMGateway, **kwargs: Any) -> list[NormalizedChunk]:
    chunks: list[NormalizedChunk] = []
    async for chunk in gateway.stream_chat(
        [{"role": "user", "content": "hi"}],
        None,
        session_id=SESSION,
        **kwargs,
    ):
        chunks.append(chunk)
    return chunks


def _no_sleep(delays: list[float]) -> Callable[[float], Any]:
    async def fake_sleep(delay: float) -> None:
        delays.append(delay)
        await asyncio.sleep(0)

    return fake_sleep


# ---------------------------------------------------------------------------
# 1. 429 / 5xx / 4xx：重试次数与 jitter
# ---------------------------------------------------------------------------


async def test_429_is_retried_with_jitter_and_bounded_to_three(db: SwarmDB) -> None:
    delays: list[float] = []
    client, calls = _client(_sequence([httpx.Response(429, json={"error": {"message": "slow"}}) for _ in range(5)]))
    gateway = LLMGateway([_provider()], http_client=client, recorder=db.add_llm_request,
                         sleep=_no_sleep(delays), backoff_s=(0.2, 0.4, 0.8))
    with pytest.raises(LLMError) as caught:
        await _collect(gateway)
    assert caught.value.code is LLMErrorCode.RATE_LIMITED
    assert len(calls) == 3, "429 最多 3 次尝试，不允许无限重试"
    assert len(delays) == 2
    # 指数底 0.2 / 0.4，±20% jitter；次数不受 jitter 影响。
    assert delays[0] == pytest.approx(0.2, rel=0.2)
    assert delays[1] == pytest.approx(0.4, rel=0.2)
    rows = db.list_llm_requests(SESSION)
    assert [row["error_code"] for row in rows] == ["RATE_LIMITED"] * 3
    assert [int(row["attempt_no"]) for row in rows] == [1, 2, 3]
    await gateway.aclose()


async def test_5xx_recovers_on_second_attempt_and_records_usage(db: SwarmDB) -> None:
    delays: list[float] = []
    client, calls = _client(_sequence([httpx.Response(503, json={"error": "busy"}),
                                       httpx.Response(200, content=TEXT_BODY)]))
    gateway = LLMGateway([_provider()], http_client=client, recorder=db.add_llm_request,
                         sleep=_no_sleep(delays), backoff_s=(0.05,))
    chunks = await _collect(gateway)
    assert "".join(chunk.text for chunk in chunks if chunk.kind == "text") == "pong"
    assert len(calls) == 2 and len(delays) == 1
    assert delays[0] == pytest.approx(0.05, rel=0.2)
    rows = db.list_llm_requests(SESSION)
    assert [row["error_code"] for row in rows] == ["UPSTREAM_5XX", ""]
    # 成本/用量/耗时：成功行必须带真实 usage 与非负延迟。
    success = rows[-1]
    assert (success["prompt_tokens"], success["completion_tokens"], success["cached_tokens"]) == (11, 3, 4)
    assert isinstance(success["latency_ms"], int) and success["latency_ms"] >= 0
    await gateway.aclose()


async def test_4xx_auth_failure_is_not_retried(db: SwarmDB) -> None:
    delays: list[float] = []
    client, calls = _client(_sequence([httpx.Response(401, json={"error": "bad key"})]))
    gateway = LLMGateway([_provider()], http_client=client, recorder=db.add_llm_request,
                         sleep=_no_sleep(delays))
    with pytest.raises(LLMError) as caught:
        await _collect(gateway)
    assert caught.value.code is LLMErrorCode.AUTH_FAILED
    assert len(calls) == 1 and delays == []
    rows = db.list_llm_requests(SESSION)
    assert len(rows) == 1 and rows[0]["error_code"] == "AUTH_FAILED"
    assert isinstance(rows[0]["latency_ms"], int)
    await gateway.aclose()


# ---------------------------------------------------------------------------
# 2. 上下文超限：强制压缩一次后重发
# ---------------------------------------------------------------------------


async def test_context_overflow_compacts_once_then_retries(db: SwarmDB) -> None:
    client, calls = _client(_sequence([
        httpx.Response(400, json={"error": {"code": "context_length_exceeded",
                                            "message": "maximum context length is 8192"}}),
        httpx.Response(200, content=TEXT_BODY),
    ]))
    hook_calls: list[tuple[int, LLMErrorCode]] = []
    sent: list[int] = []

    async def hook(messages: Sequence[Mapping[str, Any]], error: LLMError):
        hook_calls.append((len(messages), error.code))
        sent.append(len(messages))
        return [dict(message) for message in messages]

    gateway = LLMGateway([_provider()], http_client=client, recorder=db.add_llm_request)
    chunks = await _collect(gateway, on_context_overflow=hook)
    assert "".join(c.text for c in chunks if c.kind == "text") == "pong"
    assert len(calls) == 2, "压缩后应只重发一次"
    assert hook_calls == [(1, LLMErrorCode.CONTEXT_WINDOW_EXCEEDED)]
    rows = db.list_llm_requests(SESSION)
    assert [row["error_code"] for row in rows] == ["CONTEXT_WINDOW_EXCEEDED", ""]
    await gateway.aclose()


async def test_context_overflow_after_compaction_fails_without_second_compaction(db: SwarmDB) -> None:
    def overflow() -> httpx.Response:
        return httpx.Response(400, json={"error": {"code": "context_length_exceeded"}})

    client, calls = _client(_sequence([overflow(), overflow()]))
    hook_calls: list[int] = []

    async def hook(messages, error):  # noqa: ARG001
        hook_calls.append(len(messages))
        return messages

    gateway = LLMGateway([_provider()], http_client=client, recorder=db.add_llm_request)
    with pytest.raises(LLMError) as caught:
        await _collect(gateway, on_context_overflow=hook)
    assert caught.value.code is LLMErrorCode.CONTEXT_WINDOW_EXCEEDED
    assert len(calls) == 2 and len(hook_calls) == 1, "压缩最多一次，不做压缩死循环"
    await gateway.aclose()


async def test_worker_forces_compaction_on_overflow_and_retries(db: SwarmDB, tmp_path: Path) -> None:
    """runtime 层把超窗回调接到 ``guard_context(force=True)``，并写 reason='overflow'。"""
    client, calls = _client(_sequence([
        httpx.Response(400, json={"error": {"code": "context_length_exceeded"}}),
        httpx.Response(200, content=TEXT_BODY),
    ]))
    gateway = LLMGateway([_provider()], http_client=client, recorder=db.add_llm_request)
    spec = WorkerTaskSpec(
        session_id=SESSION,
        run_id="run-bb1",
        card_id="card-bb1",
        role="backend",
        goal="verify resilience",
        system_context="system",
        working_directory=str(tmp_path / "repo"),
        max_turns=1,
    )
    loop = LocalWorkerLoop(
        spec,
        gateway,
        worker_id="wk_bb1",
        budget=WorkerBudget(max_turns=1, timeout_seconds=10, context_window=100_000),
        db=db,
    )
    result = await loop.run()
    assert result.status == "succeeded" and result.error_code == ""
    assert len(calls) == 2
    runs = db.list_compaction_runs(SESSION)
    assert len(runs) == 1
    assert runs[0]["reason"] == "overflow"
    assert runs[0]["stage"] == "committed"
    assert loop.outcomes and loop.outcomes[0].reason == "overflow"
    rows = db.list_llm_requests(SESSION)
    assert [row["error_code"] for row in rows] == ["CONTEXT_WINDOW_EXCEEDED", ""]
    await gateway.aclose()


# ---------------------------------------------------------------------------
# 3. 工具调用参数非法 JSON：最多纠错 2 次
# ---------------------------------------------------------------------------


class MalformedToolGateway:
    """假供应商：按脚本返回 tool_call 参数（前 N 次非法 JSON，之后合法/纯文本）。"""

    def __init__(self, script: list[str]) -> None:
        self.script = list(script)
        self.requests: list[list[dict[str, Any]]] = []

    async def stream_chat(self, messages, tools=None, **kwargs):  # noqa: ARG002
        self.requests.append(copy.deepcopy([dict(m) for m in messages]))
        args = self.script.pop(0) if self.script else '{"path": "a.py"}'
        if args == "__text__":
            yield NormalizedChunk(kind="text", text="done")
        else:
            yield NormalizedChunk(
                kind="tool_call_delta",
                tool_call_index=0,
                tool_call_id="call_bad",
                tool_call_name="write_file",
                arguments_delta=args,
            )
        yield NormalizedChunk(kind="usage", usage=TokenUsage(prompt_tokens=7, completion_tokens=2))


def _loop(gateway: Any, tmp_path: Path, max_turns: int = 2) -> LocalWorkerLoop:
    spec = WorkerTaskSpec(
        session_id=SESSION,
        run_id="run-bb1",
        card_id="card-bb1",
        role="backend",
        goal="verify tool-call correction",
        system_context="system",
        working_directory=str(tmp_path / "repo"),
        max_turns=max_turns,
    )
    return LocalWorkerLoop(
        spec,
        gateway,
        worker_id="wk_tool",
        budget=WorkerBudget(max_turns=max_turns, timeout_seconds=10, context_window=100_000),
    )


async def test_malformed_tool_json_is_corrected_then_succeeds(tmp_path: Path) -> None:
    gateway = MalformedToolGateway(['{"path": ', '{"path": "a.py",', "__text__"])
    loop = _loop(gateway, tmp_path)
    result = await loop.run()
    assert result.status == "succeeded"
    assert len(gateway.requests) == 3, "1 次首发 + 2 次纠错"
    assert loop.tool_call_corrections == 2
    # 第 2、3 次请求必须把「参数非法」的纠错指令作为最后一条 user 消息回灌。
    for call in gateway.requests[1:]:
        assert call[-1]["role"] == "user"
        assert "rejected" in str(call[-1]["content"])
        assert "valid JSON object" in str(call[-1]["content"])


async def test_malformed_tool_json_fails_after_two_corrections(tmp_path: Path) -> None:
    gateway = MalformedToolGateway(['{"a": ', '{"b": ', '{"c": '])
    loop = _loop(gateway, tmp_path, max_turns=1)
    result = await loop.run()
    assert result.status == "failed"
    assert result.error_code == "MALFORMED_TOOL_CALL"
    assert len(gateway.requests) == 1 + MAX_TOOL_CALL_CORRECTIONS
    assert loop.tool_call_corrections == MAX_TOOL_CALL_CORRECTIONS
