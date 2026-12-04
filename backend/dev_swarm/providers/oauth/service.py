"""OAuth 会话状态机 + vault 落地 + 自动建 Provider（**唯一有状态的一层**）。

职责边界：

- :mod:`flows` 只做协议（HTTP），不碰磁盘；
- 本模块维护「每个 provider 一个待完成登录」的内存会话（``device_code`` /
  ``code_verifier`` 只在这里，永不出现在响应里），把 token 写进 DPAPI 保险库，
  并保证 ``providers.json`` 里有对应的 Provider 记录；
- :mod:`dev_swarm.api.oauth` 只做 HTTP 映射。

vault 命名统一为 ``<provider>:access_token`` / ``:refresh_token`` / ``:expires_at``；
OpenRouter 这类「换回普通 API Key」的用 ``openrouter:api_key``。
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Final

import httpx

from ...storage.config_store import ConfigStore
from ...storage.paths import AppPaths
from ..store import PROVIDER_TYPES, ProviderStore
from ..vault import SecretVault, create_default_vault
from . import flows
from .loopback import LoopbackCallback, LoopbackServer
from .registry import ProviderSpec, get_spec

__all__ = [
    "LoginSession",
    "clear_credentials",
    "complete_callback",
    "ensure_provider",
    "has_credentials",
    "login_start",
    "login_status",
    "logout",
    "read_client_id",
    "refresh_credentials",
    "reset_sessions",
    "resolve_client_id",
    "set_browser_opener",
    "set_clock",
    "set_http_factory",
    "set_loopback_factory",
    "set_vault_factory",
    "store_credentials",
]

logger = logging.getLogger(__name__)

#: 单个待完成登录的默认有效期（秒），用于没有 ``expires_in`` 的回环流程。
DEFAULT_SESSION_TTL_S: Final[float] = 600.0


# ---------------------------------------------------------------------------
# 可注入依赖（单测用 MockTransport / MemoryVault / 假时钟）
# ---------------------------------------------------------------------------

_HTTP_FACTORY: Callable[[], httpx.AsyncClient] | None = None
_VAULT_FACTORY: Callable[[AppPaths], SecretVault] | None = None
_BROWSER_OPENER: Callable[[str], bool] | None = None
_LOOPBACK_FACTORY: Callable[..., LoopbackServer] | None = None
_CLOCK: Callable[[], float] = time.monotonic


def set_http_factory(factory: Callable[[], httpx.AsyncClient] | None) -> None:
    """替换 httpx 客户端工厂（测试注入 ``MockTransport``）；``None`` 恢复真实网络。"""
    global _HTTP_FACTORY
    _HTTP_FACTORY = factory


def set_vault_factory(factory: Callable[[AppPaths], SecretVault] | None) -> None:
    """替换保险库工厂（测试注入 ``MemoryVault``）；``None`` 恢复 DPAPI/内存降级。"""
    global _VAULT_FACTORY
    _VAULT_FACTORY = factory


def set_browser_opener(opener: Callable[[str], bool] | None) -> None:
    """替换「打开系统浏览器」实现；测试记录 URL，生产用 :mod:`webbrowser`。"""
    global _BROWSER_OPENER
    _BROWSER_OPENER = opener


def set_loopback_factory(factory: Callable[..., LoopbackServer] | None) -> None:
    """替换回环监听器工厂（测试可注入固定端口/假监听器）。"""
    global _LOOPBACK_FACTORY
    _LOOPBACK_FACTORY = factory


def set_clock(clock: Callable[[], float] | None) -> None:
    """替换单调时钟（测试推进轮询间隔 / TTL）。"""
    global _CLOCK
    _CLOCK = clock or time.monotonic


def _browser_opener() -> Callable[[str], bool]:
    return _BROWSER_OPENER or _open_system_browser


def _open_system_browser(url: str) -> bool:
    """打开默认浏览器；任何异常都只返回 False（不阻断登录，URL 仍会下发）。"""
    try:
        import webbrowser

        return bool(webbrowser.open(url, new=2))
    except Exception:  # pragma: no cover - 无桌面环境
        return False


def _loopback_server(*, require_state: bool = False) -> LoopbackServer:
    factory = _LOOPBACK_FACTORY or LoopbackServer
    try:
        return factory(require_state=require_state)
    except TypeError:
        return factory()


def _http() -> httpx.AsyncClient:
    if _HTTP_FACTORY is not None:
        return _HTTP_FACTORY()
    return httpx.AsyncClient(timeout=30.0)


def _vault(paths: AppPaths | None) -> SecretVault:
    resolved = paths or AppPaths()
    if _VAULT_FACTORY is not None:
        return _VAULT_FACTORY(resolved)
    return create_default_vault(resolved)


def get_vault(paths: AppPaths | None = None) -> SecretVault:
    """按当前注入配置返回保险库；供 ``GET /secrets`` 等只读接口复用。"""
    return _vault(paths)


# ---------------------------------------------------------------------------
# 会话
# ---------------------------------------------------------------------------


@dataclass
class LoginSession:
    """一次待完成登录；``device_code`` / ``code_verifier`` 只活在这里。"""

    provider: str
    flow: str
    client_id: str = ""
    device_code: str = ""
    user_code: str = ""
    verification_uri: str = ""
    verification_uri_complete: str = ""
    interval: float = 5.0
    expires_in: int = int(DEFAULT_SESSION_TTL_S)
    code_verifier: str = ""
    state: str = ""
    redirect_uri: str = ""
    authorization_url: str = ""
    endpoints: dict[str, str] = field(default_factory=dict)
    #: 回环 PKCE 的本机监听器；``None`` 表示由外部 redirect_uri 回调。
    loopback: LoopbackServer | None = None
    browser_opened: bool = False
    status: str = "pending"
    error_code: str = ""
    message: str = ""
    next_poll_at: float = 0.0
    expires_at: float = 0.0


_SESSIONS: dict[str, LoginSession] = {}
_SESSIONS_LOCK = threading.Lock()


def reset_sessions() -> None:
    """清空内存会话（生产登出后/测试隔离用）；顺手关掉回环监听器。"""
    with _SESSIONS_LOCK:
        for session in _SESSIONS.values():
            if session.loopback is not None:
                session.loopback.close()
                session.loopback = None
        _SESSIONS.clear()


def _get_session(provider: str) -> LoginSession | None:
    with _SESSIONS_LOCK:
        return _SESSIONS.get(provider)


def _save_session(session: LoginSession) -> None:
    with _SESSIONS_LOCK:
        previous = _SESSIONS.get(session.provider)
        _SESSIONS[session.provider] = session
    if previous is not None and previous is not session and previous.loopback is not None:
        previous.loopback.close()
        previous.loopback = None


def _drop_session(provider: str) -> None:
    with _SESSIONS_LOCK:
        session = _SESSIONS.pop(provider, None)
    if session is not None and session.loopback is not None:
        session.loopback.close()
        session.loopback = None


def _require_spec(provider: str) -> ProviderSpec:
    spec = get_spec(provider)
    if spec is None:
        raise flows.OAuthFlowError(
            "OAUTH_PROVIDER_NOT_FOUND", f"未知的 OAuth 供应商：{provider}", status_code=404
        )
    return spec


# ---------------------------------------------------------------------------
# client_id 解析（provider 自带 / providers.json 覆盖 / 无）
# ---------------------------------------------------------------------------


def read_client_id(spec: ProviderSpec, paths: AppPaths | None = None) -> tuple[str, str]:
    """返回 ``(client_id, source)``；``source`` 为 ``override/section/spec/none``。

    ``spec.client_id_section`` 指向 ``providers.json`` 的顶层小节（如
    ``{"nous_oauth": {"client_id": "..."}}``），便于用户换成自己注册的 client。
    """
    if spec.client_id_section:
        section = ConfigStore(paths).read("providers.json").get(spec.client_id_section)
        data = dict(section) if isinstance(section, Mapping) else {}
        configured = str(data.get("client_id") or "").strip()
        if configured:
            return configured, "section"
    if spec.client_id:
        return spec.client_id, "spec"
    return "", "none"


def resolve_client_id(
    spec: ProviderSpec, paths: AppPaths | None = None, override: str | None = None
) -> tuple[str, str]:
    """显式 override 优先，其次配置小节，最后 spec 内置值。"""
    if override is not None and str(override).strip():
        return str(override).strip(), "override"
    return read_client_id(spec, paths)


# ---------------------------------------------------------------------------
# 凭据 ref 命名
# ---------------------------------------------------------------------------


def _refs(spec: ProviderSpec) -> dict[str, str]:
    prefix = spec.name
    return {
        "access": spec.credential_ref or f"{prefix}:access_token",
        "refresh": f"{prefix}:refresh_token",
        "expires": f"{prefix}:expires_at",
        "provider": f"cred:provider:{spec.provider_id}" if spec.provider_id else "",
    }


def has_credentials(
    provider: str, *, paths: AppPaths | None = None, vault: SecretVault | None = None
) -> bool:
    """vault 里是否有可用凭据（access_token 或 api_key）。"""
    spec = get_spec(provider)
    if spec is None or spec.flow == "unsupported":
        return False
    store = vault or _vault(paths)
    try:
        return store.has(_refs(spec)["access"])
    except Exception:  # pragma: no cover - 保险库异常不谎报就绪
        return False


# ---------------------------------------------------------------------------
# 写 vault / 建 Provider（同步 IO，调用方用 to_thread 包一层）
# ---------------------------------------------------------------------------


def _store_tokens_sync(
    spec: ProviderSpec,
    credentials: Mapping[str, Any],
    *,
    paths: AppPaths | None,
    vault: SecretVault | None,
    now: datetime | None,
) -> dict[str, Any]:
    store = vault or _vault(paths)
    refs = _refs(spec)
    current = now or datetime.now(timezone.utc)

    if spec.credential_kind == "api_key":
        api_key = str(credentials.get("api_key") or credentials.get("access_token") or "")
        if not api_key:
            raise flows.OAuthFlowError("OAUTH_TOKEN_INVALID", f"{spec.label} 没有返回 API Key")
        store.set(refs["access"], api_key)
        if refs["provider"]:
            store.set(refs["provider"], api_key)
        logger.info("oauth.credentials.stored provider=%s kind=api_key", spec.name)
        return {
            "credential_ref": refs["access"],
            "credential_kind": "api_key",
            "expires_at": "",
            "expires_in": 0,
            "has_refresh_token": False,
        }

    access = str(credentials.get("access_token") or "")
    if not access:
        raise flows.OAuthFlowError("OAUTH_TOKEN_INVALID", f"{spec.label} 没有返回 access_token")
    expires_in = flows.normalize_expiry_seconds(credentials.get("expires_in"))
    expires_at = current + timedelta(seconds=expires_in)
    expires_iso = expires_at.isoformat(timespec="seconds")

    store.set(refs["access"], access)
    refresh_token = str(credentials.get("refresh_token") or "")
    if refresh_token:
        store.set(refs["refresh"], refresh_token)
    store.set(refs["expires"], expires_iso)
    if refs["provider"]:
        store.set(refs["provider"], access)
    logger.info(
        "oauth.credentials.stored provider=%s kind=oauth expires_at=%s has_refresh=%s",
        spec.name,
        expires_iso,
        bool(refresh_token),
    )
    return {
        "credential_ref": refs["access"],
        "credential_kind": "oauth",
        "expires_at": expires_iso,
        "expires_in": expires_in,
        "has_refresh_token": bool(refresh_token),
    }


def _provider_type(spec: ProviderSpec) -> str:
    """优先 spec 声明的 ``openai_compatible``。

    TODO(PROVIDER_TYPES)：该类型由另一张卡写进 ``store.py``；合并后自动切过去，
    当前不存在时用 ``openai``（gateway 里两者共用 OpenAI 兼容适配器）。
    """
    return spec.provider_type if spec.provider_type in PROVIDER_TYPES else "openai"


def _ensure_provider_sync(
    spec: ProviderSpec, *, paths: AppPaths | None, vault: SecretVault | None
) -> dict[str, Any]:
    if not spec.provider_id:
        raise flows.OAuthFlowError("OAUTH_PROVIDER_NOT_FOUND", f"{spec.label} 没有 provider 记录定义")
    resolved_paths = paths or AppPaths()
    store = vault or _vault(resolved_paths)
    config = ConfigStore(resolved_paths)
    kind = _provider_type(spec)
    canonical = ProviderStore._validate(
        {
            "id": spec.provider_id,
            "name": spec.provider_name or spec.label,
            "type": kind,
            "base_url": spec.inference_base_url,
            "default_model": "",
            "models": [],
            "enabled": True,
            "timeout_s": 120.0,
        }
    )
    canonical["credential_ref"] = spec.credential_ref
    canonical["credential_kind"] = spec.credential_kind
    created = False

    def mutate(document: dict[str, Any]) -> dict[str, Any]:
        nonlocal created
        items = [
            dict(item)
            for item in (document.get("providers") or [])
            if isinstance(item, Mapping) and item.get("id")
        ]
        for index, item in enumerate(items):
            if str(item.get("id")) != spec.provider_id:
                continue
            item.update(
                {
                    "name": spec.provider_name or spec.label,
                    "type": kind,
                    "base_url": spec.inference_base_url,
                    "credential_ref": spec.credential_ref,
                    "credential_kind": spec.credential_kind,
                }
            )
            items[index] = item
            break
        else:
            items.append(canonical)
            created = True
        document["providers"] = items
        return document

    config.update("providers.json", mutate)
    logger.info("oauth.provider.ready provider=%s id=%s type=%s", spec.name, spec.provider_id, kind)
    return {
        "id": spec.provider_id,
        "name": spec.provider_name or spec.label,
        "type": kind,
        "base_url": spec.inference_base_url,
        "credential_ref": spec.credential_ref,
        "credential_kind": spec.credential_kind,
        "created": created,
    }


async def store_credentials(
    provider: str,
    credentials: Mapping[str, Any],
    *,
    paths: AppPaths | None = None,
    vault: SecretVault | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """写 vault + 建 Provider（两步都在线程池里，避免阻塞事件循环）。"""
    return await asyncio.to_thread(
        store_credentials_sync, provider, credentials, paths=paths, vault=vault, now=now
    )


def store_credentials_sync(
    provider: str,
    credentials: Mapping[str, Any],
    *,
    paths: AppPaths | None = None,
    vault: SecretVault | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """同步版（供 :func:`flows.device_code_flow` 的 ``on_token`` 回调使用）。"""
    spec = _require_spec(provider)
    stored = _store_tokens_sync(spec, credentials, paths=paths, vault=vault, now=now)
    record = _ensure_provider_sync(spec, paths=paths, vault=vault)
    return {"credentials": stored, "provider": record}


async def ensure_provider(
    provider: str, *, paths: AppPaths | None = None, vault: SecretVault | None = None
) -> dict[str, Any]:
    """只确保 Provider 记录存在（不写 token）。"""
    spec = _require_spec(provider)
    return await asyncio.to_thread(_ensure_provider_sync, spec, paths=paths, vault=vault)


# ---------------------------------------------------------------------------
# start / status / callback / logout
# ---------------------------------------------------------------------------


def _public_status(
    spec: ProviderSpec,
    *,
    session: LoginSession | None,
    provider_ready: bool,
    now_s: float,
) -> dict[str, Any]:
    """组装状态响应：**永不包含 device_code / code_verifier / token**。"""
    state = session.status if session else "idle"
    remaining = 0
    if session and session.expires_at:
        remaining = max(0, int(session.expires_at - now_s))
    return {
        "provider": spec.name,
        "label": spec.label,
        "flow": spec.flow,
        "state": state,
        "supported": True,
        "provider_ready": provider_ready,
        "user_code": session.user_code if session else "",
        "verification_uri": session.verification_uri if session else "",
        "verification_uri_complete": session.verification_uri_complete if session else "",
        "expires_in": remaining,
        "interval": int(round(session.interval)) if session else 0,
        "error_code": session.error_code if session else "",
        "message": session.message if session else "",
        "client_id": session.client_id if session else read_client_id(spec)[0],
        "browser_opened": session.browser_opened if session else False,
        "risk_note": spec.risk_note,
    }


def _close_loopback(session: LoginSession) -> None:
    if session.loopback is not None:
        session.loopback.close()
        session.loopback = None


async def _exchange_loopback(
    spec: ProviderSpec,
    session: LoginSession,
    code: str,
    *,
    paths: AppPaths | None,
    vault: SecretVault | None,
    http_client: httpx.AsyncClient | None,
) -> None:
    """用回调 code 换凭据并落 vault；只修改传入的 session。"""
    owned = http_client is None
    client = http_client or _http()
    try:
        result = await flows.complete_loopback_flow(
            spec,
            code=code,
            code_verifier=session.code_verifier,
            redirect_uri=session.redirect_uri,
            client_id=session.client_id,
            http_client=client,
        )
    finally:
        if owned:
            await client.aclose()
    credentials = result.get("credentials") or {"api_key": result.get("api_key", "")}
    await store_credentials(spec.name, credentials, paths=paths, vault=vault)


async def _apply_loopback_callback(
    spec: ProviderSpec,
    session: LoginSession,
    callback: LoopbackCallback,
    *,
    paths: AppPaths | None,
    vault: SecretVault | None,
    http_client: httpx.AsyncClient | None,
    now_s: float,
) -> dict[str, Any]:
    """把浏览器回调推进成终态：state 不匹配 / 拒绝 / 成功换 token。"""
    _close_loopback(session)
    state_ok = bool(session.state) and secrets.compare_digest(
        (callback.state or "").encode("utf-8"), (session.state or "").encode("utf-8")
    )
    if callback.error == "invalid_state":
        session.status = "error"
        session.error_code = "OAUTH_STATE_MISMATCH"
        session.message = "回调 state 与会话不匹配（可能是 CSRF），已丢弃授权码"
    elif callback.error == "access_denied":
        session.status = "denied"
        session.error_code = "OAUTH_ACCESS_DENIED"
        session.message = "用户在授权页拒绝了本次登录"
    elif callback.error:
        session.status = "error"
        session.error_code = "OAUTH_CALLBACK_FAILED"
        session.message = f"{spec.label} 回调返回错误（{callback.error}）"
    elif not callback.code:
        session.status = "error"
        session.error_code = "OAUTH_CALLBACK_MISSING_CODE"
        session.message = "回调缺少授权码"
    elif (callback.state and not state_ok) or not callback.state:
        # 监听器已经挡过一次；这里再做一次防御性校验（code 回调必须带 state）。
        session.status = "error"
        session.error_code = "OAUTH_STATE_MISMATCH"
        session.message = "回调 state 与会话不匹配（可能是 CSRF），已丢弃授权码"
    else:
        try:
            await _exchange_loopback(
                spec,
                session,
                callback.code,
                paths=paths,
                vault=vault,
                http_client=http_client,
            )
        except flows.OAuthFlowError as exc:
            session.status = "denied" if exc.code == "OAUTH_ACCESS_DENIED" else "error"
            session.error_code = exc.code
            session.message = exc.message
        else:
            session.status = "authorized"
            session.error_code = ""
            session.message = ""
            logger.info("oauth.callback.authorized provider=%s", spec.name)
    _save_session(session)
    return _public_status(
        spec,
        session=session,
        provider_ready=await asyncio.to_thread(
            has_credentials, spec.name, paths=paths, vault=vault
        ),
        now_s=now_s,
    )


async def login_start(
    provider: str,
    *,
    paths: AppPaths | None = None,
    vault: SecretVault | None = None,
    http_client: httpx.AsyncClient | None = None,
    client_id: str | None = None,
    redirect_uri: str = "",
) -> dict[str, Any]:
    """发起登录：设备码返回 ``user_code``；PKCE 返回 ``authorization_url``。"""
    spec = _require_spec(provider)
    if spec.flow == "unsupported":
        return {
            "provider": spec.name,
            "label": spec.label,
            "flow": spec.flow,
            "state": "unsupported",
            "supported": False,
            "provider_ready": await asyncio.to_thread(has_credentials, spec.name, paths=paths, vault=vault),
            "reason": spec.unsupported_reason,
            "risk_note": spec.risk_note,
        }

    now_s = _CLOCK()
    resolved_client_id, source = resolve_client_id(spec, paths, client_id)
    if spec.flow == "device_code" and not resolved_client_id:
        raise flows.OAuthFlowError(
            "OAUTH_CONFIG_MISSING", f"{spec.label} 需要提供 client_id", status_code=400
        )

    if spec.flow == "device_code":
        endpoints: dict[str, str] = {}
        owned = http_client is None
        client = http_client or _http()
        try:
            endpoints = await flows.resolve_endpoints(spec, http_client=client)
            started = await flows.start_device_flow(
                spec,
                client_id=resolved_client_id,
                http_client=client,
                endpoints=endpoints,
            )
        finally:
            if owned:
                await client.aclose()
        session = LoginSession(
            provider=spec.name,
            flow=spec.flow,
            client_id=resolved_client_id,
            device_code=str(started["device_code"]),
            user_code=str(started["user_code"]),
            verification_uri=str(started["verification_uri"]),
            verification_uri_complete=str(started["verification_uri_complete"]),
            interval=float(started["interval"]),
            expires_in=int(started["expires_in"]),
            code_verifier=str(started["code_verifier"]),
            state=str(started["state"]),
            endpoints=endpoints,
            status="pending",
            next_poll_at=now_s + float(started["interval"]),
            expires_at=now_s + float(started["expires_in"]),
        )
        _save_session(session)
        logger.info(
            "oauth.login.start provider=%s flow=device_code client_id=%s source=%s",
            spec.name,
            resolved_client_id,
            source,
        )
        payload = _public_status(
            spec,
            session=session,
            provider_ready=await asyncio.to_thread(
                has_credentials, spec.name, paths=paths, vault=vault
            ),
            now_s=now_s,
        )
        payload["client_id_source"] = source
        return payload

    # ---- loopback PKCE ----
    # 没有显式 redirect_uri 时自己起 127.0.0.1 随机端口监听器（浏览器授权后跳回）。
    listener: LoopbackServer | None = None
    if redirect_uri:
        callback = redirect_uri
    else:
        listener = _loopback_server(require_state=True)
        try:
            callback = await listener.start()
        except OSError as exc:
            raise flows.OAuthFlowError(
                "OAUTH_LOOPBACK_FAILED",
                f"{spec.label} 无法监听本地回环端口（{type(exc).__name__}）",
                status_code=502,
            ) from exc
    try:
        began = flows.begin_loopback_flow(
            spec, redirect_uri=callback, client_id=resolved_client_id
        )
    except Exception:
        if listener is not None:
            listener.close()
        raise
    if listener is not None:
        listener.expect_state(str(began["state"]))
    session = LoginSession(
        provider=spec.name,
        flow=spec.flow,
        client_id=resolved_client_id,
        code_verifier=str(began["code_verifier"]),
        state=str(began["state"]),
        redirect_uri=callback,
        authorization_url=str(began["authorization_url"]),
        loopback=listener,
        interval=0.0,
        expires_in=int(DEFAULT_SESSION_TTL_S),
        status="pending",
        expires_at=now_s + DEFAULT_SESSION_TTL_S,
    )
    if listener is not None:
        session.browser_opened = await asyncio.to_thread(
            _browser_opener(), session.authorization_url
        )
    _save_session(session)
    logger.info(
        "oauth.login.start provider=%s flow=loopback_pkce client_id=%s loopback=%s browser_opened=%s",
        spec.name,
        resolved_client_id or "(none)",
        listener.port if listener is not None else 0,
        session.browser_opened,
    )
    payload = _public_status(
        spec,
        session=session,
        provider_ready=await asyncio.to_thread(has_credentials, spec.name, paths=paths, vault=vault),
        now_s=now_s,
    )
    payload["authorization_url"] = session.authorization_url
    payload["redirect_uri"] = session.redirect_uri
    # OAuth 的 CSRF nonce 单独叫 callback_state，``state`` 永远是流程状态。
    payload["callback_state"] = session.state
    return payload


async def login_status(
    provider: str,
    *,
    paths: AppPaths | None = None,
    vault: SecretVault | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """查询状态；设备码按 ``interval`` 至多前进一步，回环流程收取浏览器回调。"""
    spec = _require_spec(provider)
    if spec.flow == "unsupported":
        return {
            "provider": spec.name,
            "label": spec.label,
            "flow": spec.flow,
            "state": "unsupported",
            "supported": False,
            "provider_ready": False,
            "reason": spec.unsupported_reason,
            "risk_note": spec.risk_note,
        }

    session = _get_session(spec.name)
    now_s = _CLOCK()
    ready = await asyncio.to_thread(has_credentials, spec.name, paths=paths, vault=vault)

    if session is None:
        return _public_status(spec, session=None, provider_ready=ready, now_s=now_s)
    if session.status in ("authorized", "expired", "denied", "error"):
        return _public_status(spec, session=session, provider_ready=ready, now_s=now_s)
    if session.expires_at and now_s >= session.expires_at:
        session.status = "expired"
        session.error_code = (
            "OAUTH_DEVICE_EXPIRED" if session.flow == "device_code" else "OAUTH_CALLBACK_TIMEOUT"
        )
        session.message = "登录等待已超时，请重新发起"
        _close_loopback(session)
        _save_session(session)
        return _public_status(spec, session=session, provider_ready=ready, now_s=now_s)
    if session.flow == "loopback_pkce":
        if session.loopback is not None:
            callback = session.loopback.poll()
            if callback is not None:
                return await _apply_loopback_callback(
                    spec,
                    session,
                    callback,
                    paths=paths,
                    vault=vault,
                    http_client=http_client,
                    now_s=now_s,
                )
        return _public_status(spec, session=session, provider_ready=ready, now_s=now_s)
    if now_s < session.next_poll_at:
        return _public_status(spec, session=session, provider_ready=ready, now_s=now_s)

    owned = http_client is None
    client = http_client or _http()
    try:
        result = await flows.poll_device_flow(
            spec,
            device_code=session.device_code,
            client_id=session.client_id,
            code_verifier=session.code_verifier,
            endpoints=session.endpoints,
            interval=session.interval,
            http_client=client,
        )
    finally:
        if owned:
            await client.aclose()

    if result["state"] == "authorized":
        try:
            await store_credentials(
                spec.name, result["tokens"] or {}, paths=paths, vault=vault
            )
        except flows.OAuthFlowError as exc:
            session.status = "error"
            session.error_code = exc.code
            session.message = exc.message
            _save_session(session)
            return _public_status(spec, session=session, provider_ready=ready, now_s=now_s)
        session.status = "authorized"
        session.error_code = ""
        session.message = ""
        _save_session(session)
        logger.info("oauth.login.authorized provider=%s", spec.name)
        return _public_status(
            spec,
            session=session,
            provider_ready=await asyncio.to_thread(
                has_credentials, spec.name, paths=paths, vault=vault
            ),
            now_s=now_s,
        )

    if result["state"] in ("expired", "denied"):
        session.status = str(result["state"])
        session.error_code = str(result["code"])
        session.message = str(result["message"])
        _save_session(session)
        return _public_status(spec, session=session, provider_ready=ready, now_s=now_s)

    # pending / 瞬时错误：保留 pending，下一次按 interval 再试。
    session.interval = float(result["interval"])
    session.next_poll_at = now_s + session.interval
    session.error_code = str(result["code"] or "")
    session.message = str(result["message"] or "")
    _save_session(session)
    return _public_status(spec, session=session, provider_ready=ready, now_s=now_s)


async def complete_callback(
    provider: str,
    *,
    code: str,
    state: str = "",
    paths: AppPaths | None = None,
    vault: SecretVault | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """回环 PKCE 回调：校验 ``state`` → 换凭据 → 写 vault → 建 Provider。"""
    spec = _require_spec(provider)
    if spec.flow != "loopback_pkce":
        raise flows.OAuthFlowError(
            "OAUTH_FLOW_MISMATCH", f"{spec.label} 不是回环 PKCE 流程", status_code=400
        )
    session = _get_session(spec.name)
    if session is None:
        raise flows.OAuthFlowError(
            "OAUTH_SESSION_NOT_FOUND", f"没有进行中的 {spec.label} 登录，请先 start", status_code=400
        )
    now_s = _CLOCK()
    if session.expires_at and now_s >= session.expires_at:
        session.status = "expired"
        session.error_code = "OAUTH_CALLBACK_TIMEOUT"
        _save_session(session)
        raise flows.OAuthFlowError(
            "OAUTH_CALLBACK_TIMEOUT", "登录等待已超时，请重新发起", status_code=400
        )
    if session.state and state != session.state:
        raise flows.OAuthFlowError(
            "OAUTH_STATE_MISMATCH", "回调 state 与会话不匹配（可能是 CSRF）", status_code=400
        )

    _close_loopback(session)
    await _exchange_loopback(
        spec,
        session,
        code,
        paths=paths,
        vault=vault,
        http_client=http_client,
    )
    session.status = "authorized"
    session.error_code = ""
    session.message = ""
    _save_session(session)
    logger.info("oauth.callback.authorized provider=%s", spec.name)
    return _public_status(
        spec,
        session=session,
        provider_ready=await asyncio.to_thread(has_credentials, spec.name, paths=paths, vault=vault),
        now_s=now_s,
    )


def _clear_sync(
    spec: ProviderSpec, *, paths: AppPaths | None, vault: SecretVault | None
) -> list[str]:
    store = vault or _vault(paths)
    refs = _refs(spec)
    cleared: list[str] = []
    for ref in (refs["access"], refs["refresh"], refs["expires"], refs["provider"]):
        if not ref:
            continue
        try:
            if store.delete(ref):
                cleared.append(ref)
        except Exception:  # pragma: no cover - 单个 ref 失败不阻断登出
            continue
    return cleared


async def clear_credentials(
    provider: str, *, paths: AppPaths | None = None, vault: SecretVault | None = None
) -> list[str]:
    """删除该 provider 的全部 vault ref（不删 Provider 记录）。"""
    spec = _require_spec(provider)
    return await asyncio.to_thread(_clear_sync, spec, paths=paths, vault=vault)


async def logout(
    provider: str, *, paths: AppPaths | None = None, vault: SecretVault | None = None
) -> dict[str, Any]:
    """登出：清 vault + 清内存会话，返回被删掉的 ref 列表。"""
    spec = _require_spec(provider)
    cleared = await clear_credentials(provider, paths=paths, vault=vault)
    _drop_session(spec.name)
    return {
        "provider": spec.name,
        "label": spec.label,
        "logged_out": True,
        "cleared": cleared,
        "provider_ready": False,
    }


# ---------------------------------------------------------------------------
# 刷新
# ---------------------------------------------------------------------------


async def refresh_credentials(
    provider: str,
    *,
    paths: AppPaths | None = None,
    vault: SecretVault | None = None,
    http_client: httpx.AsyncClient | None = None,
    now: datetime | None = None,
    skew_s: float | None = None,
) -> dict[str, Any]:
    """到期前 ``spec.refresh_skew_s``（可覆盖）秒自动刷新；失败**返回错误码而不抛**。"""
    spec = _require_spec(provider)
    store = vault or _vault(paths)
    base = {
        "provider": spec.name,
        "refreshed": False,
        "has_token": False,
        "provider_ready": False,
        "expires_at": "",
        "code": "",
        "message": "",
    }
    if spec.flow == "unsupported" or not spec.supports_refresh:
        return {
            **base,
            "has_token": await asyncio.to_thread(has_credentials, spec.name, paths=paths, vault=vault),
            "provider_ready": await asyncio.to_thread(
                has_credentials, spec.name, paths=paths, vault=vault
            ),
            "code": "OAUTH_REFRESH_UNSUPPORTED",
            "message": f"{spec.label} 不支持 refresh_token",
        }

    refs = _refs(spec)
    if not await asyncio.to_thread(has_credentials, spec.name, paths=paths, vault=vault):
        return {**base, "code": "OAUTH_NO_TOKEN", "message": "尚未登录"}

    expires_raw = ""
    try:
        if await asyncio.to_thread(store.has, refs["expires"]):
            expires_raw = await asyncio.to_thread(store.get, refs["expires"])
    except Exception:
        expires_raw = ""
    expires_at = _parse_expires(expires_raw)
    current = now or datetime.now(timezone.utc)
    skew = float(spec.refresh_skew_s if skew_s is None else skew_s)

    if expires_at is not None and (expires_at - current).total_seconds() > skew:
        return {
            **base,
            "has_token": True,
            "provider_ready": True,
            "expires_at": expires_raw,
        }

    try:
        refresh_token = (
            await asyncio.to_thread(store.get, refs["refresh"])
            if await asyncio.to_thread(store.has, refs["refresh"])
            else ""
        )
    except Exception:
        refresh_token = ""
    if not refresh_token:
        return {
            **base,
            "has_token": True,
            "provider_ready": True,
            "expires_at": expires_raw,
            "code": "OAUTH_REFRESH_FAILED",
            "message": "缺少 refresh_token，需要重新登录",
        }

    owned = http_client is None
    client = http_client or _http()
    try:
        endpoints = await flows.resolve_endpoints(spec, http_client=client)
        client_id, _ = resolve_client_id(spec, paths)
        tokens = await flows.refresh(
            spec,
            refresh_token,
            client_id=client_id,
            endpoints=endpoints,
            http_client=client,
        )
    except flows.OAuthFlowError as exc:
        logger.warning("oauth.refresh.failed provider=%s code=%s", spec.name, exc.code)
        return {
            **base,
            "has_token": True,
            "provider_ready": True,
            "expires_at": expires_raw,
            "code": "OAUTH_REFRESH_FAILED",
            "message": exc.message,
        }
    finally:
        if owned:
            await client.aclose()

    stored = await asyncio.to_thread(
        _store_tokens_sync, spec, tokens, paths=paths, vault=store, now=current
    )
    return {
        **base,
        "refreshed": True,
        "has_token": True,
        "provider_ready": True,
        "expires_at": stored["expires_at"],
    }


def _parse_expires(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
