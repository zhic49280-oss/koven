"""逐项「测试连接」：发真实请求，返回真实状态码与错误摘要。

红线（``docs/design/08_providers_secrets_and_tools.md`` §3.4）：

- **必须真发请求**，禁止 mock 成功；
- 失败就返回真实 HTTP 状态码 + 截断后的错误摘要，**摘要里不得出现密钥**；
- 没有可验证端点的项如实返回 ``supported=False``（不假装成功）。

本模块只负责网络探测；密钥的读取/写入在 :mod:`dev_swarm.secrets.service`。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Final, Mapping

import httpx

from .catalog import CatalogEntry

__all__ = ["DEFAULT_PROBE_TIMEOUT_S", "ProbeOutcome", "probe_secret", "summarize_body"]

#: 探测超时：短于普通推理请求，避免设置页卡住。
DEFAULT_PROBE_TIMEOUT_S: Final[float] = 20.0
#: 错误摘要最大长度（截断，避免把整页 HTML 塞回界面）。
_MAX_MESSAGE_CHARS: Final[int] = 300


@dataclass(frozen=True, slots=True)
class ProbeOutcome:
    """一次真实探测的结果（``status_code`` 是上游真实状态码）。"""

    secret_id: str
    supported: bool
    ok: bool
    latency_ms: int
    status_code: int | None = None
    error_code: str = ""
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.secret_id,
            "supported": self.supported,
            "ok": self.ok,
            "latency_ms": self.latency_ms,
            "status_code": self.status_code,
            "error_code": self.error_code,
            "message": self.message,
        }


def _clip(text: str, limit: int = _MAX_MESSAGE_CHARS) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def _redact(text: str, secret: str) -> str:
    """把摘要里可能回显的密钥整段替换掉（含前后 8 字符片段）。"""

    value = str(text or "")
    if not secret:
        return value
    value = value.replace(secret, "***")
    if len(secret) >= 16:
        # 上游偶尔只回显前缀/后缀（如 sk-abc…），一并抹掉，防止被拼回。
        head, tail = secret[:8], secret[-4:]
        value = value.replace(head, "***").replace(tail, "***")
    return value


def summarize_body(text: str, content_type: str = "") -> str:
    """从错误响应里抽一句可读摘要（JSON 优先，其次纯文本），已截断。"""

    raw = str(text or "").strip()
    if not raw:
        return ""
    if "json" in (content_type or "").lower() or raw[:1] in ("{", "["):
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return _clip(raw)
        message = _extract_error_message(payload)
        if message:
            return _clip(message)
    return _clip(raw)


def _extract_error_message(payload: Any) -> str:
    if isinstance(payload, str):
        return payload
    if not isinstance(payload, Mapping):
        return ""
    for key in ("message", "detail", "error_description", "error"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, Mapping):
            for inner_key in ("message", "detail", "type", "code"):
                inner = value.get(inner_key)
                if isinstance(inner, str) and inner.strip():
                    return inner
        if isinstance(value, list) and value:
            first = value[0]
            if isinstance(first, Mapping):
                for inner_key in ("message", "detail", "code"):
                    inner = first.get(inner_key)
                    if isinstance(inner, str) and inner.strip():
                        return inner
            elif isinstance(first, str):
                return first
    return ""


def _status_error_code(status: int) -> str:
    if status in (401, 403):
        return "AUTH_FAILED" if status == 401 else "FORBIDDEN"
    if status == 404:
        return "NOT_FOUND"
    if status == 429:
        return "RATE_LIMITED"
    if status >= 500:
        return "UPSTREAM_5XX"
    return "HTTP_ERROR"


def _headers(entry: CatalogEntry, secret: str) -> dict[str, str]:
    headers = {"Accept": "application/json", "User-Agent": "DevSwarmDesktop/0.1"}
    headers.update(entry.test_headers)
    if entry.test_kind in ("http_bearer", "github_user"):
        headers["Authorization"] = f"Bearer {secret}"
    elif entry.test_kind == "http_header":
        if not entry.header_name:
            raise ValueError(f"目录项 {entry.id} 缺少 header_name")
        headers[entry.header_name] = f"{entry.header_prefix}{secret}"
    return headers


async def probe_secret(
    entry: CatalogEntry,
    secret: str,
    *,
    client: httpx.AsyncClient | None = None,
    timeout_s: float = DEFAULT_PROBE_TIMEOUT_S,
) -> ProbeOutcome:
    """对目录项发一次真实请求；``unsupported`` 项不联网、不假装成功。"""

    if not entry.supported:
        return ProbeOutcome(
            secret_id=entry.id,
            supported=False,
            ok=False,
            latency_ms=0,
            error_code="UNSUPPORTED",
            message=entry.note or "该密钥没有可验证的连通性端点，测试连接不受支持",
        )
    if not entry.test_url:
        return ProbeOutcome(
            secret_id=entry.id,
            supported=False,
            ok=False,
            latency_ms=0,
            error_code="UNSUPPORTED",
            message="目录项未配置测试地址",
        )
    if not secret:
        return ProbeOutcome(
            secret_id=entry.id,
            supported=True,
            ok=False,
            latency_ms=0,
            error_code="MISSING_KEY",
            message=f"未配置密钥（{entry.ref}）",
        )

    try:
        headers = _headers(entry, secret)
    except ValueError as exc:
        return ProbeOutcome(
            secret_id=entry.id,
            supported=False,
            ok=False,
            latency_ms=0,
            error_code="UNSUPPORTED",
            message=str(exc),
        )

    started = time.perf_counter()
    owns_client = client is None
    http = client or httpx.AsyncClient(
        timeout=httpx.Timeout(timeout_s, connect=min(8.0, timeout_s)),
        follow_redirects=True,
    )
    try:
        response = await http.request(
            entry.test_method,
            entry.test_url,
            headers=headers,
            json=entry.test_body if entry.test_body is not None else None,
            timeout=timeout_s,
        )
        elapsed = int((time.perf_counter() - started) * 1000)
        status = int(response.status_code)
        if status < 400:
            return ProbeOutcome(
                secret_id=entry.id,
                supported=True,
                ok=True,
                latency_ms=elapsed,
                status_code=status,
                error_code="",
                message="",
            )
        summary = _redact(
            summarize_body(response.text, response.headers.get("content-type", "")), secret
        )
        return ProbeOutcome(
            secret_id=entry.id,
            supported=True,
            ok=False,
            latency_ms=elapsed,
            status_code=status,
            error_code=_status_error_code(status),
            message=summary or f"HTTP {status}",
        )
    except (httpx.TimeoutException, TimeoutError) as exc:
        return ProbeOutcome(
            secret_id=entry.id,
            supported=True,
            ok=False,
            latency_ms=int((time.perf_counter() - started) * 1000),
            error_code="TIMEOUT",
            message=_redact(f"请求超时：{type(exc).__name__}", secret),
        )
    except httpx.HTTPError as exc:
        return ProbeOutcome(
            secret_id=entry.id,
            supported=True,
            ok=False,
            latency_ms=int((time.perf_counter() - started) * 1000),
            error_code="NETWORK_ERROR",
            message=_redact(f"{type(exc).__name__}: {exc}", secret),
        )
    finally:
        if owns_client:
            await http.aclose()
