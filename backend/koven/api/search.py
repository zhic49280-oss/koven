"""联网搜索 REST 适配层（05 P3-05）。

- ``GET  /api/v1/search/sources``   各源的优先级、是否配置 Key、是否可用；
- ``GET  /api/v1/search/providers`` 四家 + Nous 订阅的可选状态与主源；
- ``GET  /api/v1/search/backends``  搜索/提取后端的真实选择、路由与原因；
- ``PUT  /api/v1/search/backends``  写搜索/提取后端（未就绪一律拒绝，不写配置）；
- ``GET  /api/v1/search/managed``   Nous 订阅网关的登录态/权益事实（不联网）；
- ``POST /api/v1/search``           按优先级链搜索，失败自动降级；
- ``POST /api/v1/search/test``      对指定源发真实探测请求，返回延迟与错误码。

角色权限（05 P3-05）：``verifier`` 默认禁用搜索；本层读
``RoleProfile.tool_overrides["web_search"]``（显式 ``true`` 才放行），把结果作为
``permission`` 传给 :class:`WebSearchRouter`，未开启返回 **403 SEARCH_FORBIDDEN**。

分区：本层只做 HTTP 映射；搜索/抓取全部在
:mod:`koven.integrations.web_search`，托管通道在
:mod:`koven.integrations.managed_tools`，档案读取走 :class:`RoleProfileStore`，
凭据在 ``get_search_router`` 里从 DPAPI 保险库按需构建（不在路由函数内做 IO）。
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from koven.integrations import managed_tools, search_registry
from koven.integrations.browser_runtime import get_browser_adapters
from koven.integrations.managed_tools import NousManagedTools
from koven.integrations.web_search import (
    DEFAULT_MAX_CHARS,
    DEFAULT_MAX_RESULTS,
    EXTRACT_ENGINE_ORDER,
    MANAGED_EXTRACT_ENGINES,
    WebSearchRouter,
    default_role_allows_search,
    has_trafilatura,
    trafilatura_version,
)
from koven.providers.vault import create_default_vault
from koven.roles.profiles import RolePolicyError, RoleProfileStore, normalize_role
from koven.storage.config_store import ConfigStore
from koven.storage.paths import AppPaths

__all__ = [
    "build_managed_client",
    "get_search_router",
    "get_search_vault",
    "router",
    "set_search_router_factory",
    "set_search_vault_factory",
]

router = APIRouter(prefix="/api/v1", tags=["search"])

#: 测试/组合根可替换的工厂；生产默认按 ``KOVEN_HOME`` 实时构建。
_FACTORY_LOCK = threading.Lock()
_ROUTER_FACTORY: Any = None
_VAULT_FACTORY: Any = None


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


class SearchProviderIn(BaseModel):
    """``PUT /search/provider`` 请求体：只切换主用源，不传其它字段。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=32)


#: 可写的搜索/提取后端（``nous`` = 订阅托管；其余 = 自带 Key 的官方接口）。
SEARCH_BACKENDS: tuple[str, ...] = tuple(
    item.id for item in search_registry.SEARCH_PROVIDERS
)
#: 可写的提取后端：三家官方抓取接口 + 订阅网关 + 本地提取。
EXTRACT_BACKENDS: tuple[str, ...] = tuple(EXTRACT_ENGINE_ORDER) + MANAGED_EXTRACT_ENGINES + ("local",)


class SearchBackendsIn(BaseModel):
    """``PUT /search/backends`` 请求体：只改搜索/提取后端选择。"""

    model_config = ConfigDict(extra="forbid")

    search: Literal["tavily", "brave", "exa", "firecrawl", "nous"] | None = None
    extract: Literal["firecrawl", "tavily", "exa", "nous", "local"] | None = None
    #: 其余已配置源的顺序（可选）；不传表示保持现状。
    priority: list[str] | None = Field(default=None, max_length=16)


class ApiErrorDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    hint: str = ""


