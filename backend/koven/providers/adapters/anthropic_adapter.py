"""Anthropic Messages API streaming adapter (/v1/messages SSE)."""

from __future__ import annotations

from typing import Any, AsyncIterator, Mapping, Sequence

import httpx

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

__all__ = ["AnthropicAdapter", "DEFAULT_BASE_URL"]

DEFAULT_BASE_URL = "https://api.anthropic.com"
DEFAULT_VERSION = "2023-06-01"
DEFAULT_TIMEOUT_S = 120.0
DEFAULT_MAX_TOKENS = 4096


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts: list[str] = []
    for item in content or []:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, Mapping) and item.get("type") == "text":
            parts.append(str(item.get("text") or ""))
    return "".join(parts)


def _blocks(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    blocks: list[dict[str, Any]] = []
    for item in content or []:
        if isinstance(item, str):
            blocks.append({"type": "text", "text": item})
        elif isinstance(item, Mapping) and item.get("type") == "text":
            blocks.append({"type": "text", "text": str(item.get("text") or "")})
        elif isinstance(item, Mapping) and item.get("type") == "image_url":
            image = item.get("image_url") or {}
            url = str(image.get("url") if isinstance(image, Mapping) else image)
            if url.startswith("data:") and "," in url:
                header, data = url.split(",", 1)
                mime = header[5:].split(";")[0] or "image/png"
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}})
    return blocks


def _messages(messages: Sequence[Mapping[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    system_parts: list[str] = []
    out: list[dict[str, Any]] = []
    for message in messages:
        role = str(message.get("role") or "user")
        content = message.get("content")
        if role == "system":
            system_parts.append(_text(content))
            continue
        if role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": str(message.get("tool_call_id") or ""),
                "content": _text(content),
            }
            _append(out, "user", [block])
            continue
        blocks: list[dict[str, Any]] = []
        text = _text(content)
        if text:
            blocks.append({"type": "text", "text": text})
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            arguments = function.get("arguments") or "{}"
            try:
                import json
                parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
            except ValueError:
                parsed = {}
            blocks.append({
                "type": "tool_use",
                "id": str(call.get("id") or ""),
                "name": str(function.get("name") or ""),
                "input": parsed if isinstance(parsed, dict) else {},
            })
        if blocks:
            _append(out, "assistant" if role == "assistant" else "user", blocks)
    return "\n\n".join(part for part in system_parts if part), out


def _append(out: list[dict[str, Any]], role: str, blocks: list[dict[str, Any]]) -> None:
    if out and out[-1]["role"] == role:
        out[-1]["content"].extend(blocks)
    else:
        out.append({"role": role, "content": list(blocks)})


def _tools(tools: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for tool in tools or []:
        function = tool.get("function") or tool
        converted.append({
            "name": str(function.get("name") or ""),
            "description": str(function.get("description") or ""),
            "input_schema": dict(function.get("parameters") or {"type": "object", "properties": {}}),
        })
    return converted


def _headers(model_cfg: Mapping[str, Any]) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "x-api-key": str(model_cfg.get("api_key") or ""),
        "anthropic-version": str(model_cfg.get("anthropic_version") or DEFAULT_VERSION),
    }
    extra = model_cfg.get("extra_headers") or {}
    if isinstance(extra, Mapping):
        headers.update({str(k): str(v) for k, v in extra.items()})
    return headers


def _payload(messages, tools, model_cfg, plan: ReasoningPlan) -> dict[str, Any]:
    system, converted = _messages(messages)
    max_tokens = int(model_cfg.get("max_tokens") or DEFAULT_MAX_TOKENS)
    if plan.applied and plan.max_tokens is not None:
        # Anthropic 要求 max_tokens > budget_tokens（严格大于）；不够时按
        # budget + THINKING_ANSWER_RESERVE 抬高，给最终回答留余量。
        max_tokens = int(plan.max_tokens)
    payload: dict[str, Any] = {
        "model": str(model_cfg.get("model") or ""),
        "max_tokens": max_tokens,
        "messages": converted,
        "stream": True,
    }
    if plan.applied:
        payload["thinking"] = {"type": "enabled", "budget_tokens": int(plan.value)}
    if system:
        payload["system"] = system
    if tools:
        payload["tools"] = _tools(tools)
    return payload


def _reasoning_plan(model_cfg: Mapping[str, Any]) -> ReasoningPlan:
    return plan_reasoning(
        "anthropic",
        model_cfg.get("reasoning_effort"),
        model=str(model_cfg.get("model") or ""),
        max_tokens=model_cfg.get("max_tokens") or DEFAULT_MAX_TOKENS,
    )


class AnthropicAdapter:
    protocol = "anthropic"

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def stream_chat(self, messages, tools, model_cfg) -> AsyncIterator[NormalizedChunk]:
        model = str(model_cfg.get("model") or "")
        url = join_url(str(model_cfg.get("base_url") or DEFAULT_BASE_URL), "/v1/messages")
        plan = _reasoning_plan(model_cfg)
        headers = _headers(model_cfg)
        payload = _payload(messages, tools, model_cfg, plan)
        timeout = float(model_cfg.get("timeout_s") or DEFAULT_TIMEOUT_S)
        usage = TokenUsage()
        finish_reason = ""
        async with open_sse(
            self._client, url, headers=headers, payload=payload,
            timeout=timeout, provider="anthropic", model=model,
        ) as frames:
            async for data in frames:
                event = parse_sse_json(data, provider="anthropic", model=model)
                kind = str(event.get("type") or "")
                if kind == "message_start":
                    start = (event.get("message") or {}).get("usage") or {}
                    usage.prompt_tokens = int(start.get("input_tokens") or 0)
                    usage.prompt_tokens += int(start.get("cache_creation_input_tokens") or 0)
                    usage.prompt_tokens += int(start.get("cache_read_input_tokens") or 0)
                    usage.cached_tokens = int(start.get("cache_read_input_tokens") or 0)
                elif kind == "content_block_start":
                    block = event.get("content_block") or {}
                    if block.get("type") == "tool_use":
                        yield NormalizedChunk(
                            kind=CHUNK_TOOL_CALL_DELTA,
                            tool_call_index=int(event.get("index", 0)),
                            tool_call_id=str(block.get("id") or ""),
                            tool_call_name=str(block.get("name") or ""),
                        )
                elif kind == "content_block_delta":
                    delta = event.get("delta") or {}
                    dtype = str(delta.get("type") or "")
                    if dtype == "text_delta" and delta.get("text"):
                        yield NormalizedChunk(kind=CHUNK_TEXT, text=str(delta["text"]))
                    elif dtype == "thinking_delta" and delta.get("thinking"):
                        yield NormalizedChunk(kind=CHUNK_REASONING, reasoning=str(delta["thinking"]))
                    elif dtype == "input_json_delta":
                        yield NormalizedChunk(
                            kind=CHUNK_TOOL_CALL_DELTA,
                            tool_call_index=int(event.get("index", 0)),
                            arguments_delta=str(delta.get("partial_json") or ""),
                        )
                elif kind == "message_delta":
                    usage.completion_tokens = int((event.get("usage") or {}).get("output_tokens") or 0)
                    finish_reason = str((event.get("delta") or {}).get("stop_reason") or finish_reason)
        yield NormalizedChunk(kind=CHUNK_USAGE, usage=usage)
        yield NormalizedChunk(
            kind=CHUNK_DONE,
            finish_reason=finish_reason,
            meta={"reasoning": plan.as_meta()},
        )
