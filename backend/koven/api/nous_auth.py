"""Nous Portal 专用登录路由（兼容早期卡片契约）。

通用引擎在 :mod:`koven.api.oauth`（``/api/v1/oauth/{provider}/...``）；
本模块只把 ``/api/v1/nous/login/*`` 三个路径映射到同一个 ``nous`` provider，
保证旧前端/旧测试不改也能用。**不新增逻辑**，``device_code`` 同样只留在内存。

``nous`` 现在走真实 RFC 8628 设备码（client_id=hermes-cli，scope=inference:invoke，
风险由用户勾选 ``accept_risk`` 后自担）：

- ``POST /api/v1/nous/login/start``  → user_code + verification_uri + risk_note
- ``GET  /api/v1/nous/login/status`` → pending|authorized|expired|denied|error
- ``POST /api/v1/nous/logout``       → 删三个 ``nous:*`` ref
"""

from __future__ import annotations

from fastapi import APIRouter

from koven.api.oauth import (
    OAuthLogoutOut,
    OAuthStartIn,
    OAuthStartOut,
    OAuthStatusOut,
    fail,
    require_risk_consent,
    start_out,
    status_out,
)
from koven.providers.oauth import flows
from koven.providers.oauth import service

__all__ = ["router"]

router = APIRouter(prefix="/api/v1/nous", tags=["oauth"])

PROVIDER = "nous"


@router.post("/login/start", response_model=OAuthStartOut)
async def nous_login_start(payload: OAuthStartIn | None = None) -> OAuthStartOut:
    body = payload or OAuthStartIn()
    try:
        require_risk_consent(PROVIDER, body.accept_risk)
        result = await service.login_start(PROVIDER, client_id=body.client_id)
    except flows.OAuthFlowError as exc:
        raise fail(exc) from exc
    return start_out(result)


@router.get("/login/status", response_model=OAuthStatusOut)
async def nous_login_status() -> OAuthStatusOut:
    try:
        result = await service.login_status(PROVIDER)
    except flows.OAuthFlowError as exc:
        raise fail(exc) from exc
    return status_out(result)


@router.post("/logout", response_model=OAuthLogoutOut)
async def nous_logout() -> OAuthLogoutOut:
    try:
        result = await service.logout(PROVIDER)
    except flows.OAuthFlowError as exc:
        raise fail(exc) from exc
    return OAuthLogoutOut(**result)
