"""Google Gemini generateContent streaming adapter (alt=sse)."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator, Mapping, Sequence

import httpx

from ..reasoning import ReasoningPlan, plan_reasoning
from ..types import (
    CHUNK_DONE,
    CHUNK_TEXT,
    CHUNK_TOOL_CALL_DELTA,
    CHUNK_USAGE,
    NormalizedChunk,
    TokenUsage,
)
from ._sse import join_url, open_sse, parse_sse_json

__all__ = ["GeminiAdapter", "DEFAULT_BASE_URL"]

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_TIMEOUT_S = 120.0


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for item in content or []:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, Mapping) and item.get("type") == "text":
            parts.append(str(item.get("text") or ""))
    return "".join(parts)


def _parts(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"text": content}] if content else []
    parts: list[dict[str, Any]] = []
    for item in content or []:
        if isinstance(item, str):
            parts.append({"text": item})
        elif isinstance(item, Mapping) and item.get("type") == "text":
            parts.append({"text": str(item.get("text") or "")})
        elif isinstance(item, Mapping) and item.get("type") == "image_url":
            image = item.get("image_url") or {}
            url = str(image.get("url") if isinstance(image, Mapping) else image)
            if url.startswith("data:") and "," in url:
                header, data = url.split(",", 1)
                mime = header[5:].split(";")[0] or "image/png"
                parts.append({"inlineData": {"mimeType": mime, "data": data}})
    return parts


def _messages(messages: Sequence[Mapping[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    system_parts: list[str] = []
    names: dict[str, str] = {}
    for message in messages:
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            names[str(call.get("id") or "")] = str(function.get("name") or "")
    contents: list[dict[str, Any]] = []
    for message in messages:
        role = str(message.get("role") or "user")
        content = message.get("content")
        if role == "system":
            system_parts.append(_text(content))
            continue
        if role == "tool":
            raw = _text(content)
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = {"content": raw}
            if not isinstance(parsed, dict):
                parsed = {"content": parsed}
            name = names.get(str(message.get("tool_call_id") or ""), "tool")
            contents.append({
                "role": "user",
                "parts": [{"functionResponse": {"name": name, "response": parsed}}],
            })
            continue
        parts = _parts(content)
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            arguments = function.get("arguments") or "{}"
            try:
                parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
            except ValueError:
                parsed = {}
            parts.append({"functionCall": {
                "name": str(function.get("name") or ""),
                "args": parsed if isinstance(parsed, dict) else {},
            }})
        if parts:
            contents.append({"role": "model" if role == "assistant" else "user", "parts": parts})
    return "\n\n".join(part for part in system_parts if part), contents


def _tools(tools: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    declarations: list[dict[str, Any]] = []
    for tool in tools or []:
        function = tool.get("function") or tool
        declarations.append({
            "name": str(function.get("name") or ""),
            "description": str(function.get("description") or ""),
            "parameters": dict(function.get("parameters") or {"type": "object", "properties": {}}),
        })
    return [{"functionDeclarations": declarations}] if declarations else []


def _headers(model_cfg: Mapping[str, Any]) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "x-goog-api-key": str(model_cfg.get("api_key") or ""),
    }
    extra = model_cfg.get("extra_headers") or {}
    if isinstance(extra, Mapping):
        headers.update({str(k): str(v) for k, v in extra.items()})
    return headers


def _payload(messages, tools, model_cfg) -> dict[str, Any]:
    system, contents = _messages(messages)
    payload: dict[str, Any] = {"contents": contents}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    converted = _tools(tools)
    if converted:
        payload["tools"] = converted
    config: dict[str, Any] = {}
    if model_cfg.get("max_tokens") is not None:
        config["maxOutputTokens"] = int(model_cfg["max_tokens"])
    if model_cfg.get("temperature") is not None:
        config["temperature"] = float(model_cfg["temperature"])
    if config:
        payload["generationConfig"] = config
    return payload


class GeminiAdapter:
    protocol = "gemini"

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def stream_chat(self, messages, tools, model_cfg) -> AsyncIterator[NormalizedChunk]:
        model = str(model_cfg.get("model") or "")
        # Gemini 的 thinkingConfig 与我们三档语义没有可靠对应：显式忽略，
        # 在 done chunk 的 meta 里写明 ignored_reason（绝不假装生效）。
        plan = plan_reasoning("gemini", model_cfg.get("reasoning_effort"), model=model)
        base = str(model_cfg.get("base_url") or DEFAULT_BASE_URL)
        path = f"/models/{model}:streamGenerateContent?alt=sse"
        url = join_url(base, path)
        headers = _headers(model_cfg)
        payload = _payload(messages, tools, model_cfg)
        timeout = float(model_cfg.get("timeout_s") or DEFAULT_TIMEOUT_S)
        usage = TokenUsage()
        finish_reason = ""
        call_index = 0
        async with open_sse(
            self._client, url, headers=headers, payload=payload,
            timeout=timeout, provider="gemini", model=model,
        ) as frames:
            async for data in frames:
                event = parse_sse_json(data, provider="gemini", model=model)
                meta = event.get("usageMetadata") or {}
                if meta:
                    usage = TokenUsage(
                        prompt_tokens=int(meta.get("promptTokenCount") or 0),
                        completion_tokens=int(meta.get("candidatesTokenCount") or 0),
                        cached_tokens=int(meta.get("cachedContentTokenCount") or 0),
                    )
                for candidate in event.get("candidates") or []:
                    content = candidate.get("content") or {}
                    finish_reason = str(candidate.get("finishReason") or finish_reason)
                    for part in content.get("parts") or []:
                        if part.get("text") and not part.get("thought"):
                            yield NormalizedChunk(kind=CHUNK_TEXT, text=str(part["text"]))
                        call = part.get("functionCall")
                        if call:
                            yield NormalizedChunk(
                                kind=CHUNK_TOOL_CALL_DELTA,
                                tool_call_index=call_index,
                                tool_call_id=f"gemini_call_{call_index}",
                                tool_call_name=str(call.get("name") or ""),
                                arguments_delta=json.dumps(call.get("args") or {}, ensure_ascii=False),
                            )
                            call_index += 1
        yield NormalizedChunk(kind=CHUNK_USAGE, usage=usage)
        yield NormalizedChunk(
            kind=CHUNK_DONE,
            finish_reason=finish_reason,
            meta={"reasoning": plan.as_meta()},
        )
