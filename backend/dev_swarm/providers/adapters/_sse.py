"""SSE 传输与错误归一化的共享辅助（05 P3-02）。"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Mapping

import httpx

from ..errors import LLMError, classify

__all__ = ["join_url", "open_sse", "parse_sse_json"]


def join_url(base_url: str, path: str) -> str:
    base = (base_url or "").rstrip("/")
    if not path.startswith("/"):
        path = "/" + path
    return base + path


@asynccontextmanager
async def open_sse(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: Mapping[str, str],
    payload: Mapping[str, Any],
    timeout: float,
    provider: str,
    model: str,
    attempt_no: int = 1,
) -> AsyncIterator[AsyncIterator[str]]:
    """发起流式 POST 并返回 SSE ``data:`` 行迭代器。

    HTTP 非 2xx 时先读完整响应体再抛 :class:`LLMError`：错误码来自响应体关键词
    或状态码归类；异常消息只带截断片段，不带请求头（密钥）。
    """
    try:
        async with client.stream(
            "POST", url, headers=dict(headers), json=dict(payload), timeout=timeout
        ) as response:
            if response.status_code >= 400:
                raw = await response.aread()
                code = classify(response.status_code, raw)
                text = raw.decode("utf-8", errors="replace")
                raise LLMError(
                    code,
                    f"{provider} 流式请求失败 (HTTP {response.status_code}): {text[:300]}",
                    status_code=response.status_code,
                    provider=provider,
                    model=model,
                    attempt_no=attempt_no,
                    body_excerpt=text,
                )
            yield _iter_data_lines(response)
    except LLMError:
        raise
    except httpx.HTTPError as exc:
        raise LLMError(
            classify(exc=exc),
            f"{provider} 网络异常：{type(exc).__name__}",
            provider=provider,
            model=model,
            attempt_no=attempt_no,
        ) from exc


async def _iter_data_lines(response: httpx.Response) -> AsyncIterator[str]:
    async for line in response.aiter_lines():
        line = line.rstrip("\r")
        if not line or line.startswith(":") or line.startswith("event:"):
            continue
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data=="[DONE]":
            return
        if data:
            yield data


def parse_sse_json(data: str, *, provider: str, model: str) -> dict[str, Any]:
    """解析单个 SSE 数据帧；坏 JSON 归一化为 ``MALFORMED_STREAM``。"""
    try:
        parsed = json.loads(data)
    except json.JSONDecodeError as exc:
        raise LLMError(
            classify(exc=exc),
            f"{provider} 返回了非 JSON 的 SSE 数据帧",
            provider=provider,
            model=model,
            body_excerpt=data,
        ) from exc
    if not isinstance(parsed, dict):
        raise LLMError(
            classify(exc=json.JSONDecodeError("not an object", data, 0)),
            f"{provider} SSE 数据帧不是 JSON 对象",
            provider=provider,
            model=model,
            body_excerpt=data,
        )
    return parsed
