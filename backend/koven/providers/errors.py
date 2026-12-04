"""LLM 错误归一化（A-010 / 05 P3-02）。

供应商之间错误形态差异极大：OpenAI 用 ``400 + code=context_length_exceeded``，
Anthropic 用 ``400 + error.type=invalid_request_error``，Gemini 用
``400 + status=INVALID_ARGUMENT``。**重试/降级决策只能看归一化后的类型**，
否则换一家供应商就要重写一遍策略，且日志里永远只有一句 "400 Bad Request"。

分类顺序（按类型，不按文案）：

1. 异常优先：超时/传输异常 → ``NETWORK_TIMEOUT``；JSON 解析失败 → ``MALFORMED_STREAM``；
2. HTTP ``401`` / ``403`` → ``AUTH_FAILED``（**不可重试**，重试只会继续烧配额）；
3. HTTP ``429`` → ``RATE_LIMITED``；
4. HTTP ``404`` → ``MODEL_NOT_FOUND``；
5. HTTP ``400`` / ``413`` / ``422`` 且响应体命中上下文/长度关键词 →
   ``CONTEXT_WINDOW_EXCEEDED``（走压缩路径，而不是无限重试）；
6. HTTP ``5xx`` → ``UPSTREAM_5XX``；
7. 其它 → ``UNKNOWN``。

``400`` 仍需要关键词判断：这是厂商唯一没有机器可读类型的场景，但关键词表只
覆盖三家官方错误码/固定措辞，不做模糊语义猜测。
"""

from __future__ import annotations

import asyncio
import json
import re
from enum import Enum
from typing import Final

import httpx

__all__ = [
    "LLMError",
    "LLMErrorCode",
    "classify",
    "is_retryable",
    "RETRYABLE_CODES",
]


class LLMErrorCode(str, Enum):
    """统一错误码：策略层（重试 / 降级 / 压缩 / 提示用户）只看这个枚举。"""

    CONTEXT_WINDOW_EXCEEDED = "CONTEXT_WINDOW_EXCEEDED"
    RATE_LIMITED = "RATE_LIMITED"
    AUTH_FAILED = "AUTH_FAILED"
    MODEL_NOT_FOUND = "MODEL_NOT_FOUND"
    NETWORK_TIMEOUT = "NETWORK_TIMEOUT"
    UPSTREAM_5XX = "UPSTREAM_5XX"
    MALFORMED_STREAM = "MALFORMED_STREAM"
    #: 本机 CLI 单轮后端（B-D8a）：超时已杀进程树，重试只会再等一个超时。
    CLI_TIMEOUT = "CLI_TIMEOUT"
    #: 本机 CLI 单轮后端明确无工具；收到 tools schema 必须拒绝而不是静默丢弃。
    TOOLS_UNSUPPORTED = "TOOLS_UNSUPPORTED"
    UNKNOWN = "UNKNOWN"


#: 只有这三类允许退避重试；鉴权/模型不存在/超窗/CLI 单轮超时重试都是浪费。
RETRYABLE_CODES: Final[frozenset[LLMErrorCode]] = frozenset(
    {
        LLMErrorCode.RATE_LIMITED,
        LLMErrorCode.UPSTREAM_5XX,
        LLMErrorCode.NETWORK_TIMEOUT,
    }
)

#: 「上下文超窗」关键词表，只匹配三家官方错误码与固定措辞。
_CONTEXT_KEYWORDS: Final = re.compile(
    r"(?:"
    r"context[_ ]length[_ ]exceeded"
    r"|context[_ ]window"
    r"|context length"
    r"|maximum context"
    r"|prompt is too long"
    r"|input is too long"
    r"|too many tokens"
    r"|token count exceeds"
    r"|exceeds the maximum number of tokens"
    r"|request too large"
    r")",
    re.IGNORECASE,
)

#: 明确的超时异常（asyncio 原生、内置 TimeoutError、httpx 全套超时）。
_TIMEOUT_ERRORS: Final[tuple[type[BaseException], ...]] = (
    asyncio.TimeoutError,
    TimeoutError,
    httpx.TimeoutException,
)


def is_retryable(code: LLMErrorCode) -> bool:
    """该错误码是否允许指数退避重试（429 / 5xx / 网络超时）。"""
    return code in RETRYABLE_CODES


def _body_text(body: object) -> str:
    """把响应体压成可搜索文本；永不抛错（坏 JSON 也要能分类）。"""
    if body is None:
        return ""
    if isinstance(body, (bytes, bytearray)):
        return bytes(body).decode("utf-8", errors="replace")
    if isinstance(body, str):
        return body
    if isinstance(body, dict):
        try:
            return json.dumps(body, ensure_ascii=False)
        except (TypeError, ValueError):
            return str(body)
    return str(body)


def classify(
    status_code: int | None = None,
    body: object = None,
    exc: BaseException | None = None,
) -> LLMErrorCode:
    """把一次失败的调用归一化为 :class:`LLMErrorCode`。

    ``body`` 接受 ``str`` / ``bytes`` / ``dict``（``json`` 序列化后搜索）；
    ``exc`` 用于异常路径（超时、流解析失败、传输错误）。
    """
    if exc is not None:
        if isinstance(exc, _TIMEOUT_ERRORS):
            return LLMErrorCode.NETWORK_TIMEOUT
        if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)):
            return LLMErrorCode.MALFORMED_STREAM
        if isinstance(exc, httpx.TransportError):
            # 连接被重置 / DNS 失败 / 协议中断：与超时同属「网络不可用」，
            # 都属于可退避的瞬时故障。
            return LLMErrorCode.NETWORK_TIMEOUT
        if isinstance(exc, LLMError):
            return exc.code
        if isinstance(exc, (ConnectionError, OSError)):
            return LLMErrorCode.NETWORK_TIMEOUT

    if status_code is None:
        return LLMErrorCode.UNKNOWN

    status = int(status_code)
    if status in (401, 403):
        return LLMErrorCode.AUTH_FAILED
    if status == 429:
        return LLMErrorCode.RATE_LIMITED
    if status == 404:
        return LLMErrorCode.MODEL_NOT_FOUND
    if status in (400, 413, 422):
        if _CONTEXT_KEYWORDS.search(_body_text(body)):
            return LLMErrorCode.CONTEXT_WINDOW_EXCEEDED
        return LLMErrorCode.UNKNOWN
    if 500 <= status <= 599:
        return LLMErrorCode.UPSTREAM_5XX
    return LLMErrorCode.UNKNOWN


class LLMError(RuntimeError):
    """带归一化错误码的网关异常。

    ``str(exc)`` 只包含错误码/HTTP 状态与截断后的响应片段，**绝不包含 API Key**；
    适配器构造请求时密钥只在 header / query，从不进入异常消息。
    """

    def __init__(
        self,
        code: LLMErrorCode,
        message: str = "",
        *,
        status_code: int | None = None,
        provider: str = "",
        model: str = "",
        attempt_no: int = 1,
        body_excerpt: str = "",
    ) -> None:
        self.code = code
        self.status_code = status_code
        self.provider = provider
        self.model = model
        self.attempt_no = attempt_no
        self.body_excerpt = body_excerpt[:600]
        detail = message or code.value
        if status_code is not None:
            detail = f"{detail} (HTTP {status_code})"
        super().__init__(detail)

    @property
    def retryable(self) -> bool:
        return is_retryable(self.code)

    def __repr__(self) -> str:  # pragma: no cover - 调试友好
        return (
            f"LLMError(code={self.code.value}, status={self.status_code}, "
            f"provider={self.provider!r}, model={self.model!r}, attempt={self.attempt_no})"
        )
