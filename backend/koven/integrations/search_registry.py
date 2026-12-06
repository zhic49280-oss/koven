"""搜索源注册表（08 §2.4）：元数据 + 选中规则 + 回退链。

契约：

1. **未配置的来源不得被选中**：:func:`ensure_selectable` 抛
   ``SEARCH_SOURCE_NOT_CONFIGURED``（HTTP 400），界面据此禁用按钮；
2. **主源优先、其余按 priority 回退**：:func:`chain` 返回的首项是用户选中的源，
   其后是其余可用源（按 priority 升序）；真正的降级执行仍在
   :class:`integrations.web_search.WebSearchRouter`（失败自动下一跳）；
3. **只读保险库**：本模块只调用 ``vault.has(ref)``，永远不 ``get`` 明文，
   Key 引用固定 ``cred:search:<id>``（与 ``providers.vault`` 的 ref 规则一致）；
4. **两种凭据**：``credential_kind="api_key"`` 走 ``cred:search:<id>``；
   ``credential_kind="oauth"`` 走订阅 token（``nous`` 用
   ``nous:access_token``，与 ``providers/oauth/registry.py`` 同源），
   未登录即视为未配置——绝不把「没登录」当成「可用」。

分层：``integrations``（第 1 层）不 import ``api``；配置持久化由 API 层用
:class:`storage.config_store.ConfigStore` 完成（``config/search.json`` 的 ``provider`` 字段）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Iterable, Literal, Mapping, Protocol, runtime_checkable

__all__ = [
    "NOUS_PROVIDER_ID",
    "NOUS_TOKEN_REF",
    "SEARCH_PROVIDERS",
    "SearchProvider",
    "SearchProviderError",
    "chain",
    "ensure_selectable",
    "is_configured",
    "provider",
    "registry_status",
    "resolve_selected",
    "secret_ref",
]

#: 订阅托管源 id（搜索走 Perplexity 网关，提取走 Firecrawl 网关）。
NOUS_PROVIDER_ID: Final[str] = "nous"
#: 订阅 token 的保险库 ref（与 ``providers/oauth/registry.py`` 的 nous spec 一致）。
NOUS_TOKEN_REF: Final[str] = "nous:access_token"


@runtime_checkable
class CredentialStore(Protocol):
    """保险库最小协议（只暴露 ``has``，从结构上避免明文外泄）。"""

    def has(self, ref: str) -> bool: ...


class SearchProviderError(ValueError):
    """注册表错误：稳定 ``code`` / ``http_status`` 供 API 直接映射。"""

    def __init__(self, code: str, message: str, status_code: int = 400, hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.hint = hint


@dataclass(frozen=True, slots=True)
class SearchProvider:
    """一家搜索/抓取服务的静态元数据。

    ``credential_kind``：
    - ``api_key``：用户自己的 API Key，ref 固定 ``cred:search:<id>``；
    - ``oauth``：订阅托管通道（``nous``），ref 是 OAuth 的 ``nous:access_token``，
      ``requires_key`` 为 ``False``（界面不该再显示 Key 输入框）。
    """

    id: str
    name: str
    priority: int
    docs_url: str
    note: str = ""
    requires_key: bool = True
    credential_kind: Literal["api_key", "oauth"] = "api_key"

    @property
    def secret_ref(self) -> str:
        if self.credential_kind == "oauth":
            return NOUS_TOKEN_REF
        return f"cred:search:{self.id}"

    def to_dict(self, *, configured: bool, selected: bool) -> dict[str, Any]:
        # 订阅源没有 Key：可用的唯一条件是「已登录」（configured）。
        available = configured if self.credential_kind == "oauth" else (configured or not self.requires_key)
        return {
            "id": self.id,
            "name": self.name,
            "priority": self.priority,
            "secret_ref": self.secret_ref,
            "credential_kind": self.credential_kind,
            "requires_key": self.requires_key,
            "configured": configured,
            "available": available,
            "selected": selected,
            "docs_url": self.docs_url,
            "note": self.note,
        }


#: 搜索源（顺序即默认优先级：Tavily → Brave → Exa → Firecrawl → Nous 订阅）。
#: Nous 排在自带 Key 的源之后：用户自己的 Key 优先，订阅网关只做兜底/显式选择。
SEARCH_PROVIDERS: Final[tuple[SearchProvider, ...]] = (
    SearchProvider(
        "tavily",
        "Tavily",
        10,
        "https://docs.tavily.com",
        "AI 原生搜索，结果带相关性分数",
    ),
    SearchProvider(
        "brave",
        "Brave Search",
        20,
        "https://api-dashboard.search.brave.com/app/documentation",
        "独立索引，适合通用网页检索",
    ),
    SearchProvider(
        "exa",
        "Exa",
        30,
        "https://docs.exa.ai",
        "语义检索，返回正文片段",
    ),
    SearchProvider(
        "firecrawl",
        "Firecrawl",
        40,
        "https://docs.firecrawl.dev",
        "搜索 + 抓取一体，返回 markdown 摘要",
    ),
    SearchProvider(
        NOUS_PROVIDER_ID,
        "Nous 订阅（Perplexity / Firecrawl 托管）",
        45,
        "https://portal.nousresearch.com",
        "用 Nous 订阅登录态调用托管网关：搜索走 perplexity-gateway，提取走 firecrawl-gateway",
        requires_key=False,
        credential_kind="oauth",
    ),
)

_BY_ID: Final[dict[str, SearchProvider]] = {item.id: item for item in SEARCH_PROVIDERS}


def provider(provider_id: str) -> SearchProvider:
    """按 id 取源；未知 id 抛 ``SEARCH_SOURCE_NOT_FOUND``（404）。"""

    try:
        return _BY_ID[str(provider_id)]
    except KeyError as exc:
        raise SearchProviderError(
            "SEARCH_SOURCE_NOT_FOUND",
            f"未知搜索源：{provider_id}",
            404,
            hint="可用源：" + ", ".join(item.id for item in SEARCH_PROVIDERS),
        ) from exc


def secret_ref(provider_id: str) -> str:
    return provider(provider_id).secret_ref


def is_configured(vault: CredentialStore | None, provider_id: str) -> bool:
    """该源是否具备凭据（API Key 或 Nous 登录态）；未知 id 抛 404。

    公开版本只回答「布尔」，仍然不读出明文——API 层做路由展示时用它，
    不必去碰私有 ``_configured``。
    """

    return _configured(vault, provider(provider_id))


def _configured(vault: CredentialStore | None, item: SearchProvider) -> bool:
    if vault is None:
        return False
    try:
        return bool(vault.has(item.secret_ref))
    except Exception:
        # 保险库不可用（DPAPI 解密失败等）按「未配置」处理，绝不乐观放行。
        return False


def registry_status(
    vault: CredentialStore | None,
    selected: str = "",
) -> list[dict[str, Any]]:
    """``GET /search/providers`` 的数据：四家 + 已配置/可用/是否主源。"""

    chosen = str(selected or "")
    return [
        item.to_dict(configured=_configured(vault, item), selected=item.id == chosen)
        for item in SEARCH_PROVIDERS
    ]


def resolve_selected(vault: CredentialStore | None, config: Mapping[str, Any] | None) -> str:
    """读 ``config/search.json`` 的 ``provider``；未配置/未知/Key 缺失都返回空串。"""

    raw = str((config or {}).get("provider") or "").strip()
    if raw not in _BY_ID:
        return ""
    return raw if _configured(vault, _BY_ID[raw]) else ""


def ensure_selectable(vault: CredentialStore | None, provider_id: str) -> SearchProvider:
    """选中前的门禁：未知 id → 404；未配置（Key 或登录态）→ 400 ``SEARCH_SOURCE_NOT_CONFIGURED``。"""

    item = provider(provider_id)
    # 订阅源没有 Key，但「没登录」同样不可选——不能让它进优先级链白打一次 401。
    needs_credential = item.requires_key or item.credential_kind == "oauth"
    if needs_credential and not _configured(vault, item):
        if item.credential_kind == "oauth":
            hint = "先在设置里登录 Nous Portal（/api/v1/nous/login/start）再选这个源"
            message = f"搜索源 {item.name} 需要先登录（{item.secret_ref}）"
        else:
            hint = f"请先在「工具与密钥」里填写 {item.id} 的 API Key"
            message = f"搜索源 {item.name} 尚未配置 API Key（{item.secret_ref}）"
        raise SearchProviderError(
            "SEARCH_SOURCE_NOT_CONFIGURED",
            message,
            400,
            hint=hint,
        )
    return item


def _available(vault: CredentialStore | None, items: Iterable[SearchProvider]) -> list[SearchProvider]:
    return [item for item in items if _configured(vault, item) or not _requires_credential(item)]


def _requires_credential(item: SearchProvider) -> bool:
    """订阅源（oauth）与带 Key 源都必须「已配置」才能进链。"""

    return item.requires_key or item.credential_kind == "oauth"


def chain(
    vault: CredentialStore | None,
    config: Mapping[str, Any] | None = None,
) -> list[str]:
    """优先级链：选中的主源最前，其后按 priority 回退（只含**已配置**的源）。

    ``config/search.json`` 里显式 ``priority`` 只影响次要顺序，不能让未配置 Key
    的源进入链（否则会白白多打一次 401）。
    """

    data = config or {}
    selected = resolve_selected(vault, data)
    available = {item.id: item for item in _available(vault, SEARCH_PROVIDERS)}

    ordered: list[SearchProvider] = []
    if selected:
        ordered.append(available[selected])
    configured_priority = data.get("priority")
    if isinstance(configured_priority, (list, tuple)):
        for raw in configured_priority:
            item = available.get(str(raw))
            if item is not None and item not in ordered:
                ordered.append(item)
    for item in sorted(available.values(), key=lambda entry: (entry.priority, entry.id)):
        if item not in ordered:
            ordered.append(item)
    return [item.id for item in ordered]