def _refresh_nous_token() -> Any:
    """401 时的刷新钩子：交给 ``providers.oauth.service``（唯一刷新实现）。"""

    from koven.providers.oauth import service  # noqa: PLC0415 - 避免导入期拉起 OAuth 流程

    return service.refresh_credentials("nous")


async def _refresh_nous_token_async() -> Any:
    """``await`` 版本（托管客户端调用 ``await refresher()``）。"""

    return await _refresh_nous_token()


def build_managed_client(
    vault: Any | None = None,
    *,
    refresher: Any | None = None,
    client: Any | None = None,
) -> NousManagedTools:
    """构造 Nous 托管网关客户端（token 来自保险库 ``nous:access_token``）。

    ``refresher`` 默认绑定 ``providers.oauth.service.refresh_credentials``；
    测试可传 ``None`` 或假函数，避免真实网络。
    """

    return NousManagedTools(
        vault=vault,
        refresher=_refresh_nous_token_async if refresher is None else refresher,
        client=client,
    )


def _build_default_router() -> WebSearchRouter:
    """生产工厂：DPAPI 凭据 + 注册表优先级（选中的主源排最前）+ 托管通道。

    Playwright 浏览器档在这里注入：``get_browser_adapters`` 只做依赖探测与轻量
    构造，**未装 playwright 时返回 ``(None, None)`` 并记 warning**，路由器照常
    工作（browser 档在结构化轨迹里记 ``BROWSER_UNAVAILABLE``），绝不阻断启动。
    """

    paths = AppPaths()
    vault = get_search_vault()
    config = ConfigStore(paths).read("search.json")
    enabled = config.get("enabled")
    priority = search_registry.chain(vault, config)
    browser_search, browser_fetch = get_browser_adapters()
    return WebSearchRouter(
        vault=vault,
        priority=tuple(priority),
        enabled={str(k): bool(v) for k, v in enabled.items()}
        if isinstance(enabled, dict)
        else None,
        primary=str(config.get("provider") or "") or None,
        extract_engine=_extract_engine_from_config(config),
        browser_search=browser_search,
        browser_fetch=browser_fetch,
        managed=build_managed_client(vault),
    )


def _extract_engine_from_config(config: Any) -> str | None:
    """``search.json`` 的 ``extract.engine``（也接受旧顶层 ``extract_engine``）。"""

    if not isinstance(config, dict):
        return None
    raw = config.get("extract_engine")
    if not raw:
        extract = config.get("extract")
        if isinstance(extract, dict):
            raw = extract.get("engine")
    text = str(raw or "").strip().lower()
    return text or None


def set_search_router_factory(factory: Any) -> None:
    """替换路由器工厂（测试/组合根）；``None`` 恢复默认。"""

    global _ROUTER_FACTORY
    with _FACTORY_LOCK:
        _ROUTER_FACTORY = factory


def set_search_vault_factory(factory: Any) -> None:
    """替换保险库工厂（测试注入 ``MemoryVault``）；``None`` 恢复默认。"""

    global _VAULT_FACTORY
    with _FACTORY_LOCK:
        _VAULT_FACTORY = factory


def get_search_vault() -> Any:
    """当前生效的凭据库；DPAPI 不可用时返回 ``None``（搜索链按未配置处理）。"""

    factory = _VAULT_FACTORY
    if factory is not None:
        return factory()
    try:
        return create_default_vault(AppPaths())
    except Exception:  # DPAPI 不可用时不阻塞“零配置 Builtin”
        return None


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


def search_provider_capabilities(provider_id: str) -> list[str]:
    """按真实执行器声明能力：所有源都能搜索，只有抓取引擎才追加 ``extract``。

    抓取引擎清单以 :data:`EXTRACT_ENGINE_ORDER` 为唯一事实源，不按品牌名猜；
    ``builtin`` / ``browser`` 等非抓取引擎永远只有 ``search``。``nous`` 的提取
    由 Firecrawl 托管网关执行，因此同样具备 ``extract``。
    """

    capabilities = ["search"]
    if provider_id in EXTRACT_ENGINE_ORDER or provider_id in MANAGED_EXTRACT_ENGINES:
        capabilities.append("extract")
    return capabilities


