"""生图 REST 适配层（Nous 订阅托管：FAL / Krea / Nous Portal）。

- ``GET  /api/v1/image/models``   三个后端的模型目录 + 各自真实就绪状态（目录只含真实 model id）；
- ``GET  /api/v1/image/config``   当前生图 provider / backend / model（``config/image_gen.json`` 真实值）；
- ``PUT  /api/v1/image/config``   切 provider / backend / model（不认识的后端/模型直接 501，不落配置）；
- ``POST /api/v1/image/generate`` 真实调用对应网关生成图片（HTTP 全 mock 可测）。

契约：

1. **不编图片/模型**：网关没返回图片 URL → ``MANAGED_IMAGE_EMPTY``；目录外的 model id →
   ``IMAGE_MODEL_UNSUPPORTED``（501），绝不回落到别的后端假装成功；
2. **未接线要说清楚**：没有 Nous 登录态 → ``MANAGED_NO_TOKEN``（400）；
   选了目录里没有的后端/模型 → 501，并给出可用选项；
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

__all__ = ["router", "IMAGE_CONFIG_FILE", "SUPPORTED_PROVIDERS"]

router = APIRouter(prefix="/api/v1", tags=["image"])

#: 生图配置落点（ConfigStore 白名单文件）：
#: ``{"provider": "nous", "backend": "fal"|"krea"|"portal", "model": "<catalog id>"}``。
IMAGE_CONFIG_FILE = "image_gen.json"

#: 已接线的生图 provider；``""`` 表示未选择（按 nous 处理，未登录即报无 token）。
SUPPORTED_PROVIDERS: tuple[str, ...] = ("nous",)


class ImageConfigIn(BaseModel):
    """``PUT /image/config`` 请求体：只允许改 provider / backend / model。"""

    model_config = ConfigDict(extra="forbid")

    provider: str | None = Field(default=None, max_length=32)
    backend: str | None = Field(default=None, max_length=32)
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


def _supported_backends() -> list[str]:
    return [
        name
        for name, meta in managed_tools.IMAGE_BACKENDS.items()
        if bool(meta.get("supported"))
    ]


def _selection(config: dict[str, Any]) -> tuple[str, str, str]:
    """``(provider, backend, model)``：模型 id 所属后端优先，其次配置的 backend，最后 ``fal``。

    模型是唯一真相：配置里 ``model`` 能推出后端时以它为准，避免「切了 frozen backend、
    模型却属于另一个后端」的静默错配。
    """

    provider = str(config.get("provider") or "").strip().lower() or "nous"
    stored_model = str(config.get("model") or "").strip()
    stored_backend = str(config.get("backend") or "").strip().lower()
    model_backend = NousManagedTools.image_model_backend(stored_model)
    backend = model_backend or (
        stored_backend if stored_backend in managed_tools.IMAGE_BACKENDS else "fal"
    )
    model = (
        stored_model
        if stored_model and model_backend == backend
        else managed_tools.image_default_model(backend)
    )
    return provider, backend, model


def _status_payload(config: dict[str, Any], managed: NousManagedTools) -> dict[str, Any]:
    provider, backend, model = _selection(config)
    status = managed.image_status()
    backends = status["backends"]
    token_present = managed.ready()
    backend_supported = bool((backends.get(backend) or {}).get("supported"))
    wired = provider in SUPPORTED_PROVIDERS and token_present and backend_supported
    if provider not in SUPPORTED_PROVIDERS:
        reason = "PROVIDER_UNSUPPORTED"
    elif not token_present:
        reason = "NO_TOKEN"
    elif not backend_supported:
        reason = "BACKEND_UNSUPPORTED"
    else:
        reason = ""
    catalog = managed.image_catalog()
    return {
        "provider": provider,
        "provider_selected": str(config.get("provider") or "").strip().lower(),
        "backend": backend,
        "backend_selected": str(config.get("backend") or "").strip().lower(),
        "model": model,
        "default_model": managed_tools.DEFAULT_IMAGE_MODEL,
        "default_models": dict(managed_tools.DEFAULT_IMAGE_MODELS),
        "models": catalog,
        "catalog_source": "builtin" if catalog else "none",
        "supported_backends": _supported_backends(),
        "ready": wired,
        "token_present": token_present,
        "reason": reason,
        "backends": backends,
        "hint": "" if wired else _hint_for(reason),
    }


def _hint_for(reason: str) -> str:
    if reason == "NO_TOKEN":
        return "先在设置里登录 Nous Portal（/api/v1/nous/login/start），或改用自带 Key 的模型服务。"
    if reason == "PROVIDER_UNSUPPORTED":
        return "当前只接了 Nous 订阅（provider=nous）的 FAL / Krea / Portal 三条生图通道。"
    if reason == "BACKEND_UNSUPPORTED":
        return "该后端尚未接线；请选 backend=fal / krea / portal 的模型。"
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
    """模型目录 + 真实就绪状态（目录来自内置真实 id，不联网编造模型）。"""

    def work() -> dict[str, Any]:
        vault = get_search_vault()
        return _status_payload(_config(), build_managed_client(vault))

    return await asyncio.to_thread(work)


@router.get("/image/config")
async def get_image_config() -> dict[str, Any]:
    """当前生图 provider / backend / model（读 ``config/image_gen.json`` 的真实值）。"""

    def work() -> dict[str, Any]:
        vault = get_search_vault()
        return _status_payload(_config(), build_managed_client(vault))

    return await asyncio.to_thread(work)


@router.put("/image/config")
async def put_image_config(payload: ImageConfigIn) -> dict[str, Any]:
    """切生图 provider / backend / model；不认识的后端或模型一律 501，且不落配置。"""

    def work() -> dict[str, Any]:
        vault = get_search_vault()
        provider = (payload.provider or "").strip().lower()
        if provider and provider not in SUPPORTED_PROVIDERS:
            raise HTTPException(
                status_code=501,
                detail=ImageErrorDetail(
                    code="IMAGE_PROVIDER_UNSUPPORTED",
                    message=f"生图 provider {provider} 尚未接线",
                    hint="当前只支持 provider=nous（Nous 订阅的 FAL / Krea / Portal 网关）。",
                ).model_dump(),
            )
        backend = (payload.backend or "").strip().lower()
        if backend and (
            backend not in managed_tools.IMAGE_BACKENDS
            or not managed_tools.IMAGE_BACKENDS[backend].get("supported")
        ):
            raise HTTPException(
                status_code=501,
                detail=ImageErrorDetail(
                    code="MANAGED_BACKEND_UNSUPPORTED",
                    message=f"生图后端 {backend} 尚未接线",
                    hint="已接线的后端：" + ", ".join(_supported_backends()),
                ).model_dump(),
            )
        model = (payload.model or "").strip()
        model_backend = ""
        if model:
            model_backend = NousManagedTools.image_model_backend(model)
            if not model_backend:
                raise HTTPException(
                    status_code=501,
                    detail=ImageErrorDetail(
                        code="IMAGE_MODEL_UNSUPPORTED",
                        message=f"生图模型 {model} 不在真实目录里",
                        hint="从 GET /api/v1/image/models 的 models 里选一个。",
                    ).model_dump(),
                )
            if not managed_tools.IMAGE_BACKENDS[model_backend].get("supported"):
                raise HTTPException(
                    status_code=501,
                    detail=ImageErrorDetail(
                        code="MANAGED_BACKEND_UNSUPPORTED",
                        message=f"模型 {model} 需要 {model_backend} 后端，尚未接线",
                        hint="已接线的后端：" + ", ".join(_supported_backends()),
                    ).model_dump(),
                )
            if backend and model_backend != backend:
                raise HTTPException(
                    status_code=400,
                    detail=ImageErrorDetail(
                        code="IMAGE_BACKEND_MISMATCH",
                        message=f"模型 {model} 属于 {model_backend} 后端，与请求的 backend={backend} 不一致",
                        hint=f"backend 留空（按模型推断）或改成 {model_backend}。",
                    ).model_dump(),
                )

        def mutate(data: dict[str, Any]) -> dict[str, Any]:
            updated = dict(data)
            if payload.provider is not None:
                updated["provider"] = provider
            if model:
                # 模型所属后端是唯一真相：顺手对齐配置里的 backend。
                updated["model"] = model
                updated["backend"] = model_backend
            elif backend:
                updated["backend"] = backend
                current = str(updated.get("model") or "").strip()
                if NousManagedTools.image_model_backend(current) != backend:
                    updated["model"] = managed_tools.image_default_model(backend)
            return updated

        config = ConfigStore(AppPaths()).update(IMAGE_CONFIG_FILE, mutate)
        return _status_payload(config, build_managed_client(vault))

    return await asyncio.to_thread(work)


@router.post("/image/generate")
async def generate_image(payload: ImageGenerateIn) -> dict[str, Any]:
    """真实调用托管网关生图；无 token/无权益/无图片一律结构化错误，不编图片。"""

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
                code="MANAGED_NO_TOKEN",
                message="生图通道未接线：未登录 Nous Portal（nous:access_token 不存在）",
                hint="先登录 Nous Portal，或在 /api/v1/image/config 里选择已接线的后端。",
            ).model_dump(),
        )
    _, _, selected = _selection(config)
    model = str(payload.model or "").strip() or selected
    try:
        result = await managed.generate_image(
            payload.prompt, model=model, aspect_ratio=payload.aspect_ratio
        )
    except ManagedToolError as exc:
        raise _http_error(exc) from exc
    return {"ok": True, **result}
