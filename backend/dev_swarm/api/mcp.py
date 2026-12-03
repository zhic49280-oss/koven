"""MCP 配置中心 REST（05 P4-01）。

- ``GET    /api/v1/mcp/catalog``              精选目录 + 实时运行时探测 + 已安装标记
- ``GET    /api/v1/mcp/servers``              Swarm 专属 Server 列表（env 只有键名/引用）
- ``POST   /api/v1/mcp/servers``              手动新增（env 明文立刻进 DPAPI）
- ``PUT    /api/v1/mcp/servers/{id}``         覆盖更新
- ``DELETE /api/v1/mcp/servers/{id}``         删除并清理凭据引用
- ``POST   /api/v1/mcp/servers/{id}/test``    真实 ``initialize + tools/list``，返回工具数与延迟
- ``POST   /api/v1/mcp/servers/{id}/enable``  启用（只改本地注册状态，**不 spawn 进程**）
- ``POST   /api/v1/mcp/servers/{id}/disable`` 禁用（同上；列表里 ``enabled=false``）
- ``POST   /api/v1/mcp/servers/{id}/install`` 从目录一键安装：先探测运行时 → **真连一次**
                                              → 成功才落盘；high risk 必须 ``confirm=true``

分层：本层只做 HTTP 映射；协议/配置/凭据在 :mod:`dev_swarm.integrations.mcp_client`，
目录与运行时探测在 :mod:`dev_swarm.integrations.mcp_catalog`。所有阻塞调用都走
``asyncio.to_thread``，绝不阻塞事件循环。
"""

from __future__ import annotations

import asyncio
import re
import threading
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from dev_swarm.integrations import mcp_catalog
from dev_swarm.integrations.mcp_catalog import CatalogEntry
from dev_swarm.integrations.mcp_client import (
    MCPClientError,
    MCPConfigError,
    MCPConfirmRequired,
    RISK_LEVELS,
    delete_server,
    get_server,
    load_servers,
    probe_server,
    public_record,
    upsert_server,
    validate_server_id,
)
from dev_swarm.providers.vault import create_default_vault

__all__ = ["router", "set_mcp_vault_factory"]

router = APIRouter(prefix="/api/v1", tags=["mcp"])

#: 测试/组合根可替换的凭据工厂；生产默认按 ``DEV_SWARM_HOME`` 构建 DPAPI 保险库。
_VAULT_LOCK = threading.Lock()
_VAULT_FACTORY: Any = None


def set_mcp_vault_factory(factory: Any) -> None:
    """替换凭据工厂（测试注入 ``MemoryVault``）；``None`` 恢复生产 DPAPI。"""
    global _VAULT_FACTORY
    with _VAULT_LOCK:
        _VAULT_FACTORY = factory


def _vault() -> Any:
    factory = _VAULT_FACTORY
    if factory is not None:
        return factory()
    return create_default_vault()


class ServerIn(BaseModel):
    """新增/更新 MCP Server 的请求体（``extra='forbid'`` 拒绝拼错字段）。"""

    model_config = ConfigDict(extra="forbid")

    id: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=120)
    description: str = Field(default="", max_length=2_000)
    command: str = Field(min_length=1, max_length=500)
    args: list[str] = Field(default_factory=list, max_length=50)
    cwd: str = Field(default="", max_length=1_000)
    enabled: bool = True
    risk_level: str = Field(default="medium")
    env: dict[str, str] = Field(default_factory=dict)
    remove_env: list[str] = Field(default_factory=list, max_length=50)
    confirm: bool = False


class InstallIn(BaseModel):
    """一键安装请求体：高风险条目必须 ``confirm=true``。"""

    model_config = ConfigDict(extra="forbid")

    confirm: bool = False
    env: dict[str, str] = Field(default_factory=dict)


class ApiErrorDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    hint: str = ""


_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(text: str) -> str:
    slug = _SLUG_RE.sub("-", text.strip().lower()).strip("-")
    return slug[:64] or "mcp-server"


