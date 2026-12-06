"""``type=codex_responses`` 的适配器：ChatGPT 订阅走 Codex Responses 端点。

与 :mod:`openai_compat` 的差别是协议本身，不是「同名接口换字段」：

- 请求体是 Responses 形状（``instructions`` + ``input`` 项 + 扁平 ``tools``），
  不是 ``messages``；历史里的 assistant 工具调用要还原成 ``function_call`` 项，
  工具结果还原成 ``function_call_output``；
- 流是带 ``type`` 的事件（``response.output_text.delta`` /
  ``response.output_item.done`` / ``response.completed``），不是 ``choices[].delta``；
- 原生搜索：``web.search_backend=openai-native`` 时加 ``{"type": "web_search"}``，
  同时**剥掉**客户端同名 ``web_search`` 函数工具（同一轮两套搜索会互相打架）。

凭据来自 :mod:`koven.providers.codex`（只读 ``auth.json``），本模块只负责把它放进
``Authorization`` 头；``chatgpt-account-id`` 有值才带。

分层：``providers``（第 1 层）。
"""

from __future__ import annotations

import json
from typing import Any, AsyncIterator, Mapping, Sequence

import httpx

from ..codex import CODEX_BASE_URL
from ..errors import LLMError, LLMErrorCode, classify
from ..native_search import is_native_backend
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

__all__ = [
    "CodexResponsesAdapter",
    "DEFAULT_BASE_URL",
    "build_input",
    "build_payload",
    "normalize_tools",
]

DEFAULT_BASE_URL = CODEX_BASE_URL

DEFAULT_TIMEOUT_S = 300.0

#: 客户端工具里由服务端搜索接管的工具名（不是协议名，是 Koven 的工具名）。
NATIVE_SEARCH_TOOL_NAME = "web_search"

#: 服务端搜索工具类型（Responses）。``web_search_preview`` 是旧别名，一并识别。
NATIVE_SEARCH_TOOL_TYPES = ("web_search", "web_search_preview")


def _headers(model_cfg: Mapping[str, Any]) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "Authorization": f"Bearer {model_cfg.get('api_key') or ''}",
        "OpenAI-Beta": "responses=experimental",
    }
    account_id = str(model_cfg.get("codex_account_id") or "").strip()
    if account_id:
        headers["chatgpt-account-id"] = account_id
    extra = model_cfg.get("extra_headers") or {}
    if isinstance(extra, Mapping):
        api_key = str(model_cfg.get("api_key") or "")
        for key, value in extra.items():
            text = str(value)
            headers[str(key)] = text.replace("{api_key}", api_key) if "{api_key}" in text else text
    return headers


def _text_of(content: Any) -> str:
    """把内部 content（字符串或分段列表）压成纯文本。"""

    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, (list, tuple)):
        parts: list[str] = []
        for item in content:
            if isinstance(item, Mapping):
                value = item.get("text")
                if isinstance(value, str):
                    parts.append(value)
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return str(content)


def build_input(
    messages: Sequence[Mapping[str, Any]],
) -> tuple[list[str], list[dict[str, Any]]]:
    """把内部 messages 还原成 ``(instructions, input[])``（Responses 线上形状）。"""

    instructions: list[str] = []
    items: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, Mapping):
            continue
        role = str(message.get("role") or "user").strip().lower()
        content = _text_of(message.get("content"))
        if role in ("system", "developer"):
            if content.strip():
                instructions.append(content)
            continue
        if role == "tool":
            call_id = str(message.get("tool_call_id") or message.get("call_id") or "")
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": content,
                }
            )
            continue
        if role == "assistant":
            for index, call in enumerate(message.get("tool_calls") or []):
                if not isinstance(call, Mapping):
                    continue
                function = call.get("function") if isinstance(call.get("function"), Mapping) else None
                name = str((function or {}).get("name") or call.get("name") or "")
                raw_args = (function or {}).get("arguments", call.get("arguments", "{}"))
                if not isinstance(raw_args, str):
                    raw_args = json.dumps(raw_args, ensure_ascii=False)
                items.append(
                    {
                        "type": "function_call",
                        "call_id": str(call.get("id") or f"call_{index}"),
                        "name": name,
                        "arguments": raw_args or "{}",
                    }
                )
            if content.strip():
                items.append(
                    {"role": "assistant", "content": [{"type": "output_text", "text": content}]}
                )
            continue
        if content.strip():
            items.append({"role": "user", "content": [{"type": "input_text", "text": content}]})
    if not items:
        # Responses 要求非空 input；空对话就发一个空 user（不编造内容）。
        items.append({"role": "user", "content": [{"type": "input_text", "text": ""}]})
    return instructions, items


