"""提供方目录（**唯一事实源**）：OAuth 订阅 / 官方 CLI / API Key 三类入口由这里派生。

为什么要有这个模块（真机 2026-12-05）：

同一条 Codex 在三个页面出现三种状态——「提供方」查不到、「登录与订阅」显示已连接、
「工具与密钥 → 订阅提供」里又有一条。根因不是某个组件写错，而是**三处各有一份清单**：

- `providers/oauth/registry.py`：OAuth 订阅（nous / xai / minimax / openrouter …）
- `secrets/cli_import.py`：官方 CLI 登录（codex / qwen / anthropic …）
- `config/provider_presets.json` + `config/secrets_catalog.json`：API Key 与"订阅提供"卡片

本模块把三者**读成一份** ``ProviderEntry`` 列表，API 只下发这一份；前端不允许再写清单。
优先级（同一 id 出现在多处时）：oauth > cli > subscription > api_key ——
登录方式越"官方"，越应该作为该 provider 的主入口。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Final, Iterable

from .oauth.registry import PROVIDER_SPECS

__all__ = ["ProviderEntry", "build_catalog", "catalog_ids"]

#: ``auth_kind`` 取值（**认证方式**：怎么拿到凭据）。
AUTH_KINDS: Final[tuple[str, ...]] = ("oauth", "cli", "subscription", "api_key", "local")

#: ``surface`` 取值（**用户看到的入口在哪一栏**）。和 ``auth_kind`` 不是一回事：
#: OpenRouter 的 OAuth 换回的就是普通 API Key —— 认证方式 oauth，入口却是「提供方 / API Key」，
#: 放进「登录与订阅」等于告诉用户"这是个订阅"，真机 2026-12-05 用户原话：想一出是一出。
SURFACES: Final[tuple[str, ...]] = ("subscription_login", "official_cli", "api_key", "local")

#: OAuth 里"换回来的是 Key、不是订阅额度"的 provider：入口归 API Key 栏。
_KEY_EXCHANGE_OAUTH: Final[frozenset[str]] = frozenset({"openrouter"})

#: 登录方式优先级：小 = 更"官方"，同一 id 只保留最高优先级那条。
_RANK: Final[dict[str, int]] = {"oauth": 0, "cli": 1, "subscription": 2, "api_key": 3, "local": 4}

#: 同品牌多入口共用一张图：图标文件名 = 这里的 ``logo_id``（= 仓库 assets/providers/<id>.*）。
#: 规则是「一个 concept 一个 catalog id」，所以国内/国际站、兼容端点都不许各复制一份图。
_LOGO_ALIASES: Final[dict[str, str]] = {
    "gemini-openai": "gemini",
    "minimax-cn": "minimax",
    "minimax-intl": "minimax",
    "moonshot-intl": "moonshot",
}

#: 内置配置目录（两份副本必须逐字节一致，见 docs/packaging.md §4）。
_CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"


@dataclass(frozen=True, slots=True)
class ProviderEntry:
    """一个提供方在 UI 上的唯一表示。"""

    id: str
    label: str
    logo_id: str
    auth_kind: str
    #: OAuth provider id（``auth_kind == "oauth"``）。
    oauth_provider: str = ""
    #: CLI 源 id（``auth_kind == "cli"``）。
    cli_source: str = ""
    #: provider_presets.json 里的 preset id（``auth_kind`` 为 api_key/local）。
    preset_id: str = ""
    #: 入口归属：决定它出现在设置页的哪一栏（前端只按它分组）。
    surface: str = "api_key"
    #: False = 官方明确不支持第三方接入：**不进入任何可登录列表**，只用于解释。
    supported: bool = True
    #: 一句话说明（"先在终端运行 codex login" 之类），由各来源提供。
    how_to: str = ""

    def public(self) -> dict[str, object]:
        return {
            "id": self.id,
            "label": self.label,
            "logo_id": self.logo_id,
            "auth_kind": self.auth_kind,
            "surface": self.surface,
            "oauth_provider": self.oauth_provider,
            "cli_source": self.cli_source,
            "preset_id": self.preset_id,
            "supported": self.supported,
            "how_to": self.how_to,
        }


def _oauth_entries() -> Iterable[ProviderEntry]:
    for name, spec in PROVIDER_SPECS.items():
        if spec.flow == "unsupported":
            # 不支持的 OAuth provider 不进目录：列表里出现不可点的行等于制造信息。
            continue
        yield ProviderEntry(
            id=name,
            label=spec.label,
            logo_id=name,
            auth_kind="oauth",
            oauth_provider=name,
            surface="api_key" if name in _KEY_EXCHANGE_OAUTH else "subscription_login",
            supported=True,
            how_to="点登录后在浏览器完成授权",
        )


def _cli_entries() -> Iterable[ProviderEntry]:
    """官方 CLI 登录源。

    直接读 ``secrets.cli_import.CLI_SOURCES`` 会跨层（secrets 与 providers 同层，
    但语义上 providers 不该 import secrets），所以这里只保留 catalog 需要的最小
    元数据，由 :func:`build_catalog` 与真实源做一致性校验（见 tests）。
    """

    # 与 secrets/cli_import.py 的源表一一对应；不支持的源直接不给 entry。
    rows = (
        ("codex", "Codex CLI", "openai", "先在终端运行 codex login"),
        ("qwen", "Qwen Code", "dashscope-qwen", "先在终端运行 qwen login"),
        ("anthropic", "Claude Code", "anthropic", "先在终端运行 claude setup-token"),
    )
    for source, label, logo_id, how_to in rows:
        yield ProviderEntry(
            id=source,
            label=label,
            logo_id=logo_id,
            auth_kind="cli",
            cli_source=source,
            surface="official_cli",
            supported=True,
            how_to=how_to,
        )


def _preset_entries() -> Iterable[ProviderEntry]:
    path = _CONFIG_DIR / "provider_presets.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # pragma: no cover - 配置缺失时退回空表
        return
    for preset in payload.get("presets") or ():
        preset_id = str(preset.get("id") or "").strip()
        if not preset_id:
            continue
        yield ProviderEntry(
            id=preset_id,
            label=str(preset.get("label") or preset.get("name") or preset_id),
            logo_id=_LOGO_ALIASES.get(preset_id, preset_id),
            auth_kind="api_key",
            preset_id=preset_id,
            surface="api_key",
            supported=True,
            how_to="填 API Key",
        )


def build_catalog() -> tuple[ProviderEntry, ...]:
    """合并三类来源，按 :data:`_RANK` 去重，返回稳定排序的目录。"""

    # 去重键是 (id, auth_kind)：同一个 provider 可以**同时**有订阅登录和 API Key 两种入口
    # （xai / anthropic / openrouter 都是这样）。只按 id 去重会把 Key 入口吞掉——
    # 真机 2026-12-05 审计实测：anthropic 只剩 cli、xai 只剩 oauth、openrouter 只剩 OAuth。
    best: dict[tuple[str, str], ProviderEntry] = {}
    for entry in (*_oauth_entries(), *_cli_entries(), *_preset_entries()):
        best.setdefault((entry.id, entry.auth_kind), entry)
    return tuple(
        sorted(best.values(), key=lambda item: (item.surface, _RANK[item.auth_kind], item.id))
    )


@lru_cache(maxsize=1)
def catalog_ids() -> frozenset[str]:
    """全部 provider id（契约测试用）。"""

    return frozenset(entry.id for entry in build_catalog())
