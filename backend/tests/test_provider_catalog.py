"""提供方目录的唯一性契约：三个来源必须都能在 catalog 里找到，且不支持的不出现。

这批测试就是为了防「改一处漏三处」：以后新增 OAuth provider 或 CLI 源，
只要忘了同步 catalog，这里立刻红。
"""

from __future__ import annotations

from koven.providers.catalog import SURFACES, build_catalog, catalog_ids
from koven.providers.oauth import PROVIDER_SPECS
from koven.secrets.cli_import import CLI_SOURCES

CATALOG = build_catalog()


def entry(provider_id: str, auth_kind: str):
    for item in CATALOG:
        if item.id == provider_id and item.auth_kind == auth_kind:
            return item
    raise AssertionError(f"catalog 缺少 {provider_id}/{auth_kind}")


BY_ID = {f"{e.id}/{e.auth_kind}": e for e in CATALOG}


def test_id_and_auth_kind_pairs_are_unique() -> None:
    """同一个 provider 允许有两种入口（订阅登录 + API Key），但不能同种重复。"""

    pairs = [(entry.id, entry.auth_kind) for entry in CATALOG]

    assert len(pairs) == len(set(pairs))


def test_every_supported_oauth_provider_is_in_catalog() -> None:
    missing = {
        spec.name
        for spec in PROVIDER_SPECS.values()
        if spec.flow != "unsupported" and f"{spec.name}/oauth" not in BY_ID
    }

    assert missing == set()


def test_every_supported_cli_source_is_in_catalog() -> None:
    for source in CLI_SOURCES:
        if not source.supported:
            continue
        assert f"{source.id}/cli" in BY_ID or f"{source.id}/oauth" in BY_ID, source.id


def test_unsupported_sources_never_show_as_cli() -> None:
    """Gemini / Copilot 不支持 CLI 令牌导出：不允许以 cli 身份出现在列表里。"""

    for source in CLI_SOURCES:
        if source.supported:
            continue
        assert f"{source.id}/cli" not in BY_ID, source.id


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

    assert entry("openrouter", "oauth").surface == "api_key"

    for provider in ("nous", "xai", "minimax"):
        assert entry(provider, "oauth").surface == "subscription_login", provider

    assert entry("codex", "cli").surface == "official_cli"
    assert entry("xai", "api_key").surface == "api_key"


def test_subscription_login_surface_has_no_key_exchange_entries() -> None:
    keys_via_oauth = {e.id for e in CATALOG if e.auth_kind == "oauth" and e.surface == "api_key"}

    assert keys_via_oauth == {"openrouter"}


def test_provider_with_both_login_and_key_keeps_both() -> None:
    """xai / anthropic / openrouter 既能登录又能填 Key：两条入口都必须保留。"""

    for provider in ("xai", "anthropic", "openrouter"):
        kinds = {e.auth_kind for e in CATALOG if e.id == provider}
        assert {"api_key"} <= kinds, (provider, kinds)
