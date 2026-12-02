"""Nous Portal 适配器：把通用 OAuth 引擎包装成 ``nous`` 的便捷入口。

通用实现见 :mod:`dev_swarm.providers.oauth`：

- :mod:`registry` 的 ``PROVIDER_SPECS["nous"]`` 存 client_id / scope / 端点 /
  推理 base_url / 刷新提前量；
- :mod:`flows` 是协议无关的 device_code / refresh；
- :mod:`service` 负责内存会话、vault 与自动建 Provider。

本模块只保留 Nous 的对外函数名（早期卡片契约）与合规文案，**不含协议逻辑**；
``device_code`` / ``code_verifier`` 永远不会出现在任何 API 响应里。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import httpx

from ..storage.paths import AppPaths
from .oauth import flows
from .oauth import service
from .oauth.registry import PROVIDER_SPECS
from .vault import SecretVault, mask_secret

__all__ = [
    "ACCESS_REF",
    "DEFAULT_CLIENT_ID",
    "DEFAULT_SCOPE",
    "DEVICE_CODE_PATH",
    "EXPIRES_REF",
    "INFERENCE_BASE_URL",
    "NOUS_PROVIDER_ID",
    "PORTAL_BASE_URL",
    "REFRESH_REF",
    "REFRESH_SKEW_S",
    "RISK_NOTE",
    "TOKEN_PATH",
    "NousLoginError",
    "clear_tokens",
    "ensure_nous_provider",
    "has_access_token",
    "parse_expires_at",
    "poll_once",
    "poll_token",
    "read_oauth_config",
    "refresh_if_needed",
    "resolve_client_id",
    "start_device_login",
    "store_tokens",
]

#: Nous 的 spec（数据都在 registry，本模块只做别名，便于旧导入继续工作）。
NOUS_SPEC = PROVIDER_SPECS["nous"]
PROVIDER = NOUS_SPEC.name

PORTAL_BASE_URL = "https://portal.nousresearch.com"
DEVICE_CODE_PATH = "/api/oauth/device/code"
TOKEN_PATH = "/api/oauth/token"
INFERENCE_BASE_URL = NOUS_SPEC.inference_base_url
DEFAULT_CLIENT_ID = NOUS_SPEC.client_id
DEFAULT_SCOPE = NOUS_SPEC.scope
REFRESH_SKEW_S = NOUS_SPEC.refresh_skew_s
NOUS_PROVIDER_ID = NOUS_SPEC.provider_id
ACCESS_REF = NOUS_SPEC.credential_ref
REFRESH_REF = f"{PROVIDER}:refresh_token"
EXPIRES_REF = f"{PROVIDER}:expires_at"
RISK_NOTE = NOUS_SPEC.risk_note

#: 兼容别名：协议层错误类型（含 ``code`` / ``message`` / ``status_code``）。
NousLoginError = flows.OAuthFlowError


def read_oauth_config(paths: AppPaths | None = None) -> dict[str, str]:
    """读 ``providers.json`` 的 ``nous_oauth`` 段（仅 client_id，不含密钥）。"""
    client_id, source = service.read_client_id(NOUS_SPEC, paths)
    return {"client_id": client_id, "source": source}


def resolve_client_id(
    paths: AppPaths | None = None, override: str | None = None
) -> tuple[str, str]:
    """``(client_id, source)``：显式参数 > ``nous_oauth.client_id`` > ``hermes-cli``。"""
    return service.resolve_client_id(NOUS_SPEC, paths, override)


async def start_device_login(
    client_id: str | None = None,
    *,
    paths: AppPaths | None = None,
    http_client: httpx.AsyncClient | None = None,
    scope: str = DEFAULT_SCOPE,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """申请设备码（``device_code`` 只留在后端会话；API 层不会下发）。"""
    resolved, source = resolve_client_id(paths, client_id)
    owned = http_client is None
    client = http_client or httpx.AsyncClient(timeout=timeout_s)
    try:
        endpoints = await flows.resolve_endpoints(NOUS_SPEC, http_client=client)
        started = await flows.start_device_flow(
            NOUS_SPEC,
            client_id=resolved,
            http_client=client,
            endpoints=endpoints,
        )
    finally:
        if owned:
            await client.aclose()
    return {**started, "client_id_source": source, "scope": scope}


async def poll_once(
    device_code: str,
    client_id: str | None = None,
    *,
    interval: float = 5.0,
    paths: AppPaths | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """单次换 token（不 sleep）；``slow_down`` 会把 interval 抬 5s。"""
    resolved, _ = resolve_client_id(paths, client_id)
    return await flows.poll_device_flow(
        NOUS_SPEC,
        device_code=device_code,
        client_id=resolved,
        interval=interval,
        http_client=http_client,
    )


async def poll_token(
    device_code: str,
    client_id: str | None = None,
    timeout: float | None = None,
    *,
    expires_in: float | None = None,
    interval: float = 5.0,
    paths: AppPaths | None = None,
    http_client: httpx.AsyncClient | None = None,
    vault: SecretVault | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    clock: Callable[[], float] | None = None,
) -> dict[str, Any]:
    """有界轮询：成功即写 vault + 建 Provider；超时/拒绝抛 :class:`NousLoginError`。"""
    resolved, _ = resolve_client_id(paths, client_id)
    result = await flows.device_code_flow(
        NOUS_SPEC,
        device_code=device_code,
        client_id=resolved,
        timeout=timeout,
        expires_in=expires_in,
        interval=interval,
        http_client=http_client,
        sleep=sleep,
        clock=clock,
    )
    saved = service.store_credentials_sync(PROVIDER, result["tokens"], paths=paths, vault=vault)
    return {
        "state": "authorized",
        "attempts": result["attempts"],
        "client_id": resolved,
        **saved["credentials"],
        "provider": saved["provider"],
    }


def store_tokens(
    tokens: dict[str, Any],
    *,
    paths: AppPaths | None = None,
    vault: SecretVault | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """写 ``nous:*`` 三个 ref 并确保 ``Nous Portal`` 记录存在。"""
    saved = service.store_credentials_sync(PROVIDER, tokens, paths=paths, vault=vault, now=now)
    return saved["credentials"]


def parse_expires_at(value: str | None) -> datetime | None:
    """解析 ``nous:expires_at``（ISO-8601）；坏值返回 ``None``。"""
    return service._parse_expires(value)  # noqa: SLF001 - 同层工具复用


async def refresh_if_needed(
    *,
    paths: AppPaths | None = None,
    vault: SecretVault | None = None,
    http_client: httpx.AsyncClient | None = None,
    now: datetime | None = None,
    skew_s: float = REFRESH_SKEW_S,
) -> dict[str, Any]:
    """过期前刷新；失败返回 ``NOUS_REFRESH_FAILED`` 而不抛异常（旧 Nous 契约）。"""
    result = await service.refresh_credentials(
        PROVIDER, paths=paths, vault=vault, http_client=http_client, now=now, skew_s=skew_s
    )
    mapped = {
        "OAUTH_REFRESH_FAILED": "NOUS_REFRESH_FAILED",
        "OAUTH_NO_TOKEN": "NOUS_NO_TOKEN",
    }
    if result.get("code") in mapped:
        result["code"] = mapped[result["code"]]
    return result


async def ensure_nous_provider(
    *, paths: AppPaths | None = None, vault: SecretVault | None = None
) -> dict[str, Any]:
    """只确保 ``Nous Portal`` 的 Provider 记录存在（不写 token）。"""
    return await service.ensure_provider(PROVIDER, paths=paths, vault=vault)


async def clear_tokens(
    *, paths: AppPaths | None = None, vault: SecretVault | None = None
) -> list[str]:
    """删 ``nous:*`` 三个 ref 与同步的 ``cred:provider:nous-portal``。"""
    return await service.clear_credentials(PROVIDER, paths=paths, vault=vault)


def has_access_token(
    *, paths: AppPaths | None = None, vault: SecretVault | None = None
) -> bool:
    """vault 里是否已有 Nous access_token（``provider_ready`` 判据）。"""
    return service.has_credentials(PROVIDER, paths=paths, vault=vault)


#: 日志脱敏别名（旧代码可能 import）。
def mask(value: str) -> str:  # pragma: no cover - 仅日志工具
    return mask_secret(value)