def _with_capabilities(providers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """只读补充：注册表元数据保持原样，能力由 API 层按执行器清单标注。"""

    return [
        {**item, "capabilities": search_provider_capabilities(str(item.get("id", "")))}
        for item in providers
    ]


@router.get("/search/providers")
async def list_search_providers() -> dict[str, Any]:
    """搜索源注册表：四家的 Key 配置状态、优先级与当前主源（无 Key 即不可用）。"""

    def work() -> dict[str, Any]:
        vault = get_search_vault()
        config = ConfigStore(AppPaths()).read("search.json")
        selected = search_registry.resolve_selected(vault, config)
        return {
            "providers": _with_capabilities(search_registry.registry_status(vault, selected)),
            "selected": selected,
            "chain": search_registry.chain(vault, config),
        }

    return await asyncio.to_thread(work)


@router.put("/search/provider")
async def select_search_provider(payload: SearchProviderIn) -> dict[str, Any]:
    """切换主用搜索源：未配置 Key 的来源一律 400，绝不写进配置。"""

    def work() -> dict[str, Any]:
        vault = get_search_vault()
        try:
            item = search_registry.ensure_selectable(vault, payload.id)
        except search_registry.SearchProviderError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=ApiErrorDetail(
                    code=exc.code, message=exc.message, hint=exc.hint
                ).model_dump(),
            ) from exc
        store = ConfigStore(AppPaths())
        store.update("search.json", lambda data: {**data, "provider": item.id})
        config = store.read("search.json")
        return {
            "providers": _with_capabilities(search_registry.registry_status(vault, item.id)),
            "selected": item.id,
            "chain": search_registry.chain(vault, config),
        }

    return await asyncio.to_thread(work)


def _provider_option(
    item: search_registry.SearchProvider, vault: Any, *, managed_ready: bool
) -> dict[str, Any]:
    """单个搜索后端选项：真实凭据状态 + 本轮会走哪条通道。"""

    if item.credential_kind == "oauth":
        user_key = managed_tools.managed_ready(vault=vault)
    else:
        user_key = search_registry.is_configured(vault, item.id)
    route = managed_tools.decide_route(item.id, user_key=user_key, managed_ready=managed_ready)
    return {
        "id": item.id,
        "label": item.name,
        "credential_kind": item.credential_kind,
        "secret_ref": item.secret_ref,
        "requires_key": item.requires_key,
        "configured": user_key,
        "available": route.usable,
        "channel": route.channel,
        "reason": "" if route.usable else route.reason,
        "hint": route.hint,
        "capabilities": search_provider_capabilities(item.id),
    }


def _backends_payload(vault: Any, config: dict[str, Any], managed: NousManagedTools) -> dict[str, Any]:
    """``GET/PUT /search/backends`` 的响应体（全部来自真实配置与凭据）。"""

    ready = managed.ready()
    options = [_provider_option(item, vault, managed_ready=ready) for item in search_registry.SEARCH_PROVIDERS]
    selected_search = str(config.get("provider") or "").strip()
    selected_extract = _extract_engine_from_config(config) or ""

    extract_options: list[dict[str, Any]] = []
    for engine in EXTRACT_BACKENDS:
        if engine == "local":
            extract_options.append(
                {
                    "id": engine,
                    "channel": "direct",
                    "available": True,
                    "reason": "",
                    "hint": "本地抓取：不用任何凭据，反爬页面可能失败。",
                }
            )
            continue
        if engine in MANAGED_EXTRACT_ENGINES:
            extract_options.append(
                {
                    "id": engine,
                    "channel": "managed" if ready else "unavailable",
                    "available": ready,
                    "reason": "" if ready else "NO_TOKEN",
                    "hint": "" if ready else "先登录 Nous Portal 才能用托管的 Firecrawl 提取。",
                }
            )
            continue
        has_key = search_registry.is_configured(vault, engine)
        managed_fallback = engine == "firecrawl" and ready
        extract_options.append(
            {
                "id": engine,
                "channel": "direct" if has_key else ("managed" if managed_fallback else "unavailable"),
                "available": has_key or managed_fallback,
                "reason": "" if (has_key or managed_fallback) else "MISSING_KEY",
                "hint": "" if (has_key or managed_fallback) else "填写该服务的 API Key。",
            }
        )

    return {
        "search": {
            "selected": selected_search,
            "options": options,
            "chain": search_registry.chain(vault, config),
        },
        "extract": {
            "selected": selected_extract,
            "options": extract_options,
        },
        "managed": managed.status(),
    }


