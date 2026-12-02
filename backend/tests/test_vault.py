"""P1-06 行为测试：DPAPI 保险库、原子持久化、ref 校验与脱敏。

约束：

- **真实 Windows 上必须跑真 DPAPI**（不 mock、不 skip）：用例先断言
  ``DpapiVault.is_supported()``，然后完成 加密 → 新建实例 → 解密 的闭环；
- 所有磁盘写入只发生在仓库内 ``.tmp/vault-home``，不污染用户目录；
- 明文断言覆盖数据根下**每一个文件**（含临时文件/损坏备份），不只主密文库。
"""

from __future__ import annotations

import base64
import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from dev_swarm.providers import vault as vault_mod
from dev_swarm.providers.vault import (
    CRYPTPROTECT_UI_FORBIDDEN,
    SECRETS_FILENAME,
    DpapiVault,
    InvalidCredentialRef,
    MemoryVault,
    VaultUnsupportedError,
    create_default_vault,
    mask_secret,
)
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp"
VAULT_HOME = TMP_ROOT / "vault-home"


@pytest.fixture()
def vault_home() -> Iterator[Path]:
    """隔离数据根 ``<repo>/.tmp/vault-home``；用例结束彻底删除。"""
    shutil.rmtree(VAULT_HOME, ignore_errors=True)
    VAULT_HOME.mkdir(parents=True, exist_ok=True)
    try:
        yield VAULT_HOME
    finally:
        shutil.rmtree(VAULT_HOME, ignore_errors=True)


def _all_file_bytes(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


# ---------------------------------------------------------------------------
# DPAPI 真加密闭环
# ---------------------------------------------------------------------------


def test_dpapi_roundtrip_survives_new_instance(vault_home: Path) -> None:
    assert DpapiVault.is_supported(), "必须在真实 Windows 上运行 DpapiVault，不允许 skip"

    ref = "cred:provider:openai_main"
    secret = "sk-live-0123456789abcdefF2C9"
    vault = DpapiVault(AppPaths(vault_home))
    vault.set(ref, secret)
    assert vault.get(ref) == secret
    assert vault.has(ref) is True
    assert vault.list_refs() == [ref]

    # 重建全新实例：只能从磁盘密文 + 当前 Windows 用户密钥还原，证明确实走了 DPAPI。
    rebuilt = DpapiVault(AppPaths(vault_home))
    assert rebuilt.get(ref) == secret

    # 覆盖写也必须是新密文且能还原。
    secret2 = "sk-live-second-value-77aa"
    rebuilt.set(ref, secret2)
    assert DpapiVault(AppPaths(vault_home)).get(ref) == secret2


def test_dpapi_disk_contains_only_ciphertext(vault_home: Path) -> None:
    provider_ref = "cred:provider:openai_main"
    search_ref = "cred:search:tavily"
    mcp_ref = "cred:mcp:github:GITHUB_TOKEN"
    provider_secret = "PLAINTEXT_MARKER_PROVIDER_9c1d77"
    search_secret = "PLAINTEXT_MARKER_SEARCH_4b2e88"
    mcp_secret = "PLAINTEXT_MARKER_MCP_5f0a99"

    vault = DpapiVault(AppPaths(vault_home))
    vault.set(provider_ref, provider_secret)
    vault.set(search_ref, search_secret)
    vault.set(mcp_ref, mcp_secret)

    target = vault_home / "config" / SECRETS_FILENAME
    assert target.is_file()
    raw = target.read_bytes()

    document = json.loads(raw.decode("utf-8"))
    assert document["version"] == 1
    assert sorted(document["entries"]) == sorted([provider_ref, search_ref, mcp_ref])
    for ref, encoded in document["entries"].items():
        assert isinstance(encoded, str) and encoded
        cipher = base64.b64decode(encoded, validate=True)
        assert cipher, f"{ref} 的密文为空"

    # 数据根下任何文件（含 .tmp / .corrupt / 日志）都不允许出现明文子串。
    for name, data in _all_file_bytes(vault_home).items():
        for secret in (provider_secret, search_secret, mcp_secret):
            assert secret.encode("utf-8") not in data, f"{name} 泄露了明文 {secret}"

    # 原子替换后不留半截临时文件。
    assert list((vault_home / "config").glob("*.tmp")) == []


def test_dpapi_passes_ui_forbidden_and_frees_both_blobs(
    vault_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, int]] = []
    freed: list[bool] = []

    real_protect = vault_mod._protect_data
    real_unprotect = vault_mod._unprotect_data
    real_free = vault_mod._free_local

    def spy_protect(data: bytes, flags: int = CRYPTPROTECT_UI_FORBIDDEN) -> bytes:
        calls.append(("protect", flags))
        return real_protect(data, flags)

    def spy_unprotect(data: bytes, flags: int = CRYPTPROTECT_UI_FORBIDDEN) -> bytes:
        calls.append(("unprotect", flags))
        return real_unprotect(data, flags)

    def spy_free(pointer) -> None:
        freed.append(bool(pointer))
        real_free(pointer)

    monkeypatch.setattr(vault_mod, "_protect_data", spy_protect)
    monkeypatch.setattr(vault_mod, "_unprotect_data", spy_unprotect)
    monkeypatch.setattr(vault_mod, "_free_local", spy_free)

    assert CRYPTPROTECT_UI_FORBIDDEN == 0x01
    vault = DpapiVault(AppPaths(vault_home))
    vault.set("cred:search:brave", "brave-secret-value-1234")
    assert vault.get("cred:search:brave") == "brave-secret-value-1234"

    # 生产路径必须原样传 0x01；不能省略 UI_FORBIDDEN。
    assert calls == [("protect", CRYPTPROTECT_UI_FORBIDDEN), ("unprotect", CRYPTPROTECT_UI_FORBIDDEN)]
    # protect / unprotect 各有一块系统分配的 DATA_BLOB，必须各 LocalFree 一次。
    assert freed == [True, True]


