"""联网搜索 REST 适配层（05 P3-05）。

- ``GET  /api/v1/search/sources``  5 个源的优先级、是否配置 Key、是否可用；
- ``POST /api/v1/search``          按优先级链搜索，失败自动降级；
- ``POST /api/v1/search/test``     对指定源发真实探测请求，返回延迟与错误码。

角色权限（05 P3-05）：``verifier`` 默认禁用搜索；本层读
``RoleProfile.tool_overrides["web_search"]``（显式 ``true`` 才放行），把结果作为
``permission`` 传给 :class:`WebSearchRouter`，未开启返回 **403 SEARCH_FORBIDDEN**。

分层：本层只做 HTTP 映射；搜索/抓取全部在
:mod:`dev_swarm.integrations.web_search`，档案读取走 :class:`RoleProfileStore`，
凭据在 ``get_search_router`` 里从 DPAPI 保险库按需构建（不在路由函数内做 IO）。
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from dev_swarm.integrations.web_search import (
    DEFAULT_MAX_CHARS,
    DEFAULT_MAX_RESULTS,
    WebSearchRouter,
    default_role_allows_search,
    has_trafilatura,
    trafilatura_version,
)
from dev_swarm.providers.vault import create_default_vault
from dev_swarm.roles.profiles import RolePolicyError, RoleProfileStore, normalize_role
from dev_swarm.storage.config_store import ConfigStore
from dev_swarm.storage.paths import AppPaths

__all__ = [
    "get_search_router",
    "router",
    "set_search_router_factory",
]

router = APIRouter(prefix="/api/v1", tags=["search"])

#: 测试/组合根可替换的工厂；生产默认按 ``DEV_SWARM_HOME`` 实时构建。
_FACTORY_LOCK = threading.Lock()
_ROUTER_FACTORY: Any = None


class SearchIn(BaseModel):
    """``POST /search`` 请求体（``extra='forbid'`` 拒绝拼错字段）。"""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2_000)
    max_results: int = Field(default=DEFAULT_MAX_RESULTS, ge=1, le=50)
    role: str | None = Field(default=None, max_length=64)


class SearchTestIn(BaseModel):
    """``POST /search/test`` 请求体：对单个源发真实探测。"""

    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=64)
    query: str = Field(default="dev swarm desktop", min_length=1, max_length=500)


class FetchIn(BaseModel):
    """``POST /search/fetch`` 请求体：正文提取 + 截断。"""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=4_000)
    format: str = Field(default="markdown", pattern="^(markdown|text)$")
    max_chars: int = Field(default=DEFAULT_MAX_CHARS, ge=100, le=200_000)
    role: str | None = Field(default=None, max_length=64)


class ApiErrorDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    hint: str = ""


def _build_default_router() -> WebSearchRouter:
    """生产工厂：DPAPI 凭据 + ``config/search.json`` 优先级。"""

    paths = AppPaths()
    try:
        vault = create_default_vault(paths)
    except Exception:  # DPAPI 不可用时不阻塞“零配置 Builtin”
        vault = None
    config = ConfigStore(paths).read("search.json")
    return WebSearchRouter.from_config(config, vault=vault)


def set_search_router_factory(factory: Any) -> None:
    """替换路由器工厂（测试/组合根）；``None`` 恢复默认。"""

    global _ROUTER_FACTORY
    with _FACTORY_LOCK:
        _ROUTER_FACTORY = factory


def get_search_router() -> WebSearchRouter:
    """返回当前生效的路由器；测试通过替换工厂注入 MockTransport。"""

    factory = _ROUTER_FACTORY
    if factory is not None:
        return factory()
    return _build_default_router()


def _role_allows_search(role: str) -> bool:
    """读角色档案：显式 ``tool_overrides.web_search`` 优先，否则用内置默认。

    档案损坏/未知角色由 :class:`RolePolicyError` 冒泡给调用方映射成 4xx。
    """

    with RoleProfileStore() as store:
        profile = store.get(role)
    override = profile.tool_overrides.get("web_search")
    if override is None:
        return default_role_allows_search(profile.role.value)
    return bool(override)


async def _permission_for(role: str | None) -> tuple[str | None, bool | None]:
    """在 worker 线程读档案（SQLite 同步 IO），返回 (归一化角色, 权限)。"""

    if not role:
        return None, None
    normalized = normalize_role(role).value

    def work() -> bool:
        return _role_allows_search(normalized)

    return normalized, await asyncio.to_thread(work)


def _http_error(exc: RolePolicyError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_detail())


@router.get("/search/sources")
async def list_sources() -> dict[str, Any]:
    """列出 5 个源及其配置状态；``builtin`` 无 Key 也始终可用。"""

    search_router = get_search_router()
    sources = search_router.source_status()
    return {
        "sources": sources,
        "order": [item["id"] for item in sources],
        "default_source": next((item["id"] for item in sources if item["available"]), ""),
        "trafilatura": has_trafilatura(),
        "trafilatura_version": trafilatura_version(),
    }


@router.post("/search")
async def run_search(payload: SearchIn) -> dict[str, Any]:
    """执行搜索；全部源失败返回空 ``results`` + 结构化 ``failures``（不是 5xx）。"""

    try:
        role, permission = await _permission_for(payload.role)
    except RolePolicyError as exc:
        raise _http_error(exc) from exc
    search_router = get_search_router()
    try:
        outcome = await search_router.search_detailed(
            payload.query,
            payload.max_results,
            role=role,
            permission=permission,
        )
    except Exception as exc:  # SearchForbidden 等带 code 的领域错误
        detail = getattr(exc, "to_detail", None)
        if callable(detail):
            raise HTTPException(
                status_code=getattr(exc, "status_code", 400), detail=detail()
            ) from exc
        raise
    body = outcome.to_dict()
    body["role"] = role
    return body


@router.post("/search/test")
async def test_source(payload: SearchTestIn) -> dict[str, Any]:
    """对指定源发真实探测请求，返回延迟与错误码（始终 200，便于 UI 诊断）。"""

    search_router = get_search_router()
    known = {item["id"] for item in search_router.source_status()}
    if payload.source_id not in known:
        raise HTTPException(
            status_code=404,
            detail=ApiErrorDetail(
                code="SEARCH_SOURCE_NOT_FOUND",
                message=f"未知搜索源：{payload.source_id}",
                hint="可用源：" + ", ".join(sorted(known)),
            ).model_dump(),
        )
    result = await search_router.probe(payload.source_id, payload.query)
    return result.to_dict()


@router.post("/search/fetch")
async def fetch_page(payload: FetchIn) -> dict[str, Any]:
    """抓取网页并提取正文（按 ``max_chars`` 截断，永不回传原始大 HTML）。"""

    try:
        role, permission = await _permission_for(payload.role)
    except RolePolicyError as exc:
        raise _http_error(exc) from exc
    search_router = get_search_router()
    try:
        result = await search_router.fetch_url(
            payload.url,
            format=payload.format,
            max_chars=payload.max_chars,
            role=role,
            permission=permission,
        )
    except Exception as exc:
        detail = getattr(exc, "to_detail", None)
        if callable(detail):
            raise HTTPException(
                status_code=getattr(exc, "status_code", 400), detail=detail()
            ) from exc
        raise
    return result.to_dict()
