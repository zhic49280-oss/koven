"""官方 CLI 登录令牌读取的验收（``oauth_cli_import``）。

验收点：

1. ``anthropic`` 读取 ``CLAUDE_CODE_OAUTH_TOKEN``（``claude setup-token`` 的产物），
   没有该变量时回退 ``claude login`` 的 ``.credentials.json``；
2. ``hermes`` 源已移除——Nous 走原生设备码登录，不再从 Hermes 账号库读凭据；
3. 每个源都带 ``how_to`` / ``group_label`` / ``action_label``（UI 不再自己拼文案）；
4. 扫描与读取（``import_source``）的返回体都不含令牌本体，且源文件 sha256 不变；
5. Gemini / Copilot 官方没有令牌路径 → ``unsupported``，即使本地有文件也不读。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from koven.providers.vault import MemoryVault
from koven.secrets import cli_import

#: 形态与真实令牌一致但显然虚假（≥16 字符，字符集通过 ``_SAFE_VALUE``）。
FAKE_CLAUDE_TOKEN = "test-claude-setup-token-0123456789abcdef"
FAKE_CLAUDE_FILE_TOKEN = "test-claude-file-token-fedcba9876543210"
FAKE_CODEX_KEY = "test-codex-api-key-0123456789abcdef"
FAKE_QWEN_TOKEN = "test-qwen-access-token-0123456789abcdef"
FAKE_GEMINI_TOKEN = "test-gemini-token-0123456789abcdef"

ALL_TOKENS = (
    FAKE_CLAUDE_TOKEN,
    FAKE_CLAUDE_FILE_TOKEN,
    FAKE_CODEX_KEY,
    FAKE_QWEN_TOKEN,
    FAKE_GEMINI_TOKEN,
)


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CODEX_HOME", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)


# ---------------------------------------------------------------------------
# 1. anthropic：环境变量优先，其次本地凭据文件
# ---------------------------------------------------------------------------


def test_anthropic_reads_setup_token_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", FAKE_CLAUDE_TOKEN)
    home = tmp_path / "home"

    rows = {item["source"]: item for item in cli_import.scan_sources(home=home)}
    anthropic = rows["anthropic"]
    assert anthropic["status"] == "ok"
    assert anthropic["detected"] is True
    assert anthropic["action_label"] == "已登录"
    assert anthropic["entries"][0]["name"] == "CLAUDE_CODE_OAUTH_TOKEN"
    assert FAKE_CLAUDE_TOKEN not in json.dumps(rows, ensure_ascii=False)

    vault = MemoryVault()
    result = cli_import.import_source("anthropic", confirm=True, vault=vault, home=home)
    assert vault.get("cred:provider:anthropic") == FAKE_CLAUDE_TOKEN
    assert FAKE_CLAUDE_TOKEN not in json.dumps(result, ensure_ascii=False)
    assert result["how_to"]
    assert "claude setup-token" in result["how_to"]


def test_anthropic_env_token_wins_over_credentials_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", FAKE_CLAUDE_TOKEN)
    home = tmp_path / "home"
    _write(
        home / ".claude" / ".credentials.json",
        json.dumps({"claudeAiOauth": {"accessToken": FAKE_CLAUDE_FILE_TOKEN}}),
    )

    vault = MemoryVault()
    cli_import.import_source("anthropic", confirm=True, vault=vault, home=home)
    assert vault.get("cred:provider:anthropic") == FAKE_CLAUDE_TOKEN


def test_anthropic_falls_back_to_credentials_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch)
    home = tmp_path / "home"
    _write(
        home / ".claude" / ".credentials.json",
        json.dumps(
            {"claudeAiOauth": {"accessToken": FAKE_CLAUDE_FILE_TOKEN, "expiresAt": 1893456000000}}
        ),
    )

    credentials = cli_import.read_source("anthropic", home=home)
    assert [item.ref for item in credentials] == ["cred:provider:anthropic"]
    assert credentials[0].value == FAKE_CLAUDE_FILE_TOKEN
    assert FAKE_CLAUDE_FILE_TOKEN not in repr(credentials)


# ---------------------------------------------------------------------------
# 2. hermes 源已移除
# ---------------------------------------------------------------------------


def test_hermes_source_is_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_env(monkeypatch)
    ids = [source.id for source in cli_import.CLI_SOURCES]
    assert "hermes" not in ids
    assert ids == ["codex", "qwen", "anthropic", "gemini", "copilot"]

    # 就算本地还有 Hermes 账号库，也不会被列出来（Nous 走原生设备码登录）。
    _write(tmp_path / "home" / ".hermes" / "auth.json", json.dumps({"providers": {}}))
    rows = cli_import.scan_sources(home=tmp_path / "home")
    assert "hermes" not in {item["source"] for item in rows}

    with pytest.raises(cli_import.CliImportError) as excinfo:
        cli_import.read_source("hermes", home=tmp_path / "home")
    assert excinfo.value.code == "CLI_SOURCE_UNKNOWN"


# ---------------------------------------------------------------------------
# 3. 文案字段（how_to / 分组 / 动作名）
# ---------------------------------------------------------------------------


def test_every_source_exposes_how_to_and_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch)
    rows = cli_import.scan_sources(home=tmp_path / "home")
    assert len(rows) == 5
    for row in rows:
        assert row["group"] == "official_cli"
        assert row["group_label"] == "官方 CLI 登录"
        assert row["how_to"], f"{row['source']} 缺少 how_to"
        assert row["risk_note"], f"{row['source']} 缺少 risk_note"
        assert row["action_label"] == "读取"
        assert row["action_label_logged_in"] == "已登录"

    by_id = {row["source"]: row for row in rows}
    assert "codex login" in by_id["codex"]["how_to"]
    assert "qwen login" in by_id["qwen"]["how_to"]
    assert "claude setup-token" in by_id["anthropic"]["how_to"]


# ---------------------------------------------------------------------------
# 4. Gemini / Copilot：unsupported，且绝不读取本地文件
# ---------------------------------------------------------------------------


def test_unsupported_sources_are_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch)
    home = tmp_path / "home"
    _write(
        home / ".gemini" / "oauth_creds.json",
        json.dumps({"access_token": FAKE_GEMINI_TOKEN}),
    )

    rows = {item["source"]: item for item in cli_import.scan_sources(home=home)}
    assert rows["gemini"]["status"] == "unsupported"
    assert rows["gemini"]["detected"] is False
    assert rows["gemini"]["entries"] == []
    assert rows["gemini"]["readable"] is False
    assert rows["gemini"]["path"] == ""
    assert rows["gemini"]["unsupported_reason"]
    assert rows["copilot"]["status"] == "unsupported"

    assert FAKE_GEMINI_TOKEN not in json.dumps(rows, ensure_ascii=False)

    vault = MemoryVault()
    with pytest.raises(cli_import.CliImportError) as excinfo:
        cli_import.import_source("gemini", confirm=True, vault=vault, home=home)
    assert excinfo.value.code == "CLI_SOURCE_UNSUPPORTED"
    assert vault.list_refs() == []


# ---------------------------------------------------------------------------
# 5. 确认门 + 源文件不被污染 + 返回体无令牌
# ---------------------------------------------------------------------------


def test_import_requires_confirm_and_keeps_source_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch)
    home = tmp_path / "home"
    cred_file = _write(
        home / ".claude" / ".credentials.json",
        json.dumps({"claudeAiOauth": {"accessToken": FAKE_CLAUDE_FILE_TOKEN}}),
    )
    before = _sha256(cred_file)

    vault = MemoryVault()
    with pytest.raises(cli_import.CliImportError) as excinfo:
        cli_import.import_source("anthropic", confirm=False, vault=vault, home=home)
    assert excinfo.value.code == "CONFIRM_REQUIRED"
    assert vault.list_refs() == []

    result = cli_import.import_source("anthropic", confirm=True, vault=vault, home=home)
    assert vault.get("cred:provider:anthropic") == FAKE_CLAUDE_FILE_TOKEN
    assert FAKE_CLAUDE_FILE_TOKEN not in json.dumps(result, ensure_ascii=False)
    assert _sha256(cred_file) == before
    assert not (home / "backup").exists()


def test_codex_and_qwen_reads_never_leak_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_env(monkeypatch)
    codex_home = tmp_path / "codex-home"
    _write(
        codex_home / "auth.json",
        json.dumps({"OPENAI_API_KEY": FAKE_CODEX_KEY}),
    )
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    home = tmp_path / "home"
    qwen_file = _write(
        home / ".qwen" / "oauth_creds.json",
        json.dumps({"access_token": FAKE_QWEN_TOKEN, "expiry_date": 1893456000000}),
    )
    before = _sha256(qwen_file)

    rows = {item["source"]: item for item in cli_import.scan_sources(home=home)}
    assert rows["codex"]["status"] == "ok"
    assert rows["qwen"]["status"] == "ok"
    assert rows["qwen"]["entries"][0]["expires_at"] == "2030-01-01T00:00:00Z"

    serialized = json.dumps(rows, ensure_ascii=False)
    for token in ALL_TOKENS:
        assert token not in serialized

    vault = MemoryVault()
    codex_result = cli_import.import_source("codex", confirm=True, vault=vault, home=home)
    qwen_result = cli_import.import_source("qwen", confirm=True, vault=vault, home=home)
    assert vault.get("cred:provider:openai") == FAKE_CODEX_KEY
    assert vault.get("cred:provider:qwen") == FAKE_QWEN_TOKEN
    for result in (codex_result, qwen_result):
        for token in ALL_TOKENS:
            assert token not in json.dumps(result, ensure_ascii=False)
    assert _sha256(qwen_file) == before
