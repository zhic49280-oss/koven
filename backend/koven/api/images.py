"""生图 REST 适配层（Nous 订阅托管 / FAL 网关）。

- ``GET  /api/v1/image/models``   模型目录 + 网关就绪状态（目录只含真实 FAL 模型）；
- ``GET  /api/v1/image/config``   当前生图后端选择（``config/image_gen.json`` 真实值）；
- ``PUT  /api/v1/image/config``   写后端/模型（未接线的后端直接 501，不落配置）；
- ``POST /api/v1/image/generate`` 真实调用网关生成图片（HTTP 全 mock 可测）。

契约：

1. **不编图片**：网关没返回图片 URL 时返回 ``MANAGED_IMAGE_EMPTY``，绝不回占位图/假链接；
2. **未接线要说清楚**：没有 Nous 登录态 → ``IMAGE_NOT_WIRED``（400）；选了 Krea/Portal
   这类尚未接入的后端 → ``MANAGED_BACKEND_UNSUPPORTED``（501），并给出可用选项；
3. **权益不预判**：本地只校验 token；付费/额度由网关在请求时回 402/403，
   映射成 ``MANAGED_NOT_ENTITLED``（403）。

分区：本层只做 HTTP 映射；HTTP/网关细节在 :mod:`koven.integrations.managed_tools`。
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from koven.api.search import build_managed_client, get_search_vault
from koven.integrations import managed_tools
from koven.integrations.managed_tools import ManagedToolError, NousManagedTools
from koven.storage.config_store import ConfigStore
from koven.storage.paths import AppPaths

__all__ = ["router", "IMAGE_CONFIG_FILE"]

router = APIRouter(prefix="/api/v1", tags=["image"])

#: 生图配置落点（ConfigStore 白名单文件）：``{"provider": "nous", "model": "<fal id>"}``。
IMAGE_CONFIG_FILE = "image_gen.json"

#: 已接线的生图 provider；``""`` 表示未选择（按 nous 处理，未登录即报未接线）。
SUPPORTED_PROVIDERS: tuple[str, ...] = ("nous",)


class ImageConfigIn(BaseModel):
    """``PUT /image/config`` 请求体：只允许改 provider / model。"""

    model_config = ConfigDict(extra="forbid")

    provider: str | None = Field(default=None, max_length=32)
    model: str | None = Field(default=None, max_length=200)


class ImageGenerateIn(BaseModel):
    """``POST /image/generate`` 请求体。"""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=4_000)
    model: str = Field(default="", max_length=200)
    aspect_ratio: str = Field(default="", pattern="^(|landscape|square|portrait)$")


class ImageErrorDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    hint: str = ""
    upstream_status: int | None = None


def _config() -> dict[str, Any]:
    return ConfigStore(AppPaths()).read(IMAGE_CONFIG_FILE)


def _selected_model(config: dict[str, Any]) -> str:
    """生效模型：配置里的 ``model``；没配就用目录默认值（目录为空则空串）。"""

    raw = str(config.get("model") or "").strip()
    return raw or managed_tools.DEFAULT_IMAGE_MODEL


def _status_payload(config: dict[str, Any], managed: NousManagedTools) -> dict[str, Any]:
    provider = str(config.get("provider") or "").strip().lower()
    effective = provider or "nous"  # 未选择时默认走 Nous 订阅
    token_present = managed.ready()
    model = _selected_model(config)
    backend = managed.image_model_backend(model) if model else ""
    backend_supported = bool(managed_tools.IMAGE_BACKENDS.get(backend, {}).get("supported"))
    wired = effective in SUPPORTED_PROVIDERS and token_present and backend_supported
    if effective not in SUPPORTED_PROVIDERS:
        reason = "PROVIDER_UNSUPPORTED"
    elif not token_present:
        reason = "NO_TOKEN"
    elif not backend_supported:
        reason = "BACKEND_UNSUPPORTED"
    else:
        reason = ""
    catalog = managed.image_catalog()
    return {
        "provider": effective,
        "provider_selected": provider,
        "model": model,
        "default_model": managed_tools.DEFAULT_IMAGE_MODEL,
        "models": catalog,
        "catalog_source": "builtin-fal" if catalog else "none",
        "ready": wired,
        "token_present": token_present,
        "reason": reason,
        "backends": managed.image_status()["backends"],
        "hint": "" if wired else _hint_for(reason),
    }


def _hint_for(reason: str) -> str:
    if reason == "NO_TOKEN":
        return "先在设置里登录 Nous Portal（/api/v1/nous/login/start），或改用自带 Key 的模型服务。"
    if reason == "PROVIDER_UNSUPPORTED":
        return "当前只接了 Nous 订阅（provider=nous）的 FAL 网关；其它 provider 尚未接线。"
    if reason == "BACKEND_UNSUPPORTED":
        return "当前只接了 FAL 后端的模型；请选 catalog 里 backend=fal 的模型。"
    return ""


def _http_error(exc: ManagedToolError) -> HTTPException:
    return HTTPException(
        status_code=exc.api_status,
        detail=ImageErrorDetail(
            code=exc.code,
            message=exc.message,
            hint=exc.hint,
            upstream_status=exc.http_status,
        ).model_dump(),
    )


@router.get("/image/models")
async def list_image_models() -> dict[str, Any]:
    """模型目录 + 真实就绪状态（目录来自内置 FAL 目录，不联网编造模型）。"""

    def work() -> dict[str, Any]:
        vault = get_search_vault()
        return _status_payload(_config(), build_managed_client(vault))

    return await asyncio.to_thread(work)


@router.get("/image/config")
async def get_image_config() -> dict[str, Any]:
    """当前生图后端选择（读 ``config/image_gen.json`` 的真实值）。"""

    def work() -> dict[str, Any]:
        vault = get_search_vault()
        return _status_payload(_config(), build_managed_client(vault))

    return await asyncio.to_thread(work)


@router.put("/image/config")
async def put_image_config(payload: ImageConfigIn) -> dict[str, Any]:
    """写生图后端/模型；未接线的 provider 一律 501，且不落配置。"""

    def work() -> dict[str, Any]:
        vault = get_search_vault()
        managed = build_managed_client(vault)
        provider = (payload.provider or "").strip().lower()
        if provider and provider not in SUPPORTED_PROVIDERS:
            raise HTTPException(
                status_code=501,
                detail=ImageErrorDetail(
                    code="IMAGE_PROVIDER_UNSUPPORTED",
                    message=f"生图 provider {provider} 尚未接线",
                    hint="当前只支持 provider=nous（Nous 订阅的 FAL 网关）。",
                ).model_dump(),
            )
        model = (payload.model or "").strip()
        if model:
            backend = managed.image_model_backend(model)
            if not managed_tools.IMAGE_BACKENDS.get(backend, {}).get("supported"):
                raise HTTPException(
                    status_code=501,
                    detail=ImageErrorDetail(
                        code="MANAGED_BACKEND_UNSUPPORTED",
                        message=f"模型 {model} 需要 {backend} 后端，本轮未接线",
                        hint="换成 backend=fal 的模型（见 /api/v1/image/models）。",
                    ).model_dump(),
                )

        def mutate(data: dict[str, Any]) -> dict[str, Any]:
            updated = dict(data)
            if payload.provider is not None:
                updated["provider"] = provider
            if payload.model is not None:
                updated["model"] = model
            return updated

        config = ConfigStore(AppPaths()).update(IMAGE_CONFIG_FILE, mutate)
        return _status_payload(config, managed)

    return await asyncio.to_thread(work)


@router.post("/image/generate")
async def generate_image(payload: ImageGenerateIn) -> dict[str, Any]:
    """真实调用托管网关生图；无登录态/无权益/无图片一律结构化错误，不编图片。"""

    config = await asyncio.to_thread(_config)
    provider = str(config.get("provider") or "").strip().lower()
    if provider and provider not in SUPPORTED_PROVIDERS:
        raise HTTPException(
            status_code=501,
            detail=ImageErrorDetail(
                code="IMAGE_PROVIDER_UNSUPPORTED",
                message=f"生图 provider {provider} 尚未接线",
                hint="当前只支持 provider=nous。",
            ).model_dump(),
        )
    vault = get_search_vault()
    managed = build_managed_client(vault)
    if not managed.ready():
        raise HTTPException(
            status_code=400,
            detail=ImageErrorDetail(
                code="IMAGE_NOT_WIRED",
                message="生图通道未接线：未登录 Nous Portal（nous:access_token 不存在）",
                hint="先登录 Nous Portal，或在 /api/v1/image/config 里选择已接线的后端。",
            ).model_dump(),
        )
    model = str(payload.model or "").strip() or _selected_model(config)
    try:
        result = await managed.generate_image(
            payload.prompt, model=model, aspect_ratio=payload.aspect_ratio
        )
    except ManagedToolError as exc:
        raise _http_error(exc) from exc
    return {"ok": True, **result}