def normalize_tools(
    tools: Sequence[Mapping[str, Any]] | None, *, native_search: bool
) -> list[dict[str, Any]]:
    """把工具描述收敛成 Responses 的扁平 ``function`` 工具；按开关处理原生搜索。"""

    out: list[dict[str, Any]] = []
    for tool in tools or []:
        if not isinstance(tool, Mapping):
            continue
        tool_type = str(tool.get("type") or "function").strip().lower()
        if tool_type in NATIVE_SEARCH_TOOL_TYPES:
            # 调用方已经显式给了服务端搜索：去重后保留一份。
            if not any(item.get("type") in NATIVE_SEARCH_TOOL_TYPES for item in out):
                out.append({"type": "web_search"})
            continue
        function = tool.get("function") if isinstance(tool.get("function"), Mapping) else None
        name = str((function or {}).get("name") or tool.get("name") or "")
        if native_search and name == NATIVE_SEARCH_TOOL_NAME:
            # 服务端搜索接管；同名客户端工具不再塞一遍（否则模型两边都调）。
            continue
        description = (function or {}).get("description", tool.get("description", ""))
        parameters = (function or {}).get("parameters", tool.get("parameters"))
        out.append(
            {
                "type": "function",
                "name": name,
                "description": str(description or ""),
                "parameters": parameters
                or {"type": "object", "properties": {}, "additionalProperties": False},
            }
        )
    if native_search and not any(item.get("type") in NATIVE_SEARCH_TOOL_TYPES for item in out):
        out.append({"type": "web_search"})
    return out


def _reasoning_plan(model_cfg: Mapping[str, Any]) -> ReasoningPlan:
    return plan_reasoning(
        "codex_responses",
        model_cfg.get("reasoning_effort"),
        endpoint=str(model_cfg.get("type") or ""),
        model=str(model_cfg.get("model") or ""),
        max_tokens=model_cfg.get("max_tokens"),
    )


def build_payload(
    messages: Sequence[Mapping[str, Any]],
    tools: Sequence[Mapping[str, Any]] | None,
    model_cfg: Mapping[str, Any],
    plan: ReasoningPlan | None = None,
) -> dict[str, Any]:
    """构造 Responses 请求体（流式、不带 store）。"""

    plan = plan or _reasoning_plan(model_cfg)
    instructions, items = build_input(messages)
    native_search = is_native_backend(model_cfg.get("web_search_backend"))
    payload: dict[str, Any] = {
        "model": str(model_cfg.get("model") or ""),
        "input": items,
        "stream": True,
        # 订阅端点不落服务端会话；历史由 Koven 自己重放。
        "store": False,
    }
    if instructions:
        payload["instructions"] = "\n\n".join(instructions)
    tool_list = normalize_tools(tools, native_search=native_search)
    if tool_list:
        payload["tools"] = tool_list
    if model_cfg.get("max_tokens") is not None:
        payload["max_output_tokens"] = int(model_cfg["max_tokens"])
    if plan.applied:
        # 订阅端点的推理参数是 ``reasoning.effort``；``summary=auto`` 才会给
        # ``reasoning_summary_text.delta``（Koven 把它当 reasoning chunk 展示）。
        payload["reasoning"] = {"effort": plan.effort, "summary": "auto"}
    # 故意不发 temperature：订阅端点上的 Codex 模型不接受该参数。
    return payload


def _usage(raw: Any) -> TokenUsage:
    if not isinstance(raw, Mapping):
        return TokenUsage()
    details = raw.get("input_tokens_details") or {}
    cached = details.get("cached_tokens") if isinstance(details, Mapping) else 0
    return TokenUsage(
        prompt_tokens=int(raw.get("input_tokens") or 0),
        completion_tokens=int(raw.get("output_tokens") or 0),
        cached_tokens=int(cached or 0),
    )


