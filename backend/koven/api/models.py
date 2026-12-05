"""模型窗口元数据 REST（api 层，只做映射，不发网络请求）。

- ``GET /api/v1/models/meta``：查本地目录；查不到返回 ``context_window: null``
  与 ``reason: "unknown"``（不编默认窗口）；
- ``POST /api/v1/models/refresh``：触发采集。网络调用在
  :mod:`koven.providers.model_metadata`（第 1 层），本层只负责组装 provider 目标
  并把每个 provider / 来源的失败原因原样带回。
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from koven.providers import model_metadata
from koven.providers.store import ProviderStore
from koven.storage import model_catalog

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["models"])


class ModelsRefreshIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: ``endpoint`` = 供应商 /models；``models-dev`` = models.dev 注册表；``all`` = 两者。
    source: Literal["endpoint", "models-dev", "all"] = "all"
    #: 只刷新一个 provider（省略 = 全部已配置且启用的）。
    provider: str = ""


def _find_in_any_base(provider_id: str, model: str) -> dict[str, Any] | None:
    """未给 base_url 时按 provider/model 在目录里找唯一一条（多 base 取最新）。"""

    prefix = f"{provider_id}/{model}@"
    matches = [
        record
        for key, record in model_catalog.load().items()
        if key.startswith(prefix)
    ]
    if not matches:
        return None
    return max(matches, key=lambda item: str(item.get("verified_at") or ""))


@router.get("/models/meta")
def get_model_meta(
    provider: str = Query(..., min_length=1, description="provider id，如 openai"),
    model: str = Query(..., min_length=1, description="模型名，如 gpt-4o"),
    base_url: str = Query("", description="供应商 base_url（省略则跨 base_url 查找）"),
) -> dict[str, Any]:
    """返回真实窗口；未知模型一律 ``null``，不补默认值。"""

    provider_id = provider.strip()
    model_name = model.strip()
    if base_url.strip():
        record = model_catalog.lookup(provider_id, model_name, base_url)
    else:
        record = _find_in_any_base(provider_id, model_name)
    if record is None:
        return {"context_window": None, "reason": "unknown"}
    return {
        "context_window": record["context_window"],
        "source": record["source"],
        "verified_at": record["verified_at"],
    }


@router.post("/models/refresh")
def refresh_models(payload: ModelsRefreshIn | None = None) -> dict[str, Any]:
    """采集并写入模型窗口；返回每个 provider / 来源的真实更新数与失败原因。"""

    body = payload or ModelsRefreshIn()
    store = ProviderStore()
    configs = store.configs()
    targets = model_metadata.targets_from_configs(configs, store.vault)

    if body.provider:
        provider_id = body.provider.strip()
        if not any(config.id == provider_id for config in configs):
            raise HTTPException(
                status_code=404,
                detail={"code": "PROVIDER_NOT_FOUND", "message": f"供应商 {provider_id} 不存在"},
            )
        targets = [target for target in targets if target.id == provider_id]
        if not targets:
            return {
                "updated": 0,
                "providers": [],
                "sources": [],
                "errors": [
                    {
                        "provider": provider_id,
                        "source": body.source,
                        "reason": "该供应商没有 base_url，或类型不支持端点采集（cli_agent / cli_worker）",
                    }
                ],
            }

    if not targets:
        return {"updated": 0, "providers": [], "errors": [], "sources": []}
    return model_metadata.refresh(targets, body.source)