def test_corrupt_vault_file_is_quarantined(vault_home: Path) -> None:
    paths = AppPaths(vault_home)
    target = paths.config_dir / SECRETS_FILENAME
    target.write_text("{ definitely not json", encoding="utf-8")

    vault = DpapiVault(paths)
    assert vault.list_refs() == []
    assert target.with_name(SECRETS_FILENAME + ".corrupt").is_file()
    assert not target.exists()


# ---------------------------------------------------------------------------
# ref 白名单
# ---------------------------------------------------------------------------

BAD_REFS: tuple[Any, ...] = (
    "",
    "provider:openai",
    "cred:unknown:abc",
    "cred:provider:",
    "cred:provider:a:b",
    "cred:mcp:github",
    "cred:mcp::TOKEN",
    "cred:mcp:github:",
    "cred:search:../evil",
    "cred:provider:has space",
    "cred:provider:" + "x" * 200,
    None,
    123,
)


def test_invalid_ref_prefixes_are_rejected_everywhere(vault_home: Path) -> None:
    vault = DpapiVault(AppPaths(vault_home))
    for bad in BAD_REFS:
        with pytest.raises(ValueError):
            vault.set(bad, "value")
        with pytest.raises(ValueError):
            vault.get(bad)
        with pytest.raises(ValueError):
            vault.delete(bad)
        with pytest.raises(ValueError):
            vault.has(bad)

    # 一个都没写进去，且非法写入不得创建密文库。
    assert vault.list_refs() == []
    assert not (vault_home / "config" / SECRETS_FILENAME).exists()


def test_empty_secret_rejected(vault_home: Path) -> None:
    vault = DpapiVault(AppPaths(vault_home))
    with pytest.raises(ValueError):
        vault.set("cred:provider:openai_main", "")
    with pytest.raises(TypeError):
        vault.set("cred:provider:openai_main", b"bytes-not-allowed")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# mask_secret：四种输入
# ---------------------------------------------------------------------------


def test_mask_secret_four_cases() -> None:
    normal = "sk-live-0123456789abcdefF2C9"
    short = "abcde"
    empty = ""
    long = "LONG" + "x" * 150 + "9zQ1"

    assert mask_secret(normal) == "sk-****F2C9"
    assert mask_secret(short) == "*****"
    assert mask_secret(empty) == ""
    assert mask_secret(long) == "LON****9zQ1"

    # 脱敏结果不得包含任何明文片段，且重复脱敏幂等。
    for value in (normal, long):
        masked = mask_secret(value)
        assert value not in masked
        assert mask_secret(masked) == masked
    assert mask_secret(None) == ""


# ---------------------------------------------------------------------------
# MemoryVault（非 Windows 降级）
# ---------------------------------------------------------------------------


def test_memory_vault_matches_contract_without_disk(vault_home: Path) -> None:
    vault = MemoryVault(AppPaths(vault_home))
    assert isinstance(vault, MemoryVault)
    assert vault.set("cred:mcp:github:GITHUB_TOKEN", "ghp_memory_secret_1234") is None
    vault.set("cred:provider:openai_main", "sk-memory-secret-5678")

    assert vault.get("cred:mcp:github:GITHUB_TOKEN") == "ghp_memory_secret_1234"
    assert vault.has("cred:provider:openai_main") is True
    assert vault.list_refs() == [
        "cred:mcp:github:GITHUB_TOKEN",
        "cred:provider:openai_main",
    ]
    assert vault.keys() == (
        "cred:mcp:github:GITHUB_TOKEN",
        "cred:provider:openai_main",
    )
    assert len(vault) == 2

    assert vault.delete("cred:provider:openai_main") is True
    assert vault.delete("cred:provider:openai_main") is False
    assert vault.has("cred:provider:openai_main") is False
    with pytest.raises(KeyError):
        vault.get("cred:provider:openai_main")
    with pytest.raises(ValueError):
        vault.set("provider:openai", "x")

    # 纯内存实现绝不落盘。
    assert _all_file_bytes(vault_home) == {}


def test_default_vault_falls_back_when_dpapi_unsupported(
    vault_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(DpapiVault, "is_supported", staticmethod(lambda: False))

    vault = create_default_vault(AppPaths(vault_home))
    assert isinstance(vault, MemoryVault)
    vault.set("cred:search:tavily", "tvly-fallback-secret-0011")
    assert vault.get("cred:search:tavily") == "tvly-fallback-secret-0011"

    with pytest.raises(VaultUnsupportedError):
        DpapiVault(AppPaths(vault_home))

    # 降级路径不得偷偷把明文或密文写盘。
    assert _all_file_bytes(vault_home) == {}


def test_validate_ref_rejects_and_accepts_three_families() -> None:
    from dev_swarm.providers.vault import validate_ref

    for good in (
        "cred:provider:openai_main",
        "cred:search:brave-search",
        "cred:mcp:github:GITHUB_TOKEN",
        "cred:mcp:my.server-1:SOME_ENV_2",
    ):
        assert validate_ref(good) == good

    for bad in BAD_REFS:
        with pytest.raises(InvalidCredentialRef):
            validate_ref(bad)
