"""供应商配置与真实连接测试 REST（05 P3-02 第 6 项）。

- GET/POST/PUT/DELETE ``/api/v1/providers``：元数据进 ``providers.json``，Key 进 DPAPI；
- POST ``/providers/{id}/test``：真发 ``max_tokens=1`` 探针，返回真实延迟与 HTTP 错误码；
- GET ``/providers/{id}/models``：真实请求供应商模型列表端点。

本层只做 HTTP 映射：配置读写在 :mod:`dev_swarm.providers.store`（同步，走线程），
网络调用在 :mod:`dev_swarm.providers.gateway`（async）。
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from dev_swarm.providers.errors import LLMError
from dev_swarm.providers.gateway import LLMGateway
from dev_swarm.providers.presets import PresetError, get_preset, load_presets
from dev_swarm.providers.store import ProviderStore, ProviderStoreError

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["providers"])


class ProviderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = Field(default=None, max_length=64)
    name: str | None = None
    type: str = Field(default="openai")
    base_url: str = ""
    default_model: str = ""
    models: list[str] = Field(default_factory=list)
    enabled: bool = True
    fallback_provider_id: str = ""
    fallback_model: str = ""
    timeout_s: float = 120.0
    input_rate: float | None = None
    output_rate: float | None = None
    #: 08 §2.1：凭据种类（api_key / oauth_device / oauth_cli_import）与自定义保险库引用。
    credential_kind: str = "api_key"
    credential_ref: str = ""
    api_key: str | None = Field(default=None, repr=False)


class ProviderOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    type: str
    base_url: str
    default_model: str
    models: list[str]
    enabled: bool
    fallback_provider_id: str
    fallback_model: str
    timeout_s: float
    extra_headers: dict[str, str] = Field(default_factory=dict)
    credential_kind: str = "api_key"
    credential_ref: str = ""
    has_key: bool


class ProviderPresetOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    group: str
    protocol: str
    base_url: str
    models: list[str]
    api_key_prefix: str = ""
    docs_url: str = ""
    key_label: str = ""
    local: bool = False
    notes: str = ""
    key_header: str = ""


class PresetGroupOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    label: str


class ProviderPresetsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    groups: list[PresetGroupOut]
    presets: list[ProviderPresetOut]


class ProviderFromPresetIn(BaseModel):
    """只贴 Key 即可建供应商；高级区可覆盖 base_url / 模型。"""

    model_config = ConfigDict(extra="forbid")
    preset_id: str = Field(min_length=1, max_length=64)
    api_key: str | None = Field(default=None, max_length=8_192, repr=False)
    base_url: str | None = None
    model: str | None = None


class ProviderFromPresetOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: ProviderOut
    test: "ProviderTestOut"


class ProviderTestOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    provider_id: str
    model: str
    latency_ms: int
    status_code: int | None = None
    error_code: str = ""
    message: str = ""
    preview: str = ""
    usage: dict[str, int] = Field(default_factory=dict)


class ProviderModelsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_id: str
    models: list[str]


class ApiErrorDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    message: str
    hint: str = ""


def _store() -> ProviderStore:
    return ProviderStore()


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient()


def _recorder():
    """探针也落一行 llm_requests（purpose=probe），失败同样留痕。"""
    from dev_swarm.core.db import SwarmDB

    def record(**row: Any) -> Any:
        with SwarmDB() as database:
            return database.add_llm_request(**row)

    return record


def _gateway(store: ProviderStore, client: httpx.AsyncClient) -> LLMGateway:
    return LLMGateway(store.configs(), vault=store.vault, http_client=client, recorder=_recorder())


def _fail(exc: ProviderStoreError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    )


async def _with_store(action):
    def work():
        return action(_store())
    return await asyncio.to_thread(work)


@router.get("/providers", response_model=list[ProviderOut])
async def list_providers() -> list[ProviderOut]:
    records = await _with_store(lambda store: store.list())
    return [ProviderOut(**record) for record in records]


@router.post("/providers", response_model=ProviderOut, status_code=201)
async def create_provider(payload: ProviderIn) -> ProviderOut:
    data = payload.model_dump(exclude={"api_key"})
    try:
        record = await _with_store(lambda store: store.create(data, payload.api_key))
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    return ProviderOut(**record)


@router.put("/providers/{provider_id}", response_model=ProviderOut)
async def update_provider(provider_id: str, payload: ProviderIn) -> ProviderOut:
    data = payload.model_dump(exclude={"api_key", "id"})
    try:
        record = await _with_store(lambda store: store.update(provider_id, data, payload.api_key))
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    return ProviderOut(**record)


@router.delete("/providers/{provider_id}")
async def delete_provider(provider_id: str) -> dict[str, Any]:
    try:
        deleted = await _with_store(lambda store: store.delete(provider_id))
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    return {"id": provider_id, "deleted": deleted}


@router.post("/providers/{provider_id}/test", response_model=ProviderTestOut)
async def test_provider(provider_id: str, model: str = "") -> ProviderTestOut:
    store = await _with_store(lambda item: item)
    try:
        store.get(provider_id)
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    client = _client()
    gateway = _gateway(store, client)
    try:
        result = await gateway.probe(provider_id, model)
    finally:
        await gateway.aclose()
    return ProviderTestOut(**result)


@router.get("/providers/presets", response_model=ProviderPresetsOut)
async def list_provider_presets() -> ProviderPresetsOut:
    """返回预设目录（含分组），供「添加提供方」列表直接渲染。"""

    catalog = await asyncio.to_thread(load_presets)
    return ProviderPresetsOut(
        presets=[ProviderPresetOut(**preset.to_dict()) for preset in catalog.presets],
        groups=[dict(group) if isinstance(group, dict) else {"id": str(group), "label": str(group)} for group in catalog.groups],
    )


class FromPresetIn(BaseModel):
    """按预设创建提供方：用户只需给 preset_id + key（本地端点可不给）。"""

    preset_id: str
    api_key: str | None = None
    base_url: str | None = None
    model: str | None = None
    name: str | None = None


@router.post("/providers/from-preset", response_model=ProviderOut, status_code=201)
async def create_provider_from_preset(payload: FromPresetIn) -> ProviderOut:
    try:
        preset = await asyncio.to_thread(get_preset, payload.preset_id)
    except PresetError as exc:
        raise HTTPException(status_code=404, detail={"code": "PRESET_NOT_FOUND", "message": str(exc)}) from exc

    base_url = (payload.base_url or preset.base_url or "").strip()
    if not base_url:
        raise HTTPException(
            status_code=400,
            detail={"code": "BASE_URL_REQUIRED", "message": "该预设需要填写 base_url"},
        )
    model = (payload.model or preset.default_model or "").strip()
    if not model:
        raise HTTPException(
            status_code=400,
            detail={"code": "MODEL_REQUIRED", "message": "该预设需要填写模型名"},
        )

    data: dict[str, Any] = {
        "id": payload.preset_id,
        "name": (payload.name or preset.name).strip(),
        "type": preset.protocol,
        "base_url": base_url.rstrip("/"),
        "models": [model],
        "enabled": True,
    }
    try:
        record = await _with_store(lambda store: store.create(data, payload.api_key or None))
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    return ProviderOut(**record)


@router.get("/providers/{provider_id}/models", response_model=ProviderModelsOut)
async def provider_models(provider_id: str) -> ProviderModelsOut:
    store = await _with_store(lambda item: item)
    try:
        store.get(provider_id)
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    gateway = _gateway(store, _client())
    try:
        models = await gateway.list_models(provider_id)
    except LLMError as exc:
        raise HTTPException(
            status_code=502 if exc.code.value == "UPSTREAM_5XX" else 400,
            detail={"code": exc.code.value, "message": str(exc), "provider_id": provider_id},
        ) from exc
    finally:
        await gateway.aclose()
    return ProviderModelsOut(provider_id=provider_id, models=models)
