"""OpenAI-compatible streaming adapter (chat/completions SSE)."""

from __future__ import annotations

from typing import Any, AsyncIterator, Mapping, Sequence

import httpx

from ..errors import LLMError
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

__all__ = ["OpenAICompatAdapter", "DEFAULT_BASE_URL"]

DEFAULT_BASE_URL = "https://api.openai.com/v1"

DEFAULT_TIMEOUT_S = 120.0


def _headers(model_cfg: Mapping[str, Any]) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "Authorization": f"Bearer {model_cfg.get('api_key') or ''}",
    }
    extra = model_cfg.get("extra_headers") or {}
    if isinstance(extra, Mapping):
        api_key = str(model_cfg.get("api_key") or "")
        for key, value in extra.items():
            text = str(value)
            # 占位符只在这里替换：明文 Key 永远不写进 providers.json。
            headers[str(key)] = text.replace("{api_key}", api_key) if "{api_key}" in text else text
    return headers


def _payload(
    messages: Sequence[Mapping[str, Any]],
    tools: Sequence[Mapping[str, Any]] | None,
    model_cfg: Mapping[str, Any],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": str(model_cfg.get("model") or ""),
        "messages": [dict(message) for message in messages],
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if tools:
        payload["tools"] = [dict(tool) for tool in tools]
    if model_cfg.get("temperature") is not None:
        payload["temperature"] = float(model_cfg["temperature"])
    if model_cfg.get("max_tokens") is not None:
        payload["max_tokens"] = int(model_cfg["max_tokens"])
    return payload


class OpenAICompatAdapter:
    protocol = 'openai'

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def stream_chat(self, messages, tools, model_cfg):
        model = str(model_cfg.get('model') or '')
        url = join_url(str(model_cfg.get('base_url') or DEFAULT_BASE_URL), '/chat/completions')

        headers = _headers(model_cfg)
        payload = _payload(messages, tools, model_cfg)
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
        yield NormalizedChunk(kind=CHUNK_DONE, finish_reason=finish_reason)
