"""统一 OAuth 登录 REST（device_code / loopback PKCE）。

回环流程由后端在 ``127.0.0.1:随机端口`` 起监听器并打开系统浏览器；前端只轮询
``status``，不接触 ``code`` / token。

- ``GET  /api/v1/oauth/providers``          列出注册表（含 unsupported 及原因）
- ``POST /api/v1/oauth/{provider}/start``   发起登录
- ``GET  /api/v1/oauth/{provider}/status``  查询状态（设备码流程每次至多前进一步）
- ``POST /api/v1/oauth/{provider}/callback`` 回环 PKCE 回调换凭据
- ``POST /api/v1/oauth/{provider}/logout``  清 vault + 内存会话

安全契约：``device_code`` / ``code_verifier`` / 任何 token 都**不出现在**响应里；
``start`` 必须带 ``accept_risk=true``（默认 false 会被 400 拒绝），响应回显
:class:`ProviderSpec.risk_note`（中文合规/费用提示，B-D7）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from koven.providers.catalog import build_catalog
from koven.providers.oauth import PROVIDER_SPECS, flows
from koven.providers.oauth import service

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["oauth"])


class OAuthStartIn(BaseModel):
    """可选覆盖项：``client_id`` 便于用户换自己注册的 client；``redirect_uri`` 给 PKCE。

    ``accept_risk`` 是**必须显式勾选**的合规确认：默认 ``False``，用户未读并确认
    ``risk_note`` 之前，后端直接拒绝启用订阅登录（B-D7）。
    """

    model_config = ConfigDict(extra="forbid")
    client_id: str | None = Field(default=None, max_length=200)
    redirect_uri: str = Field(default="", max_length=2_000)
    accept_risk: bool = False


class OAuthStartOut(BaseModel):
    """发起登录的响应；**没有** device_code / code_verifier。"""

    model_config = ConfigDict(extra="forbid")
    provider: str
    label: str
    flow: str
    state: str
    supported: bool
    provider_ready: bool
    user_code: str = ""
    verification_uri: str = ""
    verification_uri_complete: str = ""
    expires_in: int = 0
    interval: int = 0
    client_id: str = ""
    client_id_source: str = ""
    authorization_url: str = ""
    redirect_uri: str = ""
    callback_state: str = ""
    browser_opened: bool = False
    reason: str = ""
    risk_note: str = ""


class OAuthStatusOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str
    label: str
    flow: str
    state: str
    supported: bool
    provider_ready: bool
    user_code: str = ""
    verification_uri: str = ""
    verification_uri_complete: str = ""
    expires_in: int = 0
    interval: int = 0
    error_code: str = ""
    message: str = ""
    client_id: str = ""
    reason: str = ""
    risk_note: str = ""


class OAuthCallbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=4_000)
    state: str = Field(default="", max_length=200)


class OAuthLogoutOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str
    label: str
    logged_out: bool
    cleared: list[str]
    provider_ready: bool


class ProviderCatalogOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str
    label: str
    flow: str
    supported: bool
    reason: str = ""
    #: 订阅登录的条款/费用风险；界面必须在用户勾选确认前展示（B-D7）。
    risk_note: str = ""


class ApiErrorDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    message: str


def fail(exc: flows.OAuthFlowError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.as_dict())


def require_risk_consent(provider: str, accept_risk: bool) -> None:
    """未显式确认 ``risk_note`` 时拒绝启用订阅登录（默认关闭，B-D7）。

    unsupported / 未知 provider 不在这里拦：前者不发起登录，后者交给 service 返回 404。
    """

    spec = PROVIDER_SPECS.get(provider.strip().lower()) if isinstance(provider, str) else None
    if spec is None or spec.flow == "unsupported":
        return
    if not accept_risk:
        raise flows.OAuthFlowError(
            "OAUTH_RISK_UNCONFIRMED",
            f"{spec.label}：启用前必须阅读并确认风险提示（accept_risk=true）",
            status_code=400,
        )


def start_out(payload: dict[str, Any]) -> OAuthStartOut:
    """把 service 的 dict 收窄成显式模型（多余字段一律丢弃，杜绝 device_code 外泄）。"""
    return OAuthStartOut(
        provider=payload["provider"],
        label=payload["label"],
        flow=payload["flow"],
        state=payload["state"],
        supported=bool(payload.get("supported", True)),
        provider_ready=bool(payload.get("provider_ready", False)),
        user_code=payload.get("user_code", ""),
        verification_uri=payload.get("verification_uri", ""),
        verification_uri_complete=payload.get("verification_uri_complete", ""),
        expires_in=int(payload.get("expires_in", 0)),
        interval=int(payload.get("interval", 0)),
        client_id=payload.get("client_id", ""),
        client_id_source=payload.get("client_id_source", ""),
        authorization_url=payload.get("authorization_url", ""),
        redirect_uri=payload.get("redirect_uri", ""),
        callback_state=payload.get("callback_state", ""),
        browser_opened=bool(payload.get("browser_opened", False)),
        reason=payload.get("reason", ""),
        risk_note=payload.get("risk_note", ""),
    )


def status_out(payload: dict[str, Any]) -> OAuthStatusOut:
    return OAuthStatusOut(
        provider=payload["provider"],
        label=payload["label"],
        flow=payload["flow"],
        state=payload["state"],
        supported=bool(payload.get("supported", True)),
        provider_ready=bool(payload.get("provider_ready", False)),
        user_code=payload.get("user_code", ""),
        verification_uri=payload.get("verification_uri", ""),
        verification_uri_complete=payload.get("verification_uri_complete", ""),
        expires_in=int(payload.get("expires_in", 0)),
        interval=int(payload.get("interval", 0)),
        error_code=payload.get("error_code", ""),
        message=payload.get("message", ""),
        client_id=payload.get("client_id", ""),
        reason=payload.get("reason", ""),
        risk_note=payload.get("risk_note", ""),
    )


@router.get("/providers/catalog")
async def list_provider_catalog() -> list[dict[str, Any]]:
    """**唯一事实源**：提供方 / 官方 CLI / API Key 的统一目录。

    前端三个页面（提供方、登录与订阅、工具与密钥的订阅组）都只渲染这一份，
    不再各自维护清单——真机 2026-12-05：同一 Codex 在三处三种状态。
    ``supported=false`` 的条目**不会出现**在这里（列表里不可点的行等于制造信息）。
    """

    return [entry.public() for entry in build_catalog()]


@router.get("/oauth/providers", response_model=list[ProviderCatalogOut])
async def list_oauth_providers() -> list[ProviderCatalogOut]:
    """注册表快照：supported=false 的条目带原因，前端据此禁用按钮。"""
    return [
        ProviderCatalogOut(
            provider=spec.name,
            label=spec.label,
            flow=spec.flow,
            supported=spec.flow != "unsupported",
            reason=spec.unsupported_reason,
            risk_note=spec.risk_note,
        )
        for spec in PROVIDER_SPECS.values()
    ]


@router.post("/oauth/{provider}/start", response_model=OAuthStartOut)
async def start_oauth(provider: str, payload: OAuthStartIn | None = None) -> OAuthStartOut:
    body = payload or OAuthStartIn()
    try:
        require_risk_consent(provider, body.accept_risk)
        result = await service.login_start(
            provider,
            client_id=body.client_id,
            redirect_uri=body.redirect_uri,
        )
    except flows.OAuthFlowError as exc:
        raise fail(exc) from exc
    return start_out(result)


@router.get("/oauth/{provider}/status", response_model=OAuthStatusOut)
async def oauth_status(provider: str) -> OAuthStatusOut:
    try:
        result = await service.login_status(provider)
    except flows.OAuthFlowError as exc:
        raise fail(exc) from exc
    return status_out(result)


@router.post("/oauth/{provider}/callback", response_model=OAuthStatusOut)
async def oauth_callback(provider: str, payload: OAuthCallbackIn) -> OAuthStatusOut:
    try:
        result = await service.complete_callback(provider, code=payload.code, state=payload.state)
    except flows.OAuthFlowError as exc:
        raise fail(exc) from exc
    return status_out(result)


@router.post("/oauth/{provider}/logout", response_model=OAuthLogoutOut)
async def oauth_logout(provider: str) -> OAuthLogoutOut:
    try:
        result = await service.logout(provider)
    except flows.OAuthFlowError as exc:
        raise fail(exc) from exc
    return OAuthLogoutOut(**result)


__all__ += ["SUPPORTED_PROVIDERS"]
