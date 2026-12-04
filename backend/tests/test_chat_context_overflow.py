"""chat 上下文超窗兜底：丢最旧轮次 → 重试一次 → 仍失败给可读错误。

覆盖三件事（对应审计发现的 chat 缺口）：

1. **超窗重试**：``ChatBrain`` 把 ``on_context_overflow`` 接到网关（与 worker
   同一接缝、同一错误码 ``CONTEXT_WINDOW_EXCEEDED``），第二次请求只带最近
   ``CHAT_OVERFLOW_KEEP_TURNS`` 轮；
2. **持续超窗**：网关只压缩一次的上限用完后，向上抛
   :class:`ChatContextOverflowError`，服务层把它写成含「上下文过长」的答复，
   ``ok=false`` / ``blocked=true``，不吞成空回复；
3. **正常轮次**：不触发丢轮，只发一次请求。

第 1/2/3 条用**真网关** + ``httpx.MockTransport``（不联网）；第 2 条另加一条
服务层断言，确认可读文案真的落进 ``chat_turns``。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from dev_swarm.api.swarm_service import (
    CHAT_OVERFLOW_KEEP_TURNS,
    CHAT_OVERFLOW_MESSAGE,
    ChatBrain,
    ChatContextOverflowError,
    SwarmService,
    trim_messages_for_overflow,
)
from dev_swarm.core.db import SwarmDB
from dev_swarm.providers.errors import LLMError, LLMErrorCode
from dev_swarm.providers.gateway import LLMGateway
from dev_swarm.providers.types import NormalizedChunk, ProviderConfig, TokenUsage
from dev_swarm.storage.paths import AppPaths

#: system 段模拟长 AGENTS.md：丢轮时必须原样保留（角色约束不能被静默裁掉）。
SYSTEM = "## 行为约束\n- 用中文回答\n\n## AGENTS.md\n" + ("规则 " * 200)

TEXT_BODY = (
    "data: "
    + json.dumps({"choices": [{"delta": {"content": "pong"}}]}, ensure_ascii=False)
    + "\n\n"
    + "data: "
    + json.dumps(
        {
            "choices": [{"delta": {}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 3},
        },
        ensure_ascii=False,
    )
    + "\n\n"
).encode("utf-8")

OVERFLOW_RESPONSE = httpx.Response(
    400, json={"error": {"code": "context_length_exceeded", "message": "maximum context length is 8192"}}
)


def _provider() -> ProviderConfig:
    return ProviderConfig.from_dict(
        {
            "id": "fake-openai",
            "type": "openai",
            "base_url": "https://fake.local/v1",
            "default_model": "fake-model",
            "models": ["fake-model"],
            "timeout_s": 5.0,
        }
    )


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _capture(responses: list[httpx.Response]) -> tuple[Callable[[httpx.Request], httpx.Response], list[list[dict[str, Any]]]]:
    """按顺序返回响应，并把每次请求里的 ``messages`` 记下来。"""

    bodies: list[list[dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content.decode("utf-8"))["messages"])
        return responses.pop(0) if responses else httpx.Response(500, json={"error": "script exhausted"})

    return handler, bodies


def _history(turns: int, current: str = "最新一问") -> list[dict[str, Any]]:
    """system + ``turns`` 轮问答 + 当前 user 消息（共 ``turns + 1`` 轮）。"""

    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM}]
    for index in range(turns):
        messages.append({"role": "user", "content": f"问{index:02d}"})
        messages.append({"role": "assistant", "content": f"答{index:02d}"})
    messages.append({"role": "user", "content": current})
    return messages


async def _collect(brain: ChatBrain, messages: Sequence[Mapping[str, Any]]) -> list[NormalizedChunk]:
    return [chunk async for chunk in brain.stream([dict(item) for item in messages], [])]


# ---------------------------------------------------------------------------
# 1. 超窗 → 丢最旧轮次 → 重试一次成功
# ---------------------------------------------------------------------------


async def test_chat_brain_trims_oldest_turns_and_retries_once() -> None:
    handler, bodies = _capture([OVERFLOW_RESPONSE, httpx.Response(200, content=TEXT_BODY)])
    gateway = LLMGateway([_provider()], http_client=_client(handler))
    brain = ChatBrain(gateway)

    chunks = await _collect(brain, _history(20))

    assert "".join(chunk.text or "" for chunk in chunks if chunk.kind == "text") == "pong"
    assert len(bodies) == 2, "超窗后应重发且只重发一次"
    assert len(bodies[0]) == 42 and len(bodies[1]) == 12
    assert bodies[1][0]["role"] == "system" and SYSTEM in bodies[1][0]["content"]
    # 保留最近 6 轮：问15..问19 + 当前 user（5 组问答 + 最后一条 user）
    kept = [str(item.get("content") or "") for item in bodies[1]]
    assert bodies[1][1] == {"role": "user", "content": "问15"}
    assert kept[-1] == "最新一问"
    assert all(f"问{index:02d}" not in kept for index in range(15))
    assert all(f"答{index:02d}" not in kept for index in range(15))
    assert brain.overflow_trimmed is True
    assert brain.overflow_error == ""
    await gateway.aclose()


# ---------------------------------------------------------------------------
# 2. 持续超窗 → 可读错误（不吞）；网关只压缩一次
# ---------------------------------------------------------------------------


async def test_chat_brain_persistent_overflow_raises_readable_error() -> None:
    handler, bodies = _capture([OVERFLOW_RESPONSE, OVERFLOW_RESPONSE])
    gateway = LLMGateway([_provider()], http_client=_client(handler))
    brain = ChatBrain(gateway)

    with pytest.raises(ChatContextOverflowError) as caught:
        await _collect(brain, _history(20))

    assert "上下文过长" in str(caught.value)
    assert caught.value.code == LLMErrorCode.CONTEXT_WINDOW_EXCEEDED.value
    assert brain.overflow_error == CHAT_OVERFLOW_MESSAGE
    assert len(bodies) == 2, "持续超窗也最多重发一次，不能形成压缩死循环"
    assert len(bodies[1]) < len(bodies[0]), "重试前必须真的丢掉最旧轮次"
    await gateway.aclose()


# ---------------------------------------------------------------------------
# 2b. 只有一轮（超长 AGENTS.md）：无可丢轮次，仍给可读错误
# ---------------------------------------------------------------------------


async def test_chat_brain_overflow_with_single_turn_has_nothing_to_drop() -> None:
    """只有一轮（超长 AGENTS.md 场景）时无可丢轮次：仍给可读错误，不静默。"""

    handler, bodies = _capture([OVERFLOW_RESPONSE, OVERFLOW_RESPONSE])
    gateway = LLMGateway([_provider()], http_client=_client(handler))
    brain = ChatBrain(gateway)

    with pytest.raises(ChatContextOverflowError):
        await _collect(brain, _history(0))

    assert len(bodies) == 2
    assert len(bodies[0]) == len(bodies[1]) == 2, "单轮时不能也不该丢 system / 当前问题"
    assert brain.overflow_trimmed is False
    await gateway.aclose()


# ---------------------------------------------------------------------------
# 3. 正常轮次不触发丢轮
# ---------------------------------------------------------------------------


async def test_chat_brain_normal_turn_does_not_trim() -> None:
    handler, bodies = _capture([httpx.Response(200, content=TEXT_BODY)])
    gateway = LLMGateway([_provider()], http_client=_client(handler))
    brain = ChatBrain(gateway)

    chunks = await _collect(brain, _history(3))

    assert "".join(chunk.text or "" for chunk in chunks if chunk.kind == "text") == "pong"
    assert len(bodies) == 1
    assert len(bodies[0]) == 1 + 3 * 2 + 1
    assert brain.overflow_trimmed is False and brain.overflow_error == ""
    await gateway.aclose()


# ---------------------------------------------------------------------------
# 4. 丢轮边界：按 user 切，不拆 assistant tool_calls / role=tool
# ---------------------------------------------------------------------------


def test_trim_keeps_tool_pairs_and_system_intact() -> None:
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "旧问"},
        {"role": "assistant", "content": "旧答"},
        {"role": "user", "content": "带工具的追问"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function"}]},
        {"role": "tool", "content": "tool result", "tool_call_id": "c1"},
        {"role": "user", "content": "最新一问"},
    ]

    trimmed = trim_messages_for_overflow(messages, keep_turns=1)

    assert trimmed[0]["role"] == "system" and trimmed[0]["content"] == SYSTEM
    assert trimmed[1:] == [{"role": "user", "content": "最新一问"}]
    assert all(item["role"] != "tool" for item in trimmed), "不能留下没有 assistant 的孤儿 tool 消息"


def test_trim_keeps_at_most_configured_turns() -> None:
    trimmed = trim_messages_for_overflow(_history(20), keep_turns=CHAT_OVERFLOW_KEEP_TURNS)
    body = trimmed[1:]
    assert sum(1 for item in body if item["role"] == "user") == CHAT_OVERFLOW_KEEP_TURNS
    assert body[-1] == {"role": "user", "content": "最新一问"}


# ---------------------------------------------------------------------------
# 5. 服务层：持续超窗写回可读答复（ok=false / blocked=true）
# ---------------------------------------------------------------------------


class _AlwaysOverflowGateway:
    """每次调用都超窗的网关（不实现压缩契约，模拟网关压缩配额已耗尽）。"""

    def __init__(self) -> None:
        self.calls = 0

    def provider(self, provider_id: str = "") -> Any:  # pragma: no cover - 协议占位
        return SimpleNamespace(id=provider_id or "fake", type="openai")

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],  # noqa: ARG002 - 协议参数
        tools: Sequence[Mapping[str, Any]] | None = None,  # noqa: ARG002
        **kwargs: Any,
    ) -> AsyncIterator[NormalizedChunk]:
        self.calls += 1
        if False:  # pragma: no cover - 让函数成为 async generator
            yield NormalizedChunk(kind="done")
        raise LLMError(LLMErrorCode.CONTEXT_WINDOW_EXCEEDED, "maximum context length is 8192")

    async def aclose(self) -> None:  # pragma: no cover - 组合根关闭路径
        return None


class _TextGateway:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls = 0

    def provider(self, provider_id: str = "") -> Any:  # pragma: no cover - 协议占位
        return SimpleNamespace(id=provider_id or "fake", type="openai")

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],  # noqa: ARG002
        tools: Sequence[Mapping[str, Any]] | None = None,  # noqa: ARG002
        **kwargs: Any,  # noqa: ARG002
    ) -> AsyncIterator[NormalizedChunk]:
        self.calls += 1
        yield NormalizedChunk(kind="text", text=self.text)
        yield NormalizedChunk(kind="usage", usage=TokenUsage(prompt_tokens=10, completion_tokens=5))
        yield NormalizedChunk(kind="done", finish_reason="stop")

    async def aclose(self) -> None:  # pragma: no cover
        return None


@pytest.fixture()
def chat_env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    home = tmp_path / "home"
    home.mkdir()
    workspace = tmp_path / "ws"
    workspace.mkdir()
    paths = AppPaths(str(home))
    db = SwarmDB(paths.db_path)
    project = db.create_project(
        name="chat-overflow",
        root_path=str(workspace),
        vcs_type="plain",
        default_dod_commands=[],
    )
    session = db.create_session(
        project_id=str(project["id"]),
        title="chat-overflow",
        workspace_mode="plain",
        workspace_path=str(workspace),
        worktree_path=str(workspace),
    )
    try:
        yield SimpleNamespace(
            paths=paths,
            db=db,
            workspace=workspace,
            session=db.get_session(str(session["id"])) or {},
        )
    finally:
        db.close()


async def test_service_returns_readable_error_when_overflow_persists(chat_env: SimpleNamespace) -> None:
    session_id = str(chat_env.session["id"])
    chat_env.db.add_chat_turn(session_id=session_id, role="user", content="旧问")
    chat_env.db.add_chat_turn(session_id=session_id, role="architect", content="旧答")
    gateway = _AlwaysOverflowGateway()
    service = SwarmService(chat_env.paths, db=chat_env.db, gateway=gateway)

    body = await service.run_turn(session_id, "这一问很长")

    assert body["mode"] == "chat"
    assert body["ok"] is False and body["blocked"] is True
    assert "上下文过长" in body["final_text"]
    assert gateway.calls == 1  # fake 不实现压缩；「只重试一次」真网关断言在上面的用例里
    turns = chat_env.db.list_turns(session_id, limit=50)
    assert turns[-1]["role"] == "architect"
    assert "上下文过长" in str(turns[-1]["content"])


async def test_service_normal_chat_turn_is_untouched(chat_env: SimpleNamespace) -> None:
    session_id = str(chat_env.session["id"])
    gateway = _TextGateway("正常回答")
    service = SwarmService(chat_env.paths, db=chat_env.db, gateway=gateway)

    body = await service.run_turn(session_id, "你好")

    assert body["ok"] is True and body["blocked"] is False
    assert body["final_text"] == "正常回答"
    assert gateway.calls == 1
