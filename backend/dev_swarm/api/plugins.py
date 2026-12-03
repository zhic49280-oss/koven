"""Swarm 插件 REST 适配层（P3 / T3.5）。

路由（全部挂在 ``/api/v1``）：

- ``GET    /plugins``                    已安装插件列表（含非法 manifest 的 ``valid=false``）
- ``POST   /plugins/install``            从本地目录或 zip 安装（默认安装后启用）
- ``POST   /plugins/{plugin_id}/enable`` 启用（写 ``config/plugins.json``）
- ``POST   /plugins/{plugin_id}/disable``禁用
- ``DELETE /plugins/{plugin_id}``        卸载（移出启用列表并删除目录）

错误语义：未知插件 → **404** ``PLUGIN_NOT_FOUND``；id / manifest / 引用文件非法 →
**422** 结构化 code；重复安装 → **409** ``PLUGIN_EXISTS``。

分层（ARCHITECTURE §2.2）：本层只做 HTTP 映射与线程隔离，**禁止**文件读写；全部扫描、
校验、复制与落盘在 :mod:`dev_swarm.core.plugins`。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, TypeVar

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from dev_swarm.core.plugins import PluginError, PluginManager

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["plugins"])

T = TypeVar("T")


class PluginInfo(BaseModel):
    """单个插件：manifest 摘要 + 启用/有效状态；非法 manifest 带 ``error``。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    version: str
    description: str
    author: str
    enabled: bool
    valid: bool
    error: dict[str, Any] | None = None
    path: str
    skills: list[str]
    prompts: list[str]
    mcp: list[dict[str, Any]]
    mcp_count: int


class PluginInstallIn(BaseModel):
    """安装请求体：``path`` 可以是本地目录或 ``.zip``。"""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=2_000)
    enable: bool = True
    overwrite: bool = False


class PluginDeletedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    deleted: bool


def _http_error(exc: PluginError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_dict())


async def _call(fn: Callable[[PluginManager], T]) -> T:
    """在 worker 线程执行同步核心逻辑（每请求自建 manager，读取最新磁盘状态）。"""

    def work() -> T:
        return fn(PluginManager())

    return await asyncio.to_thread(work)


@router.get("/plugins", response_model=list[PluginInfo])
async def list_plugins() -> list[dict[str, Any]]:
    """列出全部已安装插件（非法 manifest 也会出现，便于界面提示修复）。"""
    return await _call(lambda manager: manager.list_plugins())


@router.post("/plugins/install", response_model=PluginInfo, status_code=201)
async def install_plugin(payload: PluginInstallIn) -> dict[str, Any]:
    """安装本地目录 / zip：校验 → 复制 → 注册 →（``enable=true`` 时）启用。"""
    try:
        return await _call(
            lambda manager: manager.install(
                payload.path,
                overwrite=payload.overwrite,
                enable=payload.enable,
            )
        )
    except PluginError as exc:
        raise _http_error(exc) from exc


@router.post("/plugins/{plugin_id}/enable", response_model=PluginInfo)
async def enable_plugin(plugin_id: str) -> dict[str, Any]:
    """启用插件（幂等）：写入 ``config/plugins.json`` 的 enabled 列表。"""
    try:
        return await _call(lambda manager: manager.set_enabled(plugin_id, True))
    except PluginError as exc:
        raise _http_error(exc) from exc


@router.post("/plugins/{plugin_id}/disable", response_model=PluginInfo)
async def disable_plugin(plugin_id: str) -> dict[str, Any]:
    """禁用插件（幂等）：不再把它的 skills / MCP 注入运行时。"""
    try:
        return await _call(lambda manager: manager.set_enabled(plugin_id, False))
    except PluginError as exc:
        raise _http_error(exc) from exc


@router.delete("/plugins/{plugin_id}", response_model=PluginDeletedOut)
async def uninstall_plugin(plugin_id: str) -> dict[str, Any]:
    """卸载插件：移出启用列表并删除 ``plugins/<id>/`` 目录。"""
    try:
        return await _call(lambda manager: manager.uninstall(plugin_id))
    except PluginError as exc:
        raise _http_error(exc) from exc
