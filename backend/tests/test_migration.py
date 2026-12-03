"""``storage/migration.py`` 的真实行为测试：DPAPI → .env 一次性迁移。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

from dev_swarm.storage import migration
from dev_swarm.storage.dotenv import parse
from dev_swarm.storage.paths import AppPaths

CATALOG = [
    SimpleNamespace(id="firecrawl", ref="cred:search:firecrawl", via="api_key"),
    SimpleNamespace(id="openai", ref="cred:provider:openai", via="api_key"),
    SimpleNamespace(id="openai-image", ref="cred:provider:openai", via="api_key"),
    SimpleNamespace(id="github", ref="cred:provider:github", via="api_key"),
    SimpleNamespace(id="hermes-image", ref="cred:provider:nous-image", via="subscription"),
]


class FakeVault:
    """最小保险库：模拟 ``DpapiVault.list_refs()/get()``，不碰真实 DPAPI。"""

    def __init__(self, entries=None, failing=()):
        self.entries = dict(entries or {})
        self.failing = set(failing)
        self.reads: list[str] = []

    def list_refs(self):
        return list(self.entries)

    def get(self, ref):
        self.reads.append(ref)
        if ref in self.failing:
            raise RuntimeError("decrypt failed")
        return self.entries[ref]


def _home(tmp_path) -> AppPaths:
    return AppPaths(tmp_path / "home")


def _dpapi(home: AppPaths) -> "object":
    path = home.config_dir / "secrets.dpapi"
    path.write_bytes(b"cipher-bytes")
    return path


def test_env_name_mapping():
    assert migration.env_name("cred:search:firecrawl", CATALOG) == "FIRECRAWL_API_KEY"
    assert migration.env_name("cred:provider:openai", CATALOG) == "OPENAI_API_KEY"
    assert migration.env_name("cred:provider:github", CATALOG) == "GITHUB_TOKEN"
    # 订阅类条目没有可写入的 Key。
    assert migration.env_name("cred:provider:nous-image", CATALOG) is None
    assert migration.env_name("cred:provider:unknown", CATALOG) is None
    assert migration.env_name("", CATALOG) is None


def test_env_name_uses_bundled_catalog_by_default():
    # 真实目录在仓库 config/secrets_catalog.json；不注入 entries 也应能映射。
    assert migration.env_name("cred:search:firecrawl") == "FIRECRAWL_API_KEY"


def test_migrate_success(tmp_path):
    home = _home(tmp_path)
    dpapi = _dpapi(home)
    vault = FakeVault(
        {
            "cred:search:firecrawl": "fc-secret",
            "cred:provider:openai": "sk-secret",
            "cred:provider:github": "ghp-secret",
        }
    )

    result = migration.migrate_dpapi_to_env(
        home,
        vault=vault,
        catalog=CATALOG,
        now=datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc),
    )

    assert result["ok"] is True
    assert result["migrated"] == 3
    assert result["migrated_at"] == "2026-12-04T10:00:00+00:00"

    env_text = (home.root / ".env").read_text(encoding="utf-8")
    assert env_text.startswith("# Koven 密钥")
    assert parse(env_text) == {
        "FIRECRAWL_API_KEY": "fc-secret",
        "OPENAI_API_KEY": "sk-secret",
        "GITHUB_TOKEN": "ghp-secret",
    }

    assert not dpapi.exists()
    backup = home.config_dir / "secrets.dpapi.bak"
    assert backup.read_bytes() == b"cipher-bytes"

    record = json.loads((home.root / "migration.json").read_text(encoding="utf-8"))
    assert record["dpapi_to_env"] == "2026-12-04T10:00:00+00:00"
    assert record["migrated"] == 3
    assert record["keys"] == ["FIRECRAWL_API_KEY", "GITHUB_TOKEN", "OPENAI_API_KEY"]

    # 幂等：已有 .env 后再次调用直接跳过，旧库备份保持不动。
    again = migration.migrate_dpapi_to_env(home, vault=vault, catalog=CATALOG)
    assert again["skipped"] == "env_exists"
    assert backup.read_bytes() == b"cipher-bytes"


def test_skip_when_env_exists_and_never_overwrite(tmp_path):
    home = _home(tmp_path)
    dpapi = _dpapi(home)
    (home.root / ".env").write_text("KEEP=1\n", encoding="utf-8")

    vault = FakeVault({"cred:search:firecrawl": "fc-secret"})
    result = migration.migrate_dpapi_to_env(home, vault=vault, catalog=CATALOG)

    assert result["ok"] is False
    assert result["skipped"] == "env_exists"
    assert (home.root / ".env").read_text(encoding="utf-8") == "KEEP=1\n"
    assert dpapi.exists()
    assert vault.reads == []  # 没有读任何密钥


def test_skip_when_dpapi_missing(tmp_path):
    home = _home(tmp_path)
    result = migration.migrate_dpapi_to_env(home, vault=FakeVault(), catalog=CATALOG)

    assert result["ok"] is False
    assert result["skipped"] == "no_dpapi"
    assert not (home.root / ".env").exists()


def test_empty_vault_skips_without_writing(tmp_path):
    home = _home(tmp_path)
    _dpapi(home)

    result = migration.migrate_dpapi_to_env(home, vault=FakeVault(), catalog=CATALOG)

    assert result["skipped"] == "no_secrets"
    assert not (home.root / ".env").exists()
    assert (home.config_dir / "secrets.dpapi").exists()


def test_decrypt_failure_aborts_without_losing_secrets(tmp_path):
    home = _home(tmp_path)
    dpapi = _dpapi(home)
    vault = FakeVault(
        {"cred:search:firecrawl": "fc-secret", "cred:provider:openai": "sk-secret"},
        failing={"cred:provider:openai"},
    )

    result = migration.migrate_dpapi_to_env(home, vault=vault, catalog=CATALOG)

    assert result["ok"] is False
    assert result["skipped"] == "migration_incomplete"
    assert result["failures"] == [
        {"ref": "cred:provider:openai", "reason": "decrypt_failed", "error": "RuntimeError"}
    ]
    assert not (home.root / ".env").exists()
    assert dpapi.exists()
    assert not (home.config_dir / "secrets.dpapi.bak").exists()
    assert not (home.root / "migration.json").exists()


def test_unmapped_ref_aborts_instead_of_dropping_it(tmp_path):
    home = _home(tmp_path)
    dpapi = _dpapi(home)
    vault = FakeVault({"cred:search:firecrawl": "fc-secret", "cred:mcp:x:y": "mcp-secret"})

    result = migration.migrate_dpapi_to_env(home, vault=vault, catalog=CATALOG)

    assert result["skipped"] == "migration_incomplete"
    assert result["failures"] == [{"ref": "cred:mcp:x:y", "reason": "no_env_name"}]
    assert not (home.root / ".env").exists()
    assert dpapi.exists()
