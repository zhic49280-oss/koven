"""提供方目录的唯一性契约：三个来源必须都能在 catalog 里找到，且不支持的不出现。

这批测试就是为了防「改一处漏三处」：以后新增 OAuth provider 或 CLI 源，
只要忘了同步 catalog，这里立刻红。
"""

from __future__ import annotations

from koven.providers.catalog import SURFACES, build_catalog, catalog_ids
from koven.providers.oauth import PROVIDER_SPECS
from koven.secrets.cli_import import CLI_SOURCES

CATALOG = build_catalog()
BY_ID = {entry.id: entry for entry in CATALOG}


def test_ids_are_unique() -> None:
    ids = [entry.id for entry in CATALOG]

    assert len(ids) == len(set(ids))


def test_every_supported_oauth_provider_is_in_catalog() -> None:
    missing = {
        spec.name
        for spec in PROVIDER_SPECS.values()
        if spec.flow != "unsupported" and spec.name not in BY_ID
    }

    assert missing == set()


def test_every_supported_cli_source_is_in_catalog() -> None:
    for source in CLI_SOURCES:
        if not source.supported:
            continue
        entry = BY_ID.get(source.id)
        assert entry is not None, source.id
        assert entry.auth_kind in {"cli", "oauth"}, (source.id, entry.auth_kind)


def test_unsupported_sources_never_show_as_cli() -> None:
    """Gemini / Copilot 不支持 CLI 令牌导出：不允许以 cli 身份出现在列表里。"""

    for source in CLI_SOURCES:
        if source.supported:
            continue
        entry = BY_ID.get(source.id)
        if entry is not None:
            assert entry.auth_kind != "cli", source.id


def test_every_entry_has_a_logo_id() -> None:
    for entry in CATALOG:
        assert entry.logo_id, entry.id


def test_catalog_is_non_empty_and_has_oauth() -> None:
    assert catalog_ids()
    assert any(entry.auth_kind == "oauth" for entry in CATALOG)


def test_surface_values_are_known() -> None:
    for entry in CATALOG:
        assert entry.surface in SURFACES, entry.id


def test_surface_follows_the_product_not_the_auth_mechanism() -> None:
    """OpenRouter 用 OAuth 换 Key，但它不是订阅，入口必须落在 API Key 栏。"""

    assert BY_ID["openrouter"].auth_kind == "oauth"
    assert BY_ID["openrouter"].surface == "api_key"

    for provider in ("nous", "xai", "minimax"):
        assert BY_ID[provider].surface == "subscription_login", provider

    assert BY_ID["codex"].surface == "official_cli"


def test_subscription_login_surface_has_no_key_exchange_entries() -> None:
    keys_via_oauth = {e.id for e in CATALOG if e.auth_kind == "oauth" and e.surface == "api_key"}

    assert keys_via_oauth == {"openrouter"}