def _error_from_event(event: Mapping[str, Any], *, model: str) -> LLMError:
    """``response.failed`` / ``error`` 事件 → 归一化 LLMError（带真实原因）。"""

    body = dict(event)
    raw_error = event.get("error") if isinstance(event.get("error"), Mapping) else {}
    code_text = str(raw_error.get("code") or event.get("code") or "").strip()
    message = str(
        raw_error.get("message") or event.get("message") or code_text or "Codex 流式响应失败"
    )[:300]
    lowered = code_text.lower()
    if "rate_limit" in lowered or "usage_limit" in lowered:
        code = LLMErrorCode.RATE_LIMITED
    elif "auth" in lowered or "unauthorized" in lowered or "token_expired" in lowered:
        code = LLMErrorCode.AUTH_FAILED
    elif "context" in lowered and "length" in lowered:
        code = LLMErrorCode.CONTEXT_WINDOW_EXCEEDED
    else:
        code = classify(status_code=None, body=json.dumps(body, ensure_ascii=False))
    return LLMError(code, f"codex {message}", provider="codex", model=model, body_excerpt=message)


class CodexResponsesAdapter:
    protocol = "codex_responses"

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def stream_chat(self, messages, tools, model_cfg):
        model = str(model_cfg.get("model") or "")
        base_url = str(model_cfg.get("base_url") or DEFAULT_BASE_URL)
        url = join_url(base_url, "/responses")

        plan = _reasoning_plan(model_cfg)
        payload = build_payload(messages, tools, model_cfg, plan)
        headers = _headers(model_cfg)
        timeout = float(model_cfg.get("timeout_s") or DEFAULT_TIMEOUT_S)

        usage = TokenUsage()
        finish_reason = ""
        tool_index = 0
        saw_tool_call = False
        native_search_used = False

        async with open_sse(
            self._client,
            url,
            headers=headers,
            payload=payload,
            timeout=timeout,
            provider="codex",
            model=model,
        ) as frames:
            async for data in frames:
                event = parse_sse_json(data, provider="codex", model=model)
                event_type = str(event.get("type") or "")

                if event_type in ("response.output_text.delta", "response.text.delta"):
                    delta = event.get("delta")
                    if delta:
                        yield NormalizedChunk(kind=CHUNK_TEXT, text=str(delta))
                    continue

                if event_type in (
                    "response.reasoning_summary_text.delta",
                    "response.reasoning_text.delta",
                    "response.reasoning.delta",
                ):
                    delta = event.get("delta") or event.get("text")
                    if delta:
                        yield NormalizedChunk(kind=CHUNK_REASONING, reasoning=str(delta))
                    continue

                if event_type == "response.output_item.done":
                    item = event.get("item") if isinstance(event.get("item"), Mapping) else {}
                    item_type = str(item.get("type") or "")
                    if item_type == "function_call":
                        saw_tool_call = True
                        yield NormalizedChunk(
                            kind=CHUNK_TOOL_CALL_DELTA,
                            tool_call_index=tool_index,
                            tool_call_id=str(item.get("call_id") or item.get("id") or ""),
                            tool_call_name=str(item.get("name") or ""),
                            arguments_delta=str(item.get("arguments") or ""),
                        )
                        tool_index += 1
                    elif item_type == "web_search_call" or item_type in NATIVE_SEARCH_TOOL_TYPES:
                        native_search_used = True
                    continue

                if event_type in ("response.completed", "response.incomplete"):
                    response = event.get("response") if isinstance(event.get("response"), Mapping) else {}
                    usage = _usage(response.get("usage"))
                    if str(response.get("status") or "") == "incomplete":
                        finish_reason = "length"
                    else:
                        finish_reason = "tool_calls" if saw_tool_call else "stop"
                    continue

                if event_type == "response.failed":
                    raise _error_from_event(event, model=model)

                if event_type == "error":
                    raise _error_from_event(event, model=model)

        yield NormalizedChunk(kind=CHUNK_USAGE, usage=usage)
        yield NormalizedChunk(
            kind=CHUNK_DONE,
            finish_reason=finish_reason or ("tool_calls" if saw_tool_call else "stop"),
            meta={
                "reasoning": plan.as_meta(),
                "native_web_search": native_search_used,
            },
        )
