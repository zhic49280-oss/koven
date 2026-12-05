"""提供方目录的唯一性契约：三个来源必须都能在 catalog 里找到，且不支持的不出现。

这批测试就是为了防「改一处漏三处」：以后新增 OAuth provider 或 CLI 源，
只要忘了同步 catalog，这里立刻红。
"""

from __future__ import annotations

from koven.providers.catalog import build_catalog, catalog_ids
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
