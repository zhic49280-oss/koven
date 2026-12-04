"""密钥目录（``config/secrets_catalog.json``）的只读加载与校验。

**目录是静态元数据**：每项只有 ``id / name / category / docs_url / optional /
ref / test_kind``（外加可选 ``test_url`` / ``test_method`` / 头与请求体，以及
``via`` / ``provider_hint``），**永远不含密钥本体**；密钥只存在 DPAPI 保险库里，
按 ``ref`` 取用。

设计约束（``docs/design/08_providers_secrets_and_tools.md`` §2.3 / §3）：

- 每项都要能「测试连接」；没有可验证端点的一律 ``test_kind="unsupported"``，
  界面不得显示假绿点；
- 不编造端点：``test_url`` 只用厂商公开文档里的地址，``docs_url`` 旁边可查；
- ``ref`` 必须落在 ``providers.vault`` 的合法命名空间里（``cred:provider:*`` /
  ``cred:search:*`` / ``cred:mcp:*``），否则加载即报错，防止任意键名进库。

分层：``secrets`` 与 ``providers`` / ``storage`` 同为第 1 层，只向下依赖
``providers.vault.validate_ref``，不 import ``api`` / ``core``。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Mapping

from ..providers.vault import InvalidCredentialRef, validate_ref

__all__ = [
    "CATALOG_ENV_VAR",
    "CATALOG_FILENAME",
    "CAPABILITIES",
    "CATEGORIES",
    "CatalogEntry",
    "CatalogError",
    "TEST_KINDS",
    "VIA_KINDS",
    "catalog_path",
    "get_entry",
    "load_catalog",
]

#: 可以覆盖目录文件位置的环境变量（测试与便携版用）。
CATALOG_ENV_VAR: Final[str] = "DEV_SWARM_SECRETS_CATALOG"
#: 目录文件名；仓库根 ``config/secrets_catalog.json``。
CATALOG_FILENAME: Final[str] = "secrets_catalog.json"
#: 支持的测试方式；``unsupported`` 必须如实返回，不做假绿点。
TEST_KINDS: Final[tuple[str, ...]] = (
    "http_bearer",
    "http_header",
    "github_user",
    "unsupported",
)
CATEGORIES: Final[tuple[str, ...]] = ("model", "search", "code", "media", "other")
#: 服务能力标签：界面「能力」列直接渲染这些值；目录里不确定的条目给空数组。
CAPABILITIES: Final[tuple[str, ...]] = ("search", "extract", "image", "subscription")
#: 能力来源：直接 API Key / 已付费订阅的登录态 / 本机 CLI 登录态。
#: 订阅与 CLI 条目没有可写入的 Key，界面据此隐藏密钥输入框。
VIA_KINDS: Final[tuple[str, ...]] = ("api_key", "subscription", "cli")


class CatalogError(RuntimeError):
    """目录文件缺失/损坏/字段非法（消息里不含任何密钥，因为目录本就没有密钥）。"""


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    """密钥目录的一项静态元数据（无密钥）。"""

    id: str
    name: str
    category: str
    docs_url: str
    optional: bool
    ref: str
    test_kind: str
    capabilities: tuple[str, ...] = ()
    test_url: str = ""
    test_method: str = "GET"
    header_name: str = ""
    header_prefix: str = ""
    test_headers: dict[str, str] = field(default_factory=dict)
    test_body: dict[str, Any] | None = None
    note: str = ""
    via: str = "api_key"
    provider_hint: str = ""

    @property
    def supported(self) -> bool:
        """是否有可执行的连通性测试。"""
        return self.test_kind != "unsupported"

    @property
    def takes_key(self) -> bool:
        """只有 ``api_key`` 条目需要用户填密钥；订阅/CLI 条目走已有登录态。"""
        return self.via == "api_key"

    def to_dict(self) -> dict[str, Any]:
        """供 REST 返回的元数据（**不含任何密钥**）。"""
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "docs_url": self.docs_url,
            "optional": self.optional,
            "ref": self.ref,
            "test_kind": self.test_kind,
            "supported": self.supported,
            "capabilities": list(self.capabilities),
            "note": self.note,
            "via": self.via,
            "provider_hint": self.provider_hint,
        }

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "CatalogEntry":
        entry_id = str(raw.get("id") or "").strip()
        if not entry_id:
            raise CatalogError("目录项缺少 id")
        ref = str(raw.get("ref") or "").strip()
        try:
            validate_ref(ref)
        except InvalidCredentialRef as exc:
            raise CatalogError(f"目录项 {entry_id} 的 ref 非法：{ref!r}") from exc
        test_kind = str(raw.get("test_kind") or "").strip()
        if test_kind not in TEST_KINDS:
            raise CatalogError(f"目录项 {entry_id} 的 test_kind 必须是 {TEST_KINDS}")
        category = str(raw.get("category") or "other").strip()
        if category not in CATEGORIES:
            raise CatalogError(f"目录项 {entry_id} 的 category 必须是 {CATEGORIES}")
        via = str(raw.get("via") or "api_key").strip()
        if via not in VIA_KINDS:
            raise CatalogError(f"目录项 {entry_id} 的 via 必须是 {VIA_KINDS}")
        capabilities_raw = raw.get("capabilities")
        if capabilities_raw is None:
            capabilities_raw = []
        if not isinstance(capabilities_raw, list):
            raise CatalogError(f"目录项 {entry_id} 的 capabilities 必须是数组")
        capabilities: list[str] = []
        for value in capabilities_raw:
            capability = str(value or "").strip()
            if capability not in CAPABILITIES:
                raise CatalogError(
                    f"目录项 {entry_id} 的 capabilities 只能取 {CAPABILITIES}"
                )
            if capability not in capabilities:
                capabilities.append(capability)
        headers_raw = raw.get("test_headers") or {}
        body_raw = raw.get("test_body")
        if body_raw is not None and not isinstance(body_raw, Mapping):
            raise CatalogError(f"目录项 {entry_id} 的 test_body 必须是对象")
        return cls(
            id=entry_id,
            name=str(raw.get("name") or entry_id),
            category=category,
            docs_url=str(raw.get("docs_url") or ""),
            optional=bool(raw.get("optional", True)),
            ref=ref,
            test_kind=test_kind,
            capabilities=tuple(capabilities),
            test_url=str(raw.get("test_url") or ""),
            test_method=str(raw.get("test_method") or "GET").upper(),
            header_name=str(raw.get("header_name") or ""),
            header_prefix=str(raw.get("header_prefix") or ""),
            test_headers={str(k): str(v) for k, v in headers_raw.items()}
            if isinstance(headers_raw, Mapping)
            else {},
            test_body=dict(body_raw) if isinstance(body_raw, Mapping) else None,
            note=str(raw.get("note") or ""),
            via=via,
            provider_hint=str(raw.get("provider_hint") or ""),
        )


def catalog_path() -> Path:
    """定位目录文件：环境变量 → 仓库根 ``config/`` → ``backend/config/``。"""

    override = os.environ.get(CATALOG_ENV_VAR, "").strip()
    if override:
        return Path(override).expanduser()
    home = os.environ.get("DEV_SWARM_HOME", "").strip()
    if home:
        user_file = Path(home).expanduser() / "config" / CATALOG_FILENAME
        if user_file.is_file():
            return user_file
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "config" / CATALOG_FILENAME
        if candidate.is_file():
            return candidate
    # 都找不到时返回预期位置，让调用方拿到清晰的缺失错误。
    return here.parents[2] / "config" / CATALOG_FILENAME


def load_catalog(path: str | os.PathLike[str] | None = None) -> list[CatalogEntry]:
    """读取并校验目录；重复 id 直接报错（元数据必须唯一）。"""

    target = Path(path).expanduser() if path is not None else catalog_path()
    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise CatalogError(f"无法读取密钥目录 {target}：{exc.strerror or exc}") from exc
    try:
        document = json.loads(raw_text)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise CatalogError(f"密钥目录不是合法 JSON：{target}") from exc
    if not isinstance(document, Mapping):
        raise CatalogError(f"密钥目录根节点必须是对象：{target}")
    items = document.get("secrets")
    if not isinstance(items, list) or not items:
        raise CatalogError(f"密钥目录缺少非空 secrets 数组：{target}")

    entries: list[CatalogEntry] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, Mapping):
            raise CatalogError("密钥目录的 secrets 元素必须是对象")
        entry = CatalogEntry.from_mapping(item)
        if entry.id in seen:
            raise CatalogError(f"密钥目录 id 重复：{entry.id}")
        seen.add(entry.id)
        entries.append(entry)
    return entries


def get_entry(secret_id: str, entries: list[CatalogEntry] | None = None) -> CatalogEntry:
    """按 id 取一项；未知 id 抛 :class:`CatalogError`（API 层映射成 404）。"""

    for entry in entries if entries is not None else load_catalog():
        if entry.id == secret_id:
            return entry
    raise CatalogError(f"未知密钥：{secret_id}")
