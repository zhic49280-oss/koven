"""OpenAI-compatible streaming adapter (chat/completions SSE)."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator, Mapping, Sequence

import httpx

from ..errors import LLMError
from ..reasoning import ReasoningPlan, plan_reasoning
from ..types import (
    CHUNK_DONE,
    CHUNK_REASONING,
    CHUNK_TEXT,
    CHUNK_TOOL_CALL_DELTA,
    CHUNK_USAGE,
    NormalizedChunk,
    TokenUsage,
)
from ._sse import join_url, open_sse, parse_sse_json

__all__ = ["OpenAICompatAdapter", "DEFAULT_BASE_URL", "normalize_messages"]

DEFAULT_BASE_URL = "https://api.openai.com/v1"

DEFAULT_TIMEOUT_S = 120.0


def _headers(model_cfg: Mapping[str, Any]) -> dict[str, str]:
    api_key = str(model_cfg.get("api_key") or "").strip()
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    extra = model_cfg.get("extra_headers") or {}
    if isinstance(extra, Mapping):
        for key, value in extra.items():
            text = str(value)
            # 占位符只在这里替换：明文 Key 永远不写进 providers.json。
            headers[str(key)] = text.replace("{api_key}", api_key) if "{api_key}" in text else text
    return headers


#: 只有这些键是 OpenAI 兼容端点认识的（``ok`` / ``evidence_id`` 等内部字段必须剥掉，
#: 否则真实端点会 400 ``unknown field``）。
_OPENAI_MESSAGE_KEYS = frozenset({"role", "content", "name", "tool_call_id", "tool_calls"})


def normalize_messages(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """把内部 message 结构收敛成 OpenAI 线上格式。

    AgentRuntime 内部消息比线上格式多两个字段（``ok`` / ``evidence_id``），且
    assistant 的 ``tool_calls`` 是简化结构（``{id,name,arguments}``）。直接透传会
    被真实端点拒绝或让工具调用参数丢失——必须在适配器边界做一次显式转换。
    """

    out: list[dict[str, Any]] = []
    for message in messages:
        role = str(message.get("role") or "user")
        item: dict[str, Any] = {"role": role}
        content = message.get("content")
        item["content"] = "" if content is None else content
        if role == "assistant" and message.get("tool_calls"):
            calls: list[dict[str, Any]] = []
            for index, call in enumerate(message["tool_calls"]):
                if not isinstance(call, Mapping):
                    continue
                function = call.get("function") if isinstance(call.get("function"), Mapping) else None
                name = str((function or {}).get("name") or call.get("name") or "")
                raw_args = (function or {}).get("arguments", call.get("arguments", "{}"))
                if not isinstance(raw_args, str):
                    raw_args = json.dumps(raw_args, ensure_ascii=False)
                calls.append(
                    {
                        "id": str(call.get("id") or f"call_{index}"),
                        "type": "function",
                        "function": {"name": name, "arguments": raw_args or "{}"},
                    }
                )
            if calls:
                item["tool_calls"] = calls
                if not item["content"]:
                    item["content"] = None
        if role == "tool":
            item["tool_call_id"] = str(message.get("tool_call_id") or message.get("call_id") or "")
            name = str(message.get("name") or "")
            if name:
                item["name"] = name
        elif role not in ("assistant",):
            name = str(message.get("name") or "")
            if name:
                item["name"] = name
        out.append({key: value for key, value in item.items() if key in _OPENAI_MESSAGE_KEYS})
    return out


def _normalize_tool(tool: Mapping[str, Any]) -> dict[str, Any]:
    """把任意工具描述统一成 OpenAI 的 ``{"type":"function","function":{...}}``。

    有的调用方（``ToolSpec.to_schema``）只给 name/description/parameters；
    严格实现（小米 MiMo）会直接 400，所以在这里补包装，而不是要求所有调用方改。
    """

    data = dict(tool)
    if data.get("type") == "function" and isinstance(data.get("function"), Mapping):
        return data
    return {
        "type": "function",
        "function": {
            "name": str(data.get("name") or ""),
            "description": str(data.get("description") or ""),
            "parameters": data.get("parameters")
            or {"type": "object", "properties": {}, "additionalProperties": False},
        },
    }


def _payload(
    messages: Sequence[Mapping[str, Any]],
    tools: Sequence[Mapping[str, Any]] | None,
    model_cfg: Mapping[str, Any],
    plan: ReasoningPlan,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": str(model_cfg.get("model") or ""),
        "messages": normalize_messages(messages),
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if tools:
        payload["tools"] = [_normalize_tool(tool) for tool in tools]
    if model_cfg.get("temperature") is not None:
        payload["temperature"] = float(model_cfg["temperature"])
    if model_cfg.get("max_tokens") is not None:
        payload["max_tokens"] = int(model_cfg["max_tokens"])
    # reasoning_effort 只在「端点类型 + 模型族」都对得上时才发：
    # 字段白名单严格的兼容端点会因为 unknown field 直接 400。
    if plan.applied:
        payload["reasoning_effort"] = plan.effort
    return payload


def _reasoning_plan(model_cfg: Mapping[str, Any]) -> ReasoningPlan:
    return plan_reasoning(
        "openai",
        model_cfg.get("reasoning_effort"),
        endpoint=str(model_cfg.get("type") or ""),
        model=str(model_cfg.get("model") or ""),
        max_tokens=model_cfg.get("max_tokens"),
    )


class OpenAICompatAdapter:
    protocol = 'openai'

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def stream_chat(self, messages, tools, model_cfg):
        model = str(model_cfg.get('model') or '')
        url = join_url(str(model_cfg.get('base_url') or DEFAULT_BASE_URL), '/chat/completions')

        plan = _reasoning_plan(model_cfg)
        headers = _headers(model_cfg)
        payload = _payload(messages, tools, model_cfg, plan)
        timeout = float(model_cfg.get('timeout_s') or DEFAULT_TIMEOUT_S)
        usage = TokenUsage()
        finish_reason = ''

        async with open_sse(
            self._client,
            url,
            headers=headers,
            payload=payload,
            timeout=timeout,
            provider='openai',
            model=model,
        ) as frames:

            async for data in frames:
                if not data:
                    continue
                event = parse_sse_json(data, provider="openai", model=model)
                choices = event.get("choices") or []
                if choices:
                    delta = choices[0].get("delta") or {}
                    if delta.get("content"):
                        text = str(delta["content"])
                        yield NormalizedChunk(kind=CHUNK_TEXT, text=text)
                    if delta.get("reasoning_content"):
                        yield NormalizedChunk(kind=CHUNK_REASONING, reasoning=str(delta["reasoning_content"]))
                    for call in delta.get("tool_calls") or []:
                        function = call.get("function") or {}
                        yield NormalizedChunk(
                            kind=CHUNK_TOOL_CALL_DELTA,
                            tool_call_index=int(call.get("index", 0)),
                            tool_call_id=str(call.get("id") or ""),
                            tool_call_name=str(function.get("name") or ""),
                            arguments_delta=str(function.get("arguments") or ""),
                        )
                raw_usage = event.get("usage")
                if raw_usage:
                    details = raw_usage.get("prompt_tokens_details") or {}
                    usage = TokenUsage(
                        prompt_tokens=int(raw_usage.get("prompt_tokens") or 0),
                        completion_tokens=int(raw_usage.get("completion_tokens") or 0),
                        cached_tokens=int(details.get("cached_tokens") or 0),
                    )
                if choices:
                    finish_reason = str(choices[0].get("finish_reason") or finish_reason)
        yield NormalizedChunk(kind=CHUNK_USAGE, usage=usage)
        yield NormalizedChunk(
            kind=CHUNK_DONE,
            finish_reason=finish_reason,
            meta={"reasoning": plan.as_meta()},
        )
