"""模型提供方预设（``config/provider_presets.json``）的只读加载与校验。

预设只解决一件事：用户不必手填协议 / base_url / 模型名。它**永远不含密钥本体**
（``api_key_prefix`` 只用于提示格式），Key 仍旧只写进 DPAPI 保险库。

设计约束：

- 文件是静态元数据，``id`` 全局唯一；``group`` / ``protocol`` 必须命中白名单，
  否则加载即报错，避免前端拿到半截数据；
- ``base_url`` 必须是 http(s) 地址（本地预设允许 http://127.0.0.1）；
- ``local`` 预设不要求 Key（Ollama / LM Studio / vLLM），保存时不得写空密文；
- 不编造端点：不确定的地址在 ``notes`` 里标「需确认」，界面不会把未测通过的
  状态显示成可用。

分层：本模块只依赖标准库与同包 ``vault``，不 import ``api`` / ``core``。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Mapping

__all__ = [
    "PRESET_BILLINGS",
    "PRESET_ENV_VAR",
    "PRESET_FILENAME",
    "PRESET_GROUPS",
    "PRESET_PROTOCOLS",
    "PresetError",
    "PresetVariant",
    "ProviderPreset",
    "get_preset",
    "load_presets",
    "presets_path",
]

#: 覆盖预设文件位置的环境变量（测试与便携版用）。
PRESET_ENV_VAR: Final[str] = "DEV_SWARM_PROVIDER_PRESETS"
#: 预设文件名；仓库根 ``config/provider_presets.json``。
PRESET_FILENAME: Final[str] = "provider_presets.json"
#: 分组顺序即界面 tab 顺序；``custom`` 不是真实厂商，是「自定义入口」。
PRESET_GROUPS: Final[tuple[str, ...]] = ("cn", "global", "gateway", "local", "custom")
#: 与 ``ProviderStore`` 的 type 一一对应，不引入第四种协议。
PRESET_PROTOCOLS: Final[tuple[str, ...]] = ("openai_compatible", "anthropic", "gemini")
#: 计费形态：``payg`` 按量付费，``plan`` 订阅 / Token Plan。同一厂商两种都有时
#: 端点不同，因此用 ``variants`` 表达，而不是让用户自己猜。
PRESET_BILLINGS: Final[tuple[str, ...]] = ("payg", "plan")

_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_HEADER_PATTERN = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}$")


class PresetError(RuntimeError):
    """预设文件缺失 / 不是合法 JSON / 字段非法（消息里不含任何密钥）。"""


@dataclass(frozen=True, slots=True)
class PresetVariant:
    """同一厂商的一种计费形态（按量付费 / 订阅），各自有独立端点。

    只出现在真正有两种形态的厂商上（小米 MiMo、Kimi Code、GLM Coding Plan）；
    没有 ``variants`` 的旧条目行为完全不变。
    """

    id: str
    label: str
    billing: str
    base_url: str
    models: tuple[str, ...] = ()
    docs_url: str = ""
    requires_url: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "billing": self.billing,
            "base_url": self.base_url,
            "models": list(self.models),
            "docs_url": self.docs_url,
            "requires_url": self.requires_url,
        }

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any], preset_id: str) -> "PresetVariant":
        variant_id = str(raw.get("id") or "").strip()
        if not _ID_PATTERN.match(variant_id):
            raise PresetError(f"预设 {preset_id} 的 variant id 非法：{variant_id!r}")
        billing = str(raw.get("billing") or "").strip()
        if billing not in PRESET_BILLINGS:
            raise PresetError(
                f"预设 {preset_id} 的 variant {variant_id} 的 billing 必须是 {PRESET_BILLINGS}"
            )
        requires_url = bool(raw.get("requires_url", False))
        base_url = str(raw.get("base_url") or "").strip()
        if not base_url and not requires_url:
            raise PresetError(
                f"预设 {preset_id} 的 variant {variant_id} 缺少 base_url"
                "（端点不确定时请标 requires_url 并留空，不要编造）"
            )
        if base_url and not base_url.startswith(("http://", "https://")):
            raise PresetError(
                f"预设 {preset_id} 的 variant {variant_id} 的 base_url 必须是 http(s) 地址"
            )
        models_raw = raw.get("models") or []
        if isinstance(models_raw, str):
            models_raw = [item.strip() for item in models_raw.split(",") if item.strip()]
        models = tuple(str(item).strip() for item in models_raw if str(item).strip())
        return cls(
            id=variant_id,
            label=str(raw.get("label") or variant_id),
            billing=billing,
            base_url=base_url.rstrip("/"),
            models=models,
            docs_url=str(raw.get("docs_url") or ""),
            requires_url=requires_url,
        )


@dataclass(frozen=True, slots=True)
class ProviderPreset:
    """一条预设：只描述「怎么连」，不描述「用谁的密钥」。"""

    id: str
    name: str
    group: str
    protocol: str
    base_url: str
    models: tuple[str, ...]
    api_key_prefix: str = ""
    docs_url: str = ""
    key_label: str = ""
    local: bool = False
    notes: str = ""
    #: 端点随账户/区域而定（小米套餐端点、自定义入口）：``base_url`` 为空，
    #: 保存时必须由用户填写，否则 from-preset 返回 400 ``BASE_URL_REQUIRED``。
    requires_url: bool = False
    #: 某些厂商（小米 MiMo）要求把密钥放进自定义头而不是 ``Authorization``。
    #: 非空时由 from-preset 生成 ``extra_headers={<header>: "{api_key}"}``，
    #: 适配器在发请求那一刻用保险库里的密钥替换占位符（明文不落 ``providers.json``）。
    key_header: str = ""
    #: 同一厂商的多种计费形态（按量付费 / 订阅）；为空表示只有一种端点，
    #: 旧条目不带该字段，行为与以前完全一致。
    variants: tuple[PresetVariant, ...] = ()

    @property
    def default_model(self) -> str:
        return self.models[0] if self.models else ""

    def variant(self, variant_id: str) -> PresetVariant | None:
        for variant in self.variants:
            if variant.id == variant_id:
                return variant
        return None

    @property
    def default_variant(self) -> PresetVariant | None:
        return self.variants[0] if self.variants else None

    def to_dict(self) -> dict[str, Any]:
        """供 REST / 前端使用；字段名与 JSON 保持一致。"""
        return {
            "id": self.id,
            "name": self.name,
            "group": self.group,
            "protocol": self.protocol,
            "base_url": self.base_url,
            "models": list(self.models),
            "api_key_prefix": self.api_key_prefix,
            "docs_url": self.docs_url,
            "key_label": self.key_label,
            "local": self.local,
            "notes": self.notes,
            "requires_url": self.requires_url,
            "key_header": self.key_header,
            "variants": [variant.to_dict() for variant in self.variants],
        }

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "ProviderPreset":
        entry_id = str(raw.get("id") or "").strip()
        if not _ID_PATTERN.match(entry_id):
            raise PresetError(f"预设 id 非法：{entry_id!r}")
        group = str(raw.get("group") or "").strip()
        if group not in PRESET_GROUPS:
            raise PresetError(f"预设 {entry_id} 的 group 必须是 {PRESET_GROUPS}")
        protocol = str(raw.get("protocol") or "").strip()
        if protocol not in PRESET_PROTOCOLS:
            raise PresetError(f"预设 {entry_id} 的 protocol 必须是 {PRESET_PROTOCOLS}")
        requires_url = bool(raw.get("requires_url", False))
        base_url = str(raw.get("base_url") or "").strip()
        if requires_url:
            # 端点由用户填写；留空合法，但一旦给了就必须是 http(s)。
            if base_url and not base_url.startswith(("http://", "https://")):
                raise PresetError(f"预设 {entry_id} 的 base_url 必须是 http(s) 地址")
        elif not base_url.startswith(("http://", "https://")):
            raise PresetError(f"预设 {entry_id} 的 base_url 必须是 http(s) 地址")
        models_raw = raw.get("models") or []
        if isinstance(models_raw, str):
            models_raw = [item.strip() for item in models_raw.split(",") if item.strip()]
        models = tuple(str(item).strip() for item in models_raw if str(item).strip())
        if not models and not requires_url:
            raise PresetError(f"预设 {entry_id} 至少要有一个模型，否则加进来也用不了")
        local = bool(raw.get("local", False))
        key_header = str(raw.get("key_header") or "").strip()
        if key_header and not _HEADER_PATTERN.match(key_header):
            raise PresetError(f"预设 {entry_id} 的 key_header 不是合法 HTTP 头名")
        variants_raw = raw.get("variants") or []
        if not isinstance(variants_raw, list):
            raise PresetError(f"预设 {entry_id} 的 variants 必须是数组")
        variants: list[PresetVariant] = []
        seen_variants: set[str] = set()
        for item in variants_raw:
            if not isinstance(item, Mapping):
                raise PresetError(f"预设 {entry_id} 的 variants 元素必须是对象")
            variant = PresetVariant.from_mapping(item, entry_id)
            if variant.id in seen_variants:
                raise PresetError(f"预设 {entry_id} 的 variant id 重复：{variant.id}")
            seen_variants.add(variant.id)
            variants.append(variant)
        if variants and not base_url and not requires_url:
            raise PresetError(
                f"预设 {entry_id} 有 variants 但自身 base_url 为空；请标 requires_url 或填端点"
            )
        return cls(
            id=entry_id,
            name=str(raw.get("name") or entry_id).strip() or entry_id,
            group=group,
            protocol=protocol,
            base_url=base_url.rstrip("/"),
            models=models,
            api_key_prefix=str(raw.get("api_key_prefix") or ""),
            docs_url=str(raw.get("docs_url") or ""),
            key_label=str(raw.get("key_label") or f"粘贴 {raw.get('name') or entry_id} 密钥"),
            local=local,
            notes=str(raw.get("notes") or ""),
            requires_url=requires_url,
            key_header=key_header,
            variants=tuple(variants),
        )


def presets_path() -> Path:
    """定位预设文件：环境变量 → 仓库根 ``config/`` → 包内兜底路径。"""

    override = os.environ.get(PRESET_ENV_VAR, "").strip()
    if override:
        return Path(override).expanduser()
    # 用户可见配置优先：<DEVSWARM_HOME>/config/provider_presets.json
    home = os.environ.get("DEV_SWARM_HOME", "").strip()
    if home:
        user_file = Path(home).expanduser() / "config" / PRESET_FILENAME
        if user_file.is_file():
            return user_file
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "config" / PRESET_FILENAME
        if candidate.is_file():
            return candidate
    return here.parents[2] / "config" / PRESET_FILENAME


@dataclass(frozen=True, slots=True)
class PresetCatalog:
    """一次加载结果：预设有序列表 + 分组元数据（保持文件里的顺序）。"""

    presets: tuple[ProviderPreset, ...]
    groups: tuple[dict[str, str], ...] = field(default_factory=tuple)


def load_presets(path: str | os.PathLike[str] | None = None) -> PresetCatalog:
    """读取并校验预设；重复 id / 非法字段直接报错（不静默丢项）。"""

    target = Path(path).expanduser() if path is not None else presets_path()
    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise PresetError(f"无法读取提供方预设 {target}：{exc.strerror or exc}") from exc
    try:
        document = json.loads(raw_text)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise PresetError(f"提供方预设不是合法 JSON：{target}") from exc
    if not isinstance(document, Mapping):
        raise PresetError(f"提供方预设根节点必须是对象：{target}")
    items = document.get("presets")
    if not isinstance(items, list) or not items:
        raise PresetError(f"提供方预设缺少非空 presets 数组：{target}")

    presets: list[ProviderPreset] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, Mapping):
            raise PresetError("提供方预设的 presets 元素必须是对象")
        preset = ProviderPreset.from_mapping(item)
        if preset.id in seen:
            raise PresetError(f"提供方预设 id 重复：{preset.id}")
        seen.add(preset.id)
        presets.append(preset)

    groups_raw = document.get("groups")
    groups: list[dict[str, str]] = []
    if isinstance(groups_raw, list):
        for item in groups_raw:
            if not isinstance(item, Mapping):
                continue
            group_id = str(item.get("id") or "").strip()
            if group_id in PRESET_GROUPS:
                groups.append({"id": group_id, "label": str(item.get("label") or group_id)})
    if not groups:
        groups = [{"id": group, "label": group} for group in PRESET_GROUPS]

    return PresetCatalog(presets=tuple(presets), groups=tuple(groups))


def get_preset(
    preset_id: str, catalog: PresetCatalog | None = None
) -> ProviderPreset:
    """按 id 取一条；未知 id 抛 :class:`PresetError`（API 层映射成 404）。"""

    loaded = catalog or load_presets()
    for preset in loaded.presets:
        if preset.id == preset_id:
            return preset
    raise PresetError(f"未知提供方预设：{preset_id}")