def _http_error(exc: MCPClientError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_dict())


def _not_found(server_id: str) -> HTTPException:
    return HTTPException(
        status_code=404,
        detail=ApiErrorDetail(
            code="MCP_SERVER_NOT_FOUND",
            message=f"未找到 MCP Server：{server_id}",
            hint="请先通过 /api/v1/mcp/servers 或 /mcp/servers/{id}/install 安装",
        ).model_dump(),
    )


def _runtime_missing(entry: CatalogEntry, status: dict[str, Any]) -> HTTPException:
    return HTTPException(
        status_code=400,
        detail={
            "code": "MCP_RUNTIME_MISSING",
            "message": f"缺少运行时「{entry.requires}」，无法安装 {entry.name}",
            "hint": status.get("hint") or "请先安装对应运行时",
            "requires": entry.requires,
            "path": status.get("path", ""),
        },
    )


def _confirm_error(entry: CatalogEntry) -> MCPConfirmRequired:
    return MCPConfirmRequired(
        f"「{entry.name}」属于高风险扩展（{entry.risk_level}），启用需要二次确认",
        hint="电脑操控/命令执行可读写本机，请核对后以 confirm=true 重新提交",
        server_id=entry.id,
        risk_level=entry.risk_level,
    )


# ---------------------------------------------------------------------------
# 目录与列表
# ---------------------------------------------------------------------------


@router.get("/mcp/catalog")
async def list_catalog() -> dict[str, Any]:
    """精选目录；运行时探测是真实 ``which``，缺什么直接告诉前端。"""

    def work() -> dict[str, Any]:
        installed = {record["id"] for record in load_servers()}
        entries = mcp_catalog.catalog_payload(installed)
        return {
            "catalog": entries,
            "installed_ids": sorted(installed),
            "high_risk_ids": [entry.id for entry in mcp_catalog.CATALOG if entry.risk_level == "high"],
        }

    return await asyncio.to_thread(work)


@router.get("/mcp/servers")
async def list_servers() -> dict[str, Any]:
    def work() -> dict[str, Any]:
        records = load_servers()
        return {
            "servers": [public_record(record) for record in records],
            "count": len(records),
        }

    return await asyncio.to_thread(work)


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


@router.post("/mcp/servers", status_code=201)
async def create_server(payload: ServerIn) -> dict[str, Any]:
    server_id = payload.id or _slugify(payload.name or payload.command)
    try:
        validate_server_id(server_id)
    except MCPClientError as exc:
        raise _http_error(exc) from exc
    if payload.risk_level not in RISK_LEVELS:
        raise _http_error(
            MCPConfigError(f"非法 risk_level：{payload.risk_level}", hint="low / medium / high")
        )
    if payload.risk_level == "high" and not payload.confirm:
        raise _http_error(
            MCPConfirmRequired(
                "高风险 MCP Server（电脑操控/命令执行）新增需要二次确认",
                hint="请核对命令与作用域后以 confirm=true 重新提交",
                server_id=server_id,
            )
        )

    def work() -> dict[str, Any]:
        if get_server(server_id) is not None:
            raise HTTPException(
                status_code=409,
                detail=ApiErrorDetail(
                    code="MCP_SERVER_EXISTS",
                    message=f"MCP Server 已存在：{server_id}",
                    hint="请用 PUT 更新，或先 DELETE",
                ).model_dump(),
            )
        return upsert_server(
            server_id,
            command=payload.command,
            args=payload.args,
            name=payload.name,
            description=payload.description,
            cwd=payload.cwd,
            enabled=payload.enabled,
            risk_level=payload.risk_level,
            source="manual",
            env_values=payload.env,
            remove_env=payload.remove_env,
            vault=_vault() if payload.env or payload.remove_env else None,
        )

    try:
        record = await asyncio.to_thread(work)
    except MCPClientError as exc:
        raise _http_error(exc) from exc
    return {"ok": True, "server": record}


