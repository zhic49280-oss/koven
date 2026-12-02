"""本机配置只读导入 REST（P4-06）。

- ``GET  /api/v1/import/sources``  扫描 Hermes / Claude / Cursor 已知路径（只读）
- ``POST /api/v1/import/apply``    用户确认后写入 Swarm 自己的 MCP 配置

源文件永远只读；扫描结果包含检测到的路径与条目数，UI 必须展示后再确认。
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from dev_swarm.integrations.config_import import apply_import, scan_sources, source_payload
from dev_swarm.integrations.mcp_client import MCPClientError

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["imports"])


class ImportApplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=64)
    item_ids: list[str] = Field(min_length=1, max_length=200)


@router.get("/import/sources")
async def list_import_sources() -> dict[str, Any]:
    """只读扫描；没有配置也不报错，返回 ``detected=false``。"""

    def work() -> dict[str, Any]:
        return {"sources": [source_payload(item) for item in scan_sources()]}

    return await asyncio.to_thread(work)


@router.post("/import/apply")
async def apply_import_source(payload: ImportApplyIn) -> dict[str, Any]:
    """写入确认过的条目；源文件不会被修改（再次扫描仍可导出）。"""

    def work() -> dict[str, Any]:
        return {"imported": apply_import(payload.source_id, payload.item_ids)}

    try:
        result = await asyncio.to_thread(work)
    except MCPClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_dict()) from exc
    result["count"] = len(result["imported"])
    return result
