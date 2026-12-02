"""**协议通用**的 OAuth 流程实现：不出现任何厂商分支。

三种形状：

- ``start_device_flow`` / ``poll_device_flow`` / ``device_code_flow``：RFC 8628
  设备码（含 MiniMax 的 ``user_code`` 变体，差异全部来自 :class:`ProviderSpec`）；
- ``begin_loopback_flow`` / ``complete_loopback_flow``：授权码 + PKCE 回环，
  换回 API Key（OpenRouter）或普通 token；
- ``refresh``：``grant_type=refresh_token``。

本模块**不碰 vault、不建 provider、不维持会话**，只做 HTTP 协议；状态机在
``service.py``。所有错误都是 :class:`OAuthFlowError`，消息里绝不包含 token /
device_code / code_verifier。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timezone
from typing import Any, Final
from urllib.parse import urlencode

import httpx

from .registry import ProviderSpec

__all__ = [
    "DEFAULT_TIMEOUT_S",
    "OAuthFlowError",
    "begin_loopback_flow",
    "complete_loopback_flow",
    "device_code_flow",
    "normalize_expiry_seconds",
    "pkce_pair",
    "poll_device_flow",
    "refresh",
    "resolve_endpoints",
    "start_device_flow",
]

DEFAULT_TIMEOUT_S: Final[float] = 300.0
_FORM_HEADERS: Final[dict[str, str]] = {
    "Content-Type": "application/x-www-form-urlencoded",
    "Accept": "application/json",
}
_JSON_HEADERS: Final[dict[str, str]] = {"Content-Type": "application/json", "Accept": "application/json"}


class OAuthFlowError(RuntimeError):
    """协议层失败：``code`` 稳定可断言，``message`` 不含任何凭据。"""

    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def pkce_pair() -> tuple[str, str]:
    """生成 ``(code_verifier, code_challenge_S256)``。"""
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def normalize_expiry_seconds(raw: Any, *, now: datetime | None = None) -> int:
    """把 ``expires_in`` / ``expired_in`` 归一成 TTL 秒。

    某些实现（MiniMax）给的是 unix-ms 绝对时间；大于「当前毫秒时间的一半」就按
    绝对时间处理（与 Hermes ``_minimax_expired_in_looks_like_unix_ms`` 同判据）。
    """
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 3600
    if value <= 0:
        return 3600
    current = now or datetime.now(timezone.utc)
    now_ms = int(current.timestamp() * 1000)
    if value > (now_ms // 2):
        # 绝对 unix-ms：换算成剩余秒数（已过期则至少 1 秒，交给轮询超时处理）。
        return max(1, int(value / 1000 - current.timestamp()))
    return value


def _error_payload(response: httpx.Response) -> tuple[str, str]:
    try:
        payload = response.json()
    except ValueError:
        return "", ""
    if not isinstance(payload, Mapping):
        return "", ""
    return str(payload.get("error") or ""), str(payload.get("error_description") or "")


def _tokens_from_payload(payload: Mapping[str, Any], spec: ProviderSpec) -> dict[str, Any]:
    """把供应商 token 响应归一成内部 token dict；缺 access_token 直接报错。"""
    access = str(payload.get("access_token") or "").strip()
    if not access:
        raise OAuthFlowError("OAUTH_TOKEN_INVALID", "token 响应缺少 access_token", status_code=502)
    raw_expiry = payload.get(spec.expires_field)
    if raw_expiry is None:
        raw_expiry = payload.get("expires_in")
    return {
        "access_token": access,
        "refresh_token": str(payload.get("refresh_token") or ""),
        "expires_in": normalize_expiry_seconds(raw_expiry),
        "token_type": str(payload.get("token_type") or "Bearer"),
        "scope": str(payload.get("scope") or ""),
        "raw": dict(payload),
    }


async def _post(
    client: httpx.AsyncClient,
    url: str,
    *,
    spec: ProviderSpec,
    data: Mapping[str, Any] | None = None,
    json_body: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> httpx.Response:
    try:
        return await client.post(
            url,
            data=dict(data) if data is not None else None,
            json=dict(json_body) if json_body is not None else None,
            headers=dict(headers) if headers else None,
        )
    except httpx.HTTPError as exc:
        raise OAuthFlowError(
            "OAUTH_NETWORK_ERROR",
            f"无法连接 {spec.label}（{type(exc).__name__}）",
            status_code=502,
        ) from exc


def _client(own: bool, http_client: httpx.AsyncClient | None, timeout_s: float) -> tuple[httpx.AsyncClient, bool]:
    if http_client is not None:
        return http_client, False
    return httpx.AsyncClient(timeout=timeout_s), True


async def _close(client: httpx.AsyncClient, owned: bool) -> None:
    if owned:
        await client.aclose()


async def resolve_endpoints(
    spec: ProviderSpec,
    *,
    http_client: httpx.AsyncClient | None = None,
    timeout_s: float = 30.0,
) -> dict[str, str]:
    """解析 token 端点：优先 spec 写死的 URL，否则走 OIDC discovery。

    discovery 只在 ``start`` 时调用一次，结果随会话保存，轮询不再重复请求。
    """
    if spec.token_url:
        return {"token_url": spec.token_url, "device_code_url": spec.device_code_url}
    if not spec.discovery_url:
        raise OAuthFlowError(
            "OAUTH_ENDPOINT_MISSING", f"{spec.label} 既没有 token_url 也没有 discovery_url"
        )
    client, owned = _client(True, http_client, timeout_s)
    try:
        try:
            response = await client.get(spec.discovery_url, headers={"Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise OAuthFlowError(
                "OAUTH_DISCOVERY_FAILED",
                f"{spec.label} OIDC discovery 请求失败（{type(exc).__name__}）",
                status_code=502,
            ) from exc
    finally:
        await _close(client, owned)
    if response.status_code != 200:
        raise OAuthFlowError(
            "OAUTH_DISCOVERY_FAILED",
            f"{spec.label} OIDC discovery 返回 HTTP {response.status_code}",
            status_code=502,
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise OAuthFlowError(
            "OAUTH_DISCOVERY_FAILED", f"{spec.label} OIDC discovery 不是 JSON", status_code=502
        ) from exc
    token_url = str(payload.get("token_endpoint") or "").strip() if isinstance(payload, Mapping) else ""
    if not token_url:
        raise OAuthFlowError(
            "OAUTH_DISCOVERY_FAILED",
            f"{spec.label} OIDC discovery 缺少 token_endpoint",
            status_code=502,
        )
    device_url = ""
    if isinstance(payload, Mapping):
        device_url = str(payload.get("device_authorization_endpoint") or "").strip()
    return {
        "token_url": token_url,
        "device_code_url": spec.device_code_url or device_url,
    }


# ---------------------------------------------------------------------------
# 设备码：申请
# ---------------------------------------------------------------------------


async def start_device_flow(
    spec: ProviderSpec,
    *,
    client_id: str,
    http_client: httpx.AsyncClient | None = None,
    endpoints: Mapping[str, str] | None = None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """申请设备码 / user_code。

    返回 ``{device_code, user_code, verification_uri, verification_uri_complete,
    expires_in, interval, client_id, code_verifier, state}``；
    ``device_code`` 只允许留在后端会话里。
    """
    if spec.flow != "device_code":
        raise OAuthFlowError("OAUTH_FLOW_MISMATCH", f"{spec.label} 不是设备码流程")
    resolved = dict(endpoints or {})
    device_url = str(resolved.get("device_code_url") or spec.device_code_url)
    if not device_url:
        raise OAuthFlowError("OAUTH_ENDPOINT_MISSING", f"{spec.label} 缺少设备码端点")

    code_verifier = ""
    state = ""
    form: dict[str, Any] = {"client_id": client_id}
    if spec.requires_pkce:
        code_verifier, challenge = pkce_pair()
        form.update({"code_challenge": challenge, "code_challenge_method": "S256"})
    if spec.requires_state:
        state = secrets.token_urlsafe(16)
        form["state"] = state
    if spec.device_start_kind == "user_code":
        form.update({"response_type": "code"})
    if spec.scope:
        form["scope"] = spec.scope

    client, owned = _client(True, http_client, timeout_s)
    try:
        if spec.device_request == "json":
            response = await _post(client, device_url, spec=spec, json_body=form, headers=_JSON_HEADERS)
        else:
            response = await _post(client, device_url, spec=spec, data=form, headers=_FORM_HEADERS)
    finally:
        await _close(client, owned)

    if response.status_code != 200:
        raise OAuthFlowError(
            "OAUTH_DEVICE_CODE_FAILED",
            f"{spec.label} 拒绝设备码请求：HTTP {response.status_code}",
            status_code=502,
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise OAuthFlowError(
            "OAUTH_DEVICE_CODE_FAILED", f"{spec.label} 设备码响应不是 JSON", status_code=502
        ) from exc
    if not isinstance(payload, Mapping):
        raise OAuthFlowError(
            "OAUTH_DEVICE_CODE_FAILED", f"{spec.label} 设备码响应格式非法", status_code=502
        )

    device_code = str(payload.get("device_code") or payload.get("user_code") or "").strip()
    user_code = str(payload.get("user_code") or "").strip()
    verification_uri = str(payload.get("verification_uri") or payload.get("verification_url") or "").strip()
    if not device_code or not user_code or not verification_uri:
        raise OAuthFlowError(
            "OAUTH_DEVICE_CODE_INCOMPLETE",
            f"{spec.label} 设备码响应缺少 device_code/user_code/verification_uri",
            status_code=502,
        )
    if spec.requires_state and str(payload.get("state") or "") != state:
        raise OAuthFlowError("OAUTH_STATE_MISMATCH", f"{spec.label} 返回的 state 不匹配", status_code=502)

    expires_in = normalize_expiry_seconds(payload.get(spec.expires_field))
    raw_interval = payload.get("interval_ms", payload.get("interval", 5))
    try:
        interval = float(raw_interval)
    except (TypeError, ValueError):
        interval = 5.0
    if payload.get("interval_ms") is not None:
        interval = max(2.0, interval / 1000.0)
    interval = max(1.0, interval)

    return {
        "device_code": device_code,
        "user_code": user_code,
        "verification_uri": verification_uri,
        "verification_uri_complete": str(payload.get("verification_uri_complete") or ""),
        "expires_in": expires_in,
        "interval": interval,
        "client_id": client_id,
        "code_verifier": code_verifier,
        "state": state,
    }


# ---------------------------------------------------------------------------
# 设备码：单次轮询
# ---------------------------------------------------------------------------


def _classify_oauth_error(
    spec: ProviderSpec,
    *,
    error: str,
    description: str,
    status_code: int,
    interval: float,
) -> dict[str, Any]:
    """把 OAuth 错误码映射成统一状态（``slow_down`` 退避 5s）。"""
    if error == "authorization_pending":
        return {"state": "pending", "interval": interval, "tokens": None, "code": "", "message": ""}
    if error == "slow_down":
        return {
            "state": "pending",
            "interval": interval + 5.0,
            "tokens": None,
            "code": "",
            "message": "",
        }
    if error in ("expired_token", "access_denied"):
        expired = error == "expired_token"
        return {
            "state": "expired" if expired else "denied",
            "interval": interval,
            "tokens": None,
            "code": "OAUTH_DEVICE_EXPIRED" if expired else "OAUTH_ACCESS_DENIED",
            "message": description or ("设备码已过期" if expired else "用户在授权页拒绝了本次登录"),
        }
    return {
        "state": "error",
        "interval": interval,
        "tokens": None,
        "code": "OAUTH_TOKEN_REJECTED",
        "message": f"{spec.label} 返回 HTTP {status_code}" + (f"（{error}）" if error else ""),
    }


async def poll_device_flow(
    spec: ProviderSpec,
    *,
    device_code: str,
    client_id: str,
    code_verifier: str = "",
    endpoints: Mapping[str, str] | None = None,
    interval: float = 5.0,
    http_client: httpx.AsyncClient | None = None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """单次换 token（**不 sleep**）。

    返回 ``{"state": "pending|authorized|expired|denied|error", "interval": float,
    "tokens": dict|None, "code": str, "message": str}``；``slow_down`` 把
    ``interval`` 抬高 5s 并保持 ``pending``。
    """
    if not device_code:
        raise OAuthFlowError("OAUTH_INVALID_STATE", "缺少 device_code")
    resolved = dict(endpoints or {})
    token_url = str(resolved.get("token_url") or spec.token_url)
    if not token_url:
        raise OAuthFlowError("OAUTH_ENDPOINT_MISSING", f"{spec.label} 缺少 token 端点")

    form: dict[str, Any] = {
        "grant_type": spec.grant_type,
        "client_id": client_id,
        spec.poll_field: device_code,
    }
    if spec.requires_pkce:
        if not code_verifier:
            raise OAuthFlowError(
                "OAUTH_INVALID_STATE", f"{spec.label} 轮询需要 code_verifier（PKCE）"
            )
        form["code_verifier"] = code_verifier

    client, owned = _client(True, http_client, timeout_s)
    try:
        if spec.token_request == "json":
            response = await _post(client, token_url, spec=spec, json_body=form, headers=_JSON_HEADERS)
        else:
            response = await _post(client, token_url, spec=spec, data=form, headers=_FORM_HEADERS)
    finally:
        await _close(client, owned)

    if response.status_code == 200:
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if not isinstance(payload, Mapping):
            payload = {}
        raw_error = str(payload.get("error") or "")
        if raw_error:
            # 少数实现在 200 里夹带 OAuth 错误（pending / slow_down），按错误处理。
            return _classify_oauth_error(
                spec,
                error=raw_error,
                description=str(payload.get("error_description") or ""),
                status_code=200,
                interval=float(interval),
            )
        return {
            "state": "authorized",
            "interval": float(interval),
            "tokens": _tokens_from_payload(payload, spec),
            "code": "",
            "message": "",
        }

    error, description = _error_payload(response)
    return _classify_oauth_error(
        spec,
        error=error,
        description=description,
        status_code=response.status_code,
        interval=float(interval),
    )


# ---------------------------------------------------------------------------
# 设备码：有界轮询
# ---------------------------------------------------------------------------


async def device_code_flow(
    spec: ProviderSpec,
    *,
    device_code: str,
    client_id: str,
    code_verifier: str = "",
    endpoints: Mapping[str, str] | None = None,
    timeout: float | None = None,
    expires_in: float | None = None,
    interval: float = 5.0,
    http_client: httpx.AsyncClient | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    clock: Callable[[], float] | None = None,
    on_token: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """按 ``interval`` 轮询到成功 / 终态 / **总超时**。

    - ``timeout`` 缺省取 ``expires_in``，再缺省 :data:`DEFAULT_TIMEOUT_S`；
    - 每次请求前都检查 deadline，``slow_down`` 只拉长间隔，不会突破 deadline；
    - 请求次数有硬上限，时间源异常也不会无限循环；
    - ``on_token(tokens)`` 用于落 vault / 建 provider（本模块不直接 IO）。
    """
    total = float(timeout if timeout is not None else (expires_in if expires_in is not None else DEFAULT_TIMEOUT_S))
    if total <= 0:
        raise OAuthFlowError("OAUTH_INVALID_STATE", "timeout 必须为正数")
    wait = max(float(interval), 0.0)
    sleeper = sleep or asyncio.sleep
    now = clock or time.monotonic
    deadline = now() + total
    max_attempts = max(1, int(total // max(wait, 0.1)) + 2) if wait > 0 else 1
    attempts = 0

    while True:
        if now() >= deadline:
            raise OAuthFlowError(
                "OAUTH_LOGIN_TIMEOUT",
                f"等待 {spec.label} 授权超时（{int(total)}s，已轮询 {attempts} 次）",
                status_code=408,
            )
        if wait > 0:
            await sleeper(wait)
        if now() >= deadline or attempts >= max_attempts:
            raise OAuthFlowError(
                "OAUTH_LOGIN_TIMEOUT",
                f"等待 {spec.label} 授权超时（{int(total)}s，已轮询 {attempts} 次）",
                status_code=408,
            )
        attempts += 1
        result = await poll_device_flow(
            spec,
            device_code=device_code,
            client_id=client_id,
            code_verifier=code_verifier,
            endpoints=endpoints,
            interval=wait,
            http_client=http_client,
        )
        if result["state"] == "authorized":
            tokens = dict(result["tokens"] or {})
            if on_token is not None:
                on_token(tokens)
            return {"tokens": tokens, "attempts": attempts}
        if result["state"] in ("expired", "denied", "error"):
            raise OAuthFlowError(
                str(result["code"] or "OAUTH_TOKEN_REJECTED"),
                str(result["message"] or f"{spec.label} 授权失败"),
            )
        wait = max(float(result["interval"]), 0.0)
        max_attempts = max(1, int(total // max(wait, 0.1)) + attempts + 1)


# ---------------------------------------------------------------------------
# 回环 PKCE
# ---------------------------------------------------------------------------


def begin_loopback_flow(
    spec: ProviderSpec,
    *,
    redirect_uri: str,
    client_id: str = "",
) -> dict[str, Any]:
    """构造授权 URL 并返回本地需要保存的 ``code_verifier`` / ``state``。"""
    if spec.flow != "loopback_pkce":
        raise OAuthFlowError("OAUTH_FLOW_MISMATCH", f"{spec.label} 不是回环 PKCE 流程")
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    params: dict[str, str] = {
        spec.authorize_callback_param: redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    if client_id:
        params["client_id"] = client_id
    if spec.scope:
        params["scope"] = spec.scope
    separator = "&" if "?" in spec.authorize_url else "?"
    return {
        "authorization_url": f"{spec.authorize_url}{separator}{urlencode(params)}",
        "code_verifier": verifier,
        "state": state,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
    }


async def complete_loopback_flow(
    spec: ProviderSpec,
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str = "",
    client_id: str = "",
    http_client: httpx.AsyncClient | None = None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """用回调 ``code`` 换凭据。

    - ``credential_kind == "api_key"``：JSON ``{code, code_verifier,
      code_challenge_method}`` → ``{"api_key": ...}``（OpenRouter）；
    - 否则：标准 ``authorization_code`` form 换 token（通用兜底）。
    """
    if spec.flow != "loopback_pkce":
        raise OAuthFlowError("OAUTH_FLOW_MISMATCH", f"{spec.label} 不是回环 PKCE 流程")
    if not code:
        raise OAuthFlowError("OAUTH_CALLBACK_MISSING_CODE", "回调缺少授权码")
    client, owned = _client(True, http_client, timeout_s)
    try:
        if spec.credential_kind == "api_key":
            response = await _post(
                client,
                spec.exchange_url,
                spec=spec,
                json_body={
                    "code": code,
                    "code_verifier": code_verifier,
                    "code_challenge_method": "S256",
                },
                headers=_JSON_HEADERS,
            )
        else:
            form: dict[str, Any] = {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": code_verifier,
            }
            if redirect_uri:
                form["redirect_uri"] = redirect_uri
            if client_id:
                form["client_id"] = client_id
            response = await _post(client, spec.exchange_url, spec=spec, data=form, headers=_FORM_HEADERS)
    finally:
        await _close(client, owned)

    if response.status_code == 403:
        raise OAuthFlowError(
            "OAUTH_CODE_REJECTED",
            f"{spec.label} 拒绝了授权码（无效、已使用或已过期）",
            status_code=400,
        )
    if response.status_code != 200:
        raise OAuthFlowError(
            "OAUTH_TOKEN_REJECTED",
            f"{spec.label} 授权码交换失败：HTTP {response.status_code}",
            status_code=502,
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise OAuthFlowError(
            "OAUTH_TOKEN_INVALID", f"{spec.label} 授权码交换返回非 JSON", status_code=502
        ) from exc

    if spec.credential_kind == "api_key":
        key = ""
        if isinstance(payload, Mapping):
            key = str(payload.get("key") or payload.get("api_key") or "").strip()
        if not key:
            raise OAuthFlowError(
                "OAUTH_TOKEN_INVALID", f"{spec.label} 没有返回 API Key", status_code=502
            )
        return {"api_key": key, "credentials": {"api_key": key}}
    if not isinstance(payload, Mapping):
        raise OAuthFlowError("OAUTH_TOKEN_INVALID", f"{spec.label} token 响应格式非法", status_code=502)
    return {"credentials": _tokens_from_payload(payload, spec)}


# ---------------------------------------------------------------------------
# 刷新
# ---------------------------------------------------------------------------


async def refresh(
    spec: ProviderSpec,
    refresh_token: str,
    *,
    client_id: str = "",
    endpoints: Mapping[str, str] | None = None,
    http_client: httpx.AsyncClient | None = None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """``grant_type=refresh_token``；失败抛 :class:`OAuthFlowError`。"""
    if not spec.supports_refresh:
        raise OAuthFlowError("OAUTH_REFRESH_UNSUPPORTED", f"{spec.label} 不支持刷新")
    if not refresh_token:
        raise OAuthFlowError("OAUTH_REFRESH_FAILED", "缺少 refresh_token，需要重新登录")
    resolved = dict(endpoints or {})
    token_url = str(resolved.get("token_url") or spec.token_url)
    if not token_url:
        raise OAuthFlowError("OAUTH_ENDPOINT_MISSING", f"{spec.label} 缺少 token 端点")
    form: dict[str, Any] = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    if client_id:
        form["client_id"] = client_id
    client, owned = _client(True, http_client, timeout_s)
    try:
        response = await _post(client, token_url, spec=spec, data=form, headers=_FORM_HEADERS)
    finally:
        await _close(client, owned)
    if response.status_code != 200:
        error, _description = _error_payload(response)
        raise OAuthFlowError(
            "OAUTH_REFRESH_FAILED",
            f"{spec.label} 刷新被拒绝：HTTP {response.status_code}" + (f"（{error}）" if error else ""),
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise OAuthFlowError(
            "OAUTH_REFRESH_FAILED", f"{spec.label} 刷新返回非 JSON", status_code=502
        ) from exc
    if not isinstance(payload, Mapping):
        raise OAuthFlowError("OAUTH_REFRESH_FAILED", f"{spec.label} 刷新响应格式非法", status_code=502)
    tokens = _tokens_from_payload(payload, spec)
    # 刷新响应可能不带新 refresh_token：沿用旧值，避免丢失可刷新状态。
    if not tokens["refresh_token"]:
        tokens["refresh_token"] = refresh_token
    return tokens