@router.put("/mcp/servers/{server_id}")
async def update_server(server_id: str, payload: ServerIn) -> dict[str, Any]:
    try:
        validate_server_id(server_id)
    except MCPClientError as exc:
        raise _http_error(exc) from exc
    if payload.risk_level not in RISK_LEVELS:
        raise _http_error(
            MCPConfigError(f"非法 risk_level：{payload.risk_level}", hint="low / medium / high")
        )

    def work() -> dict[str, Any]:
        existing = get_server(server_id)
        if existing is None:
            raise _not_found(server_id)
        if payload.risk_level == "high" and not payload.confirm:
            raise _confirm_error(
                CatalogEntry(
                    id=server_id,
                    name=existing["name"],
                    description=existing["description"],
                    command=payload.command,
                    args=tuple(payload.args),
                    requires="custom",
                    risk_level="high",
                )
            )
        return upsert_server(
            server_id,
            command=payload.command,
            args=payload.args,
            name=payload.name,
            description=payload.description,
            cwd=payload.cwd,
            enabled=payload.enabled,
            risk_level=payload.risk_level,
            source=existing["source"],
            catalog_id=existing.get("catalog_id", ""),
            env_values=payload.env,
            remove_env=payload.remove_env,
            vault=_vault() if payload.env or payload.remove_env else None,
        )

    try:
        record = await asyncio.to_thread(work)
    except HTTPException:
        raise
    except MCPClientError as exc:
        raise _http_error(exc) from exc
    return {"ok": True, "server": record}


@router.delete("/mcp/servers/{server_id}")
async def remove_server(server_id: str) -> dict[str, Any]:
    try:
        validate_server_id(server_id)
    except MCPClientError as exc:
        raise _http_error(exc) from exc

    def work() -> bool:
        return delete_server(server_id, vault=_vault())

    deleted = await asyncio.to_thread(work)
    if not deleted:
        raise _not_found(server_id)
    return {"id": server_id, "deleted": True}


# ---------------------------------------------------------------------------
# 连接测试与一键安装
# ---------------------------------------------------------------------------


@router.post("/mcp/servers/{server_id}/test")
async def test_server(server_id: str) -> dict[str, Any]:
    """真实 ``initialize + tools/list``；失败也返回 200 + 结构化诊断（便于 UI 展示）。"""
    try:
        validate_server_id(server_id)
    except MCPClientError as exc:
        raise _http_error(exc) from exc

    def work() -> dict[str, Any]:
        record = get_server(server_id)
        if record is None:
            raise _not_found(server_id)
        return probe_server(record, vault=_vault())

    try:
        result = await asyncio.to_thread(work)
    except HTTPException:
        raise
    except MCPClientError as exc:
        raise _http_error(exc) from exc
    result["server_id"] = server_id
    return result


@router.post("/mcp/servers/{server_id}/enable")
async def enable_server(server_id: str) -> dict[str, Any]:
    """启用 Server：只翻转 ``mcp_servers.json`` 里的本地注册位，不启动子进程。"""
    return await _set_server_enabled(server_id, True)


@router.post("/mcp/servers/{server_id}/disable")
async def disable_server(server_id: str) -> dict[str, Any]:
    """禁用 Server：只翻转本地注册位；``GET /mcp/servers`` 会返回 ``enabled=false``。"""
    return await _set_server_enabled(server_id, False)


