"""供应商密钥来源：``key_source`` 必须如实反映保险库 / 环境变量，且绝不泄露值。

覆盖卡片要求的四种组合，外加「自定义 id 的键名不在 .env 白名单」提示。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dev_swarm.api.providers import ProviderOut
from dev_swarm.providers.store import ProviderStore
from dev_swarm.providers.vault import MemoryVault
from dev_swarm.storage.paths import AppPaths

#: 显然虚假的测试值：只用于判断「是否泄漏」，不参与业务。
VAULT_SECRET = "«redacted:sk-…»"
ENV_SECRET = "«redacted:sk-…»"


def _store(tmp_path: Path) -> ProviderStore:
    return ProviderStore(AppPaths(tmp_path / "key-source-home"), vault=MemoryVault())


def _seed(store: ProviderStore, provider_id: str = "deepseek", kind: str = "openai") -> None:
    store.create(
        {
            "id": provider_id,
            "name": provider_id,
            "type": kind,
            "base_url": "https://api.example.com/v1",
            "default_model": "test-model",
        },
        None,
    )


def _only(store: ProviderStore) -> dict:
    items = store.list()
    assert len(items) == 1
    return items[0]


def test_vault_wins_when_both_sources_have_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    _seed(store)
    store.vault.set("cred:provider:deepseek", VAULT_SECRET)
    monkeypatch.setenv("DEEPSEEK_API_KEY", ENV_SECRET)

    record = _only(store)

    assert record["has_key"] is True
    assert record["key_source"] == "vault"
    assert ProviderOut(**record).key_source == "vault"
    dumped = json.dumps(record, ensure_ascii=False)
    assert VAULT_SECRET not in dumped
    assert ENV_SECRET not in dumped


def test_env_only_is_reported_as_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    _seed(store)
    monkeypatch.setenv("DEEPSEEK_API_KEY", ENV_SECRET)

    record = _only(store)

    assert record["has_key"] is True
    assert record["key_source"] == "env"
    assert ENV_SECRET not in json.dumps(record, ensure_ascii=False)


def test_vault_only_is_reported_as_vault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    _seed(store)
    store.vault.set("cred:provider:deepseek", VAULT_SECRET)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    record = _only(store)

    assert record["has_key"] is True
    assert record["key_source"] == "vault"
    assert record["key_pending_allowlist"] is False


def test_neither_source_reports_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    _seed(store)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    record = _only(store)

    assert record["has_key"] is False
    assert record["key_source"] == ""
    assert record["key_pending_allowlist"] is False


def test_non_allowlisted_dotenv_key_is_flagged_without_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    _seed(store, provider_id="my-custom", kind="openai_compatible")
    monkeypatch.delenv("MY_CUSTOM_API_KEY", raising=False)
    store.paths.root.mkdir(parents=True, exist_ok=True)
    (store.paths.root / ".env").write_text(
        f"MY_CUSTOM_API_KEY={ENV_SECRET}\n", encoding="utf-8"
    )

    record = _only(store)

    assert record["has_key"] is False
    assert record["key_source"] == ""
    assert record["key_pending_allowlist"] is True
    assert ENV_SECRET not in json.dumps(record, ensure_ascii=False)


def test_allowlisted_dotenv_key_not_yet_loaded_is_not_flagged_as_allowlist_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    _seed(store)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    (store.paths.root / ".env").write_text(
        f"DEEPSEEK_API_KEY={ENV_SECRET}\n", encoding="utf-8"
    )

    record = _only(store)

    # 没注入 os.environ 时确实还不生效，但这不是「白名单」问题。
    assert record["key_source"] == ""
    assert record["key_pending_allowlist"] is False
