"""搜索源注册表（08 §2.4）：四家元数据 + 选中规则 + 回退链。

契约：

1. **未配置 Key 的来源不得被选中**：:func:`ensure_selectable` 抛
   ``SEARCH_SOURCE_NOT_CONFIGURED``（HTTP 400），界面据此禁用按钮；
2. **主源优先、其余按 priority 回退**：:func:`chain` 返回的首项是用户选中的源，
   其后是其余可用源（按 priority 升序）；真正的降级执行仍在
   :class:`integrations.web_search.WebSearchRouter`（失败自动下一跳）；
3. **只读保险库**：本模块只调用 ``vault.has(ref)``，永远不 ``get`` 明文，
   Key 引用固定 ``cred:search:<id>``（与 ``providers.vault`` 的 ref 规则一致）。

分层：``integrations``（第 1 层）不 import ``api``；配置持久化由 API 层用
:class:`storage.config_store.ConfigStore` 完成（``config/search.json`` 的 ``provider`` 字段）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Iterable, Mapping, Protocol, runtime_checkable

__all__ = [
    "SEARCH_PROVIDERS",
    "SearchProvider",
    "SearchProviderError",
    "chain",
    "ensure_selectable",
    "provider",
    "registry_status",
    "resolve_selected",
    "secret_ref",
]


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
    """一家搜索/抓取服务的静态元数据。"""

    id: str
    name: str
    priority: int
    docs_url: str
    note: str = ""
    requires_key: bool = True

    @property
    def secret_ref(self) -> str:
        return f"cred:search:{self.id}"

    def to_dict(self, *, configured: bool, selected: bool) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "priority": self.priority,
            "secret_ref": self.secret_ref,
            "requires_key": self.requires_key,
            "configured": configured,
            "available": configured or not self.requires_key,
            "selected": selected,
            "docs_url": self.docs_url,
            "note": self.note,
        }


#: 四家搜索源（顺序即默认优先级：Tavily → Brave → Exa → Firecrawl）。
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
    """选中前的门禁：未知 id → 404；未配置 Key → 400 ``SEARCH_SOURCE_NOT_CONFIGURED``。"""

    item = provider(provider_id)
    if item.requires_key and not _configured(vault, item):
        raise SearchProviderError(
            "SEARCH_SOURCE_NOT_CONFIGURED",
            f"搜索源 {item.name} 尚未配置 API Key（{item.secret_ref}）",
            400,
            hint=f"请先在「工具与密钥」里填写 {item.id} 的 API Key",
        )
    return item


def _available(vault: CredentialStore | None, items: Iterable[SearchProvider]) -> list[SearchProvider]:
    return [item for item in items if not item.requires_key or _configured(vault, item)]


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