async def _set_server_enabled(server_id: str, enabled: bool) -> dict[str, Any]:
    """启停共用实现：幂等（状态一致则不写盘），失败全部结构化。

    走 ``upsert_server`` 而不是直接改 dict：env 引用、白名单字段与时间戳都由
    ``integrations.mcp_client`` 统一维护，避免 API 层自造半截记录。
    """
    try:
        validate_server_id(server_id)
    except MCPClientError as exc:
        raise _http_error(exc) from exc

    def work() -> dict[str, Any]:
        record = get_server(server_id)
        if record is None:
            raise _not_found(server_id)
        if bool(record.get("enabled", True)) == enabled:
            # 幂等：重复 enable/disable 不重复写盘，也不改变 updated_at。
            return {
                "ok": True,
                "id": server_id,
                "enabled": enabled,
                "changed": False,
                "server": public_record(record),
            }
        try:
            updated = upsert_server(
                server_id,
                command=record["command"],
                args=record["args"],
                name=record["name"],
                description=record["description"],
                cwd=record["cwd"],
                enabled=enabled,
                risk_level=record["risk_level"],
                source=record["source"],
                catalog_id=record.get("catalog_id", ""),
            )
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail=ApiErrorDetail(
                    code="MCP_SERVER_STATE_WRITE_FAILED",
                    message=f"写入 MCP Server 注册状态失败：{server_id}",
                    hint="请检查配置目录权限或占用后重试",
                ).model_dump(),
            ) from exc
        return {
            "ok": True,
            "id": server_id,
            "enabled": enabled,
            "changed": True,
            "server": updated,
        }

    try:
        return await asyncio.to_thread(work)
    except HTTPException:
        raise
    except MCPClientError as exc:
        raise _http_error(exc) from exc


@router.post("/mcp/servers/{server_id}/install")
async def install_server(server_id: str, payload: InstallIn | None = None) -> dict[str, Any]:
    """从精选目录一键安装：运行时探测 → 真连测试 → 成功后才写配置。

    高风险条目缺 ``confirm=true`` 时返回 **403**，且不会 spawn 任何进程。
    """
    request = payload or InstallIn()
    try:
        validate_server_id(server_id)
    except MCPClientError as exc:
        raise _http_error(exc) from exc
    entry = mcp_catalog.get_entry(server_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail=ApiErrorDetail(
                code="MCP_CATALOG_NOT_FOUND",
                message=f"精选目录中没有该扩展：{server_id}",
                hint="可用 id：" + ", ".join(item.id for item in mcp_catalog.CATALOG),
            ).model_dump(),
        )
    try:
        mcp_catalog.require_confirm(entry, request.confirm)
    except MCPClientError as exc:
        raise _http_error(exc) from exc

    status = mcp_catalog.runtime_status(entry)
    if not status["available"]:
        raise _runtime_missing(entry, status)
    command, args = mcp_catalog.materialize(entry)

    draft = {
        "id": entry.id,
        "name": entry.name,
        "description": entry.description,
        "command": command,
        "args": args,
        "cwd": "",
        "env_secret_refs": {},
        "enabled": True,
        "risk_level": entry.risk_level,
        "source": "catalog",
        "catalog_id": entry.id,
    }

    # 安装前先用内存明文 env 真连一次；失败绝不落盘（禁止“只写假 JSON”）。
    probe = await asyncio.to_thread(
        probe_server, draft, vault=None, timeout_s=30.0, env_override=request.env or None
    )
    if not probe["ok"]:
        raise HTTPException(
            status_code=502,
            detail={
                "code": "MCP_INSTALL_PROBE_FAILED",
                "message": f"安装「{entry.name}」时连接测试失败，未写入配置",
                "hint": probe.get("hint") or probe.get("message") or "",
                "probe": probe,
            },
        )

    def work() -> dict[str, Any]:
        return upsert_server(
            entry.id,
            command=command,
            args=args,
            name=entry.name,
            description=entry.description,
            enabled=True,
            risk_level=entry.risk_level,
            source="catalog",
            catalog_id=entry.id,
            env_values=request.env or None,
            vault=_vault() if request.env else None,
        )

    try:
        record = await asyncio.to_thread(work)
    except MCPClientError as exc:
        raise _http_error(exc) from exc
    return {
        "ok": True,
        "server": record,
        "tool_count": probe["tool_count"],
        "latency_ms": probe["latency_ms"],
        "tools": probe["tool_names"],
    }
