"""密钥中心 REST（P6-01，08 §2.3/§3）。

- ``GET    /api/v1/secrets``               每项只有 ``{id, configured, masked, capabilities}``；
- ``GET    /api/v1/secrets/catalog``       目录元数据（名称/分类/文档/测试方式）；
- ``PUT    /api/v1/secrets/{id}``          写 DPAPI 保险库，响应同样只回掩码；
- ``DELETE /api/v1/secrets/{id}``          删除；
- ``POST   /api/v1/secrets/{id}/test``     **真发请求**，返回真实状态码/错误摘要；
- ``GET    /api/v1/secrets/import/cli``    只读扫描官方 CLI 登录（codex/qwen/anthropic；不返回凭据）；
- ``POST   /api/v1/secrets/import/cli``    ``{source, confirm:true}`` 才写入保险库。

**明文绝不回传**：请求体里的值写进保险库后立即丢弃，响应只给 :func:`mask_secret`
的掩码；错误摘要也会先做一次密钥替换再截断。
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..secrets.catalog import CatalogError
from ..secrets.cli_import import (
    ACTION_LABEL_LOGGED_IN,
    ACTION_LABEL_READ,
    RISK_NOTE,
    SOURCE_GROUP,
    SOURCE_GROUP_LABEL,
    CliImportError,
    import_source,
    scan_sources,
)
from ..secrets.service import SecretService, SecretServiceError
from ..providers.vault import create_default_vault
from ..storage.paths import AppPaths

__all__ = [
    "get_secret_service",
    "router",
    "set_cli_home",
    "set_probe_client_factory",
    "set_secret_service_factory",
]

router = APIRouter(prefix="/api/v1", tags=["secrets"])


class SecretIn(BaseModel):
    """``PUT /secrets/{id}`` 请求体；``repr=False`` 防止异常堆栈带出明文。"""

    model_config = ConfigDict(extra="forbid")

    value: str = Field(min_length=1, max_length=8_192, repr=False)


class ImportIn(BaseModel):
    """``POST /secrets/import/cli`` 请求体：必须 ``confirm: true`` 才写入。"""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, max_length=32)
    confirm: bool = False


class ApiErrorDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    hint: str = ""


#: 测试/组合根可替换的服务工厂（生产按 ``KOVEN_HOME`` + Windows DPAPI 构建）。
_FACTORY_LOCK = threading.Lock()
_SERVICE_FACTORY: Any = None
#: CLI 登录态扫描的 HOME 覆盖（测试用临时目录；``None`` = 当前用户目录）。
_CLI_HOME: Any = None
#: 测试用 HTTP 客户端工厂（``POST /secrets/{id}/test`` 的真实探测走它）。
_PROBE_FACTORY: Any = None


def set_probe_client_factory(factory: Any) -> None:
    """替换探测用 ``httpx.AsyncClient`` 工厂（测试注入 MockTransport）。"""

    global _PROBE_FACTORY
    with _FACTORY_LOCK:
        _PROBE_FACTORY = factory


def set_cli_home(home: Any) -> None:
    """把 CLI 登录态扫描/导入固定到指定 HOME（测试专用，生产保持 ``None``）。"""

    global _CLI_HOME
    with _FACTORY_LOCK:
        _CLI_HOME = home


def _build_default_service() -> SecretService:
    paths = AppPaths()
    return SecretService(create_default_vault(paths))


def set_secret_service_factory(factory: Any) -> None:
    """替换服务工厂（测试注入 ``MemoryVault``）；``None`` 恢复默认。"""

    global _SERVICE_FACTORY
    with _FACTORY_LOCK:
        _SERVICE_FACTORY = factory


def get_secret_service() -> SecretService:
    factory = _SERVICE_FACTORY
    if factory is not None:
        return factory()
    return _build_default_service()


def _fail(exc: Exception) -> HTTPException:
    code = getattr(exc, "code", "SECRETS_ERROR")
    message = getattr(exc, "message", str(exc))
    status = int(getattr(exc, "status_code", 400))
    return HTTPException(
        status_code=status,
        detail=ApiErrorDetail(code=code, message=message).model_dump(),
    )


async def _call(func, *args: Any, **kwargs: Any) -> Any:
    """同步的保险库 IO（DPAPI 文件读写）放到线程，避免阻塞事件循环。"""

    return await asyncio.to_thread(func, *args, **kwargs)


@router.get("/secrets")
async def list_secrets() -> dict[str, Any]:
    """只返回掩码状态；任何情况下都不返回明文。"""

    service = get_secret_service()
    try:
        items = await _call(service.status)
    except SecretServiceError as exc:
        raise _fail(exc) from exc
    except CatalogError as exc:
        raise _fail(SecretServiceError("SECRETS_CATALOG_INVALID", str(exc), 500)) from exc
    return {"items": items, "count": len(items)}


@router.get("/secrets/catalog")
async def list_catalog() -> dict[str, Any]:
    """目录元数据（无密钥）：界面用来渲染名称、文档链接与测试方式。"""

    service = get_secret_service()
    try:
        items = await _call(service.public_catalog)
    except (SecretServiceError, CatalogError) as exc:
        raise _fail(exc) from exc
    return {"items": items, "count": len(items)}


@router.get("/secrets/import/cli")
async def scan_cli_sources() -> dict[str, Any]:
    """只读探测官方 CLI 登录（codex / qwen / anthropic，其余标 unsupported）。

    返回 ``sources`` 每项含 ``status``（``ok``/``empty``/``unreadable``/``missing``/
    ``unsupported``）、``how_to``（怎么让官方 CLI 登录）、``entries``（只有名称/种类/
    过期时间），**不含凭据本体**；界面先展示「已登录 N 项」，再由用户勾选并带
    ``confirm:true`` 读取。
    """

    try:
        sources = await _call(scan_sources, home=_CLI_HOME)
    except (CliImportError, CatalogError) as exc:
        raise _fail(exc) from exc
    return {
        "sources": sources,
        "detected_count": sum(1 for item in sources if item.get("detected")),
        "group": SOURCE_GROUP,
        "group_label": SOURCE_GROUP_LABEL,
        "action_label": ACTION_LABEL_READ,
        "action_label_logged_in": ACTION_LABEL_LOGGED_IN,
        "risk_note": RISK_NOTE,
    }


@router.post("/secrets/import/cli")
async def import_cli_source(payload: ImportIn) -> dict[str, Any]:
    """把官方 CLI 的登录令牌复制进保险库（源文件只读；必须显式 ``confirm``）。"""

    def work() -> dict[str, Any]:
        service = get_secret_service()
        return import_source(
            payload.source,
            confirm=payload.confirm,
            vault=service.vault,
            home=_CLI_HOME,
            entries=service.entries(),
        )

    try:
        result = await _call(work)
    except (CliImportError, CatalogError) as exc:
        raise _fail(exc) from exc
    return result


@router.put("/secrets/{secret_id}")
async def set_secret(secret_id: str, payload: SecretIn) -> dict[str, Any]:
    """写入 DPAPI 保险库；响应只回掩码。"""

    service = get_secret_service()
    try:
        status = await _call(service.set, secret_id, payload.value)
    except SecretServiceError as exc:
        raise _fail(exc) from exc
    return status


@router.delete("/secrets/{secret_id}")
async def delete_secret(secret_id: str) -> dict[str, Any]:
    service = get_secret_service()
    try:
        deleted = await _call(service.delete, secret_id)
    except SecretServiceError as exc:
        raise _fail(exc) from exc
    return {"id": secret_id, "deleted": bool(deleted)}


@router.post("/secrets/{secret_id}/test")
async def test_secret(secret_id: str) -> dict[str, Any]:
    """真发请求验证 Key：返回真实状态码；``unsupported`` 项不联网、不假装成功。"""

    service = get_secret_service()
    client = _PROBE_FACTORY() if _PROBE_FACTORY is not None else None
    try:
        return await service.test(secret_id, client=client)
    except SecretServiceError as exc:
        raise _fail(exc) from exc