@router.get("/search/backends")
async def get_search_backends() -> dict[str, Any]:
    """搜索/提取后端的当前选择、候选与路由原因（读真实 config + 凭据）。"""

    def work() -> dict[str, Any]:
        vault = get_search_vault()
        config = ConfigStore(AppPaths()).read("search.json")
        return _backends_payload(vault, config, build_managed_client(vault))

    return await asyncio.to_thread(work)


@router.put("/search/backends")
async def put_search_backends(payload: SearchBackendsIn) -> dict[str, Any]:
    """写搜索/提取后端：没就绪（无 Key / 未登录）一律 400，且不落配置。"""

    def work() -> dict[str, Any]:
        vault = get_search_vault()
        managed = build_managed_client(vault)
        ready = managed.ready()
        try:
            if payload.search:
                search_registry.ensure_selectable(vault, payload.search)
            if payload.extract and payload.extract not in ("local",) + MANAGED_EXTRACT_ENGINES:
                item = search_registry.provider(payload.extract)
                has_key = search_registry.is_configured(vault, item.id)
                if not has_key and not (payload.extract == "firecrawl" and ready):
                    raise search_registry.SearchProviderError(
                        "SEARCH_SOURCE_NOT_CONFIGURED",
                        f"提取后端 {item.name} 尚未配置 API Key（{item.secret_ref}）",
                        400,
                        hint=f"填写 {item.id} 的 API Key，或改用 nous / local。",
                    )
            if payload.extract in MANAGED_EXTRACT_ENGINES and not ready:
                raise search_registry.SearchProviderError(
                    "SEARCH_SOURCE_NOT_CONFIGURED",
                    "提取后端 nous 需要先登录 Nous Portal",
                    400,
                    hint="先登录（/api/v1/nous/login/start），或改用 local / 自带 Key 的提取后端。",
                )
        except search_registry.SearchProviderError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=ApiErrorDetail(code=exc.code, message=exc.message, hint=exc.hint).model_dump(),
            ) from exc

        store = ConfigStore(AppPaths())

        def mutate(data: dict[str, Any]) -> dict[str, Any]:
            updated = dict(data)
            if payload.search:
                updated["provider"] = payload.search
            if payload.extract:
                extract = updated.get("extract")
                extract = dict(extract) if isinstance(extract, dict) else {}
                extract["engine"] = payload.extract
                updated["extract"] = extract
            if payload.priority is not None:
                updated["priority"] = [str(item) for item in payload.priority]
            return updated

        config = store.update("search.json", mutate)
        return _backends_payload(vault, config, managed)

    return await asyncio.to_thread(work)


@router.get("/search/managed")
async def get_search_managed() -> dict[str, Any]:
    """Nous 订阅托管通道状态：只报本地事实（token 是否存在），权益由网关裁决。"""

    def work() -> dict[str, Any]:
        vault = get_search_vault()
        managed = build_managed_client(vault)
        return managed.status()

    return await asyncio.to_thread(work)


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
