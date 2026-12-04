"""P6-01 验收：密钥目录、DPAPI 掩码、真实连通测试、CLI 登录态只读导入。

全部用例只写仓库内 ``.tmp``（``tmp_path`` 由 ``--basetemp=./.tmp/pytest`` 提供），
不读真实用户目录；CLI 导入一律用临时 HOME 造假文件。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from koven.api import secrets as secrets_api
from koven.api.app import create_app
from koven.providers.store import PROVIDER_TYPES, ProviderStore, ProviderStoreError
from koven.providers.types import ProviderConfig
from koven.providers.vault import DpapiVault, MemoryVault
from koven.runtime import handshake
from koven.secrets import catalog as catalog_mod
from koven.secrets import cli_import
from koven.secrets.catalog import CatalogEntry, CatalogError, load_catalog
from koven.secrets.service import SecretService, SecretServiceError

TOKEN = "p601" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}

#: 与真实 Key 形态一致但显然虚假的测试值（≥16 字符，可被 ``mask_secret`` 脱敏）。
FAKE_DEEPSEEK = "sk-deepseek-test-0000aaaa1111bbbb"
FAKE_GITHUB = "ghp_test0000aaaa1111bbbb2222cccc"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def vault() -> MemoryVault:
    return MemoryVault()


@pytest.fixture()
def service(vault: MemoryVault) -> SecretService:
    return SecretService(vault)


@pytest.fixture()
def client(service: SecretService):
    handshake.set_handshake_token(TOKEN)
    secrets_api.set_secret_service_factory(lambda: service)
    with TestClient(create_app()) as test_client:
        yield test_client
    secrets_api.set_secret_service_factory(None)
    secrets_api.set_cli_home(None)
    secrets_api.set_probe_client_factory(None)
    handshake.clear_handshake_token()


class _Recorder:
    """记录探测请求；``response`` 由用例决定（永远不是真网络）。"""

    def __init__(self, status: int = 200, payload: Any = None, echo: str = "") -> None:
        self.status = status
        self.payload = payload if payload is not None else {"ok": True}
        self.echo = echo
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = {"message": self.echo} if self.echo else self.payload
        return httpx.Response(self.status, json=body)


def _probe_client(recorder: _Recorder) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(recorder))


# ---------------------------------------------------------------------------
# 目录
# ---------------------------------------------------------------------------


def test_catalog_covers_required_items_and_is_valid() -> None:
    entries = load_catalog()
    ids = {entry.id for entry in entries}
    assert len(entries) >= 15
    assert {
        "deepseek",
        "xiaomi",
        "moonshot",
        "openrouter",
        "nous",
        "qwen",
        "openai",
        "anthropic",
        "gemini",
        "firecrawl",
        "tavily",
        "brave",
        "exa",
        "github",
        "fal",
        "elevenlabs",
        "hindsight",
    } <= ids
    assert all(entry.test_kind in catalog_mod.TEST_KINDS for entry in entries)
    assert all(entry.ref.startswith("cred:") for entry in entries)
    assert any(entry.test_kind == "github_user" for entry in entries)
    assert any(entry.test_kind == "unsupported" for entry in entries)


def test_catalog_file_lives_in_repo_config() -> None:
    path = catalog_mod.catalog_path()
    assert path.is_file()
    assert path.name == "secrets_catalog.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    assert len(document["secrets"]) == len(load_catalog())


def test_catalog_capabilities_match_real_engines() -> None:
    entries = {entry.id: entry for entry in load_catalog()}
    assert entries["firecrawl"].capabilities == ("search", "extract")
    assert entries["tavily"].capabilities == ("search", "extract")
    assert entries["exa"].capabilities == ("search", "extract")
    assert entries["brave"].capabilities == ("search",)
    assert entries["fal"].capabilities == ("image",)
    assert entries["hermes-image"].capabilities == ("image", "subscription")
    # 模型与未知能力的条目给空数组，界面不猜。
    assert entries["deepseek"].capabilities == ()
    assert entries["hindsight"].capabilities == ()


def test_invalid_capability_is_rejected() -> None:
    with pytest.raises(CatalogError):
        CatalogEntry.from_mapping(
            {
                "id": "bogus",
                "category": "search",
                "ref": "cred:search:bogus",
                "test_kind": "unsupported",
                "capabilities": ["search", "telepathy"],
            }
        )


# ---------------------------------------------------------------------------
# /secrets 掩码
# ---------------------------------------------------------------------------


def test_list_secrets_returns_masks_and_capabilities(client: TestClient) -> None:
    response = client.get("/api/v1/secrets", headers=AUTH)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["count"] == len(load_catalog())
    for item in payload["items"]:
        assert set(item) == {"id", "configured", "masked", "capabilities"}
        assert isinstance(item["capabilities"], list)
        assert item["configured"] is False
        assert item["masked"] == ""


def test_put_then_get_shows_only_mask_and_never_plaintext(client: TestClient, vault: MemoryVault) -> None:
    put = client.put("/api/v1/secrets/deepseek", json={"value": FAKE_DEEPSEEK}, headers=AUTH)
    assert put.status_code == 200, put.text
    assert FAKE_DEEPSEEK not in put.text
    assert put.json() == {"id": "deepseek", "configured": True, "masked": "sk-****bbbb"}
    assert vault.get("cred:provider:deepseek") == FAKE_DEEPSEEK

    listing = client.get("/api/v1/secrets", headers=AUTH)
    assert FAKE_DEEPSEEK not in listing.text
    deepseek = next(item for item in listing.json()["items"] if item["id"] == "deepseek")
    assert deepseek["masked"] == "sk-****bbbb"
    assert "test-0000" not in json.dumps(listing.json())


def test_put_unknown_secret_returns_404(client: TestClient) -> None:
    response = client.put("/api/v1/secrets/nope", json={"value": FAKE_DEEPSEEK}, headers=AUTH)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "SECRET_NOT_FOUND"


def test_put_empty_value_returns_400(client: TestClient) -> None:
    response = client.put("/api/v1/secrets/deepseek", json={"value": "   "}, headers=AUTH)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "EMPTY_SECRET"


def test_delete_removes_and_reports_false_on_second_call(client: TestClient, vault: MemoryVault) -> None:
    client.put("/api/v1/secrets/github", json={"value": FAKE_GITHUB}, headers=AUTH)
    first = client.delete("/api/v1/secrets/github", headers=AUTH)
    assert first.status_code == 200
    assert first.json() == {"id": "github", "deleted": True}
    assert vault.has("cred:provider:github") is False
    second = client.delete("/api/v1/secrets/github", headers=AUTH)
    assert second.json()["deleted"] is False


def test_dpapi_store_on_disk_has_no_plaintext(tmp_path: Path) -> None:
    if not DpapiVault.is_supported():  # pragma: no cover - 非 Windows 构建
        pytest.skip("当前平台不支持 DPAPI")
    from koven.storage.paths import AppPaths

    paths = AppPaths(tmp_path / "dpapi-home")
    secret = "sk-dpapi-roundtrip-1234567890abcd"
    service = SecretService(DpapiVault(paths))
    service.set("deepseek", secret)

    stored = paths.config_dir / "secrets.dpapi"
    assert stored.is_file()
    raw = stored.read_bytes()
    assert secret.encode() not in raw
    assert service.status_of("deepseek")["masked"] == "sk-****abcd"
    assert SecretService(DpapiVault(paths)).status_of("deepseek")["configured"] is True


# ---------------------------------------------------------------------------
# 测试连接（真发请求）
# ---------------------------------------------------------------------------


async def test_unsupported_test_kind_never_pretends_success(service: SecretService, vault: MemoryVault) -> None:
    vault.set("cred:provider:fal", "fal-test-0000aaaa1111bbbb")

    def explode(request: httpx.Request) -> httpx.Response:  # pragma: no cover - 不应被调用
        raise AssertionError("unsupported 类型不得发网络请求")

    async with httpx.AsyncClient(transport=httpx.MockTransport(explode)) as http:
        result = await service.test("fal", client=http)
    assert result["supported"] is False
    assert result["ok"] is False
    assert result["error_code"] == "UNSUPPORTED"
    assert result["status_code"] is None


async def test_test_without_key_reports_missing(service: SecretService) -> None:
    result = await service.test("deepseek")
    assert result["supported"] is True
    assert result["ok"] is False
    assert result["error_code"] == "MISSING_KEY"


async def test_github_probe_uses_api_github_user_and_passes_real_401(service: SecretService, vault: MemoryVault) -> None:
    vault.set("cred:provider:github", FAKE_GITHUB)
    recorder = _Recorder(401, echo="Bad credentials")
    async with _probe_client(recorder) as http:
        result = await service.test("github", client=http)

    request = recorder.requests[0]
    assert str(request.url) == "https://api.github.com/user"
    assert request.headers["authorization"] == f"Bearer {FAKE_GITHUB}"
    assert result["status_code"] == 401
    assert result["error_code"] == "AUTH_FAILED"
    assert result["ok"] is False
    assert "Bad credentials" in result["message"]


async def test_http_header_probe_sends_vendor_header_and_passes_403(service: SecretService, vault: MemoryVault) -> None:
    vault.set("cred:provider:anthropic", "sk-ant-test-0000aaaa1111bbbb")
    recorder = _Recorder(403, echo="forbidden")
    async with _probe_client(recorder) as http:
        result = await service.test("anthropic", client=http)

    request = recorder.requests[0]
    assert request.headers["x-api-key"] == "sk-ant-test-0000aaaa1111bbbb"
    assert request.headers["anthropic-version"] == "2023-06-01"
    assert result["status_code"] == 403
    assert result["error_code"] == "FORBIDDEN"


async def test_probe_success_and_key_never_echoed_in_message(service: SecretService, vault: MemoryVault) -> None:
    vault.set("cred:provider:deepseek", FAKE_DEEPSEEK)
    # 上游把整段 Key 回显进错误体：摘要必须先脱敏再截断。
    recorder = _Recorder(500, echo=f"invalid key {FAKE_DEEPSEEK} " + "x" * 800)
    async with _probe_client(recorder) as http:
        result = await service.test("deepseek", client=http)

    assert result["status_code"] == 500
    assert result["error_code"] == "UPSTREAM_5XX"
    assert FAKE_DEEPSEEK not in result["message"]
    assert len(result["message"]) <= 300

    recorder_ok = _Recorder(200, payload={"data": []})
    async with _probe_client(recorder_ok) as http:
        ok = await service.test("deepseek", client=http)
    assert ok["ok"] is True
    assert ok["status_code"] == 200


def test_test_endpoint_returns_real_status_code_via_api(client: TestClient, vault: MemoryVault) -> None:
    vault.set("cred:provider:github", FAKE_GITHUB)
    recorder = _Recorder(401, echo="Bad credentials")
    secrets_api.set_probe_client_factory(lambda: _probe_client(recorder))
    response = client.post("/api/v1/secrets/github/test", headers=AUTH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status_code"] == 401
    assert body["error_code"] == "AUTH_FAILED"
    assert FAKE_GITHUB not in response.text


def test_test_endpoint_unsupported_is_explicit(client: TestClient) -> None:
    response = client.post("/api/v1/secrets/hindsight/test", headers=AUTH)
    assert response.status_code == 200
    assert response.json()["supported"] is False
    assert response.json()["ok"] is False


# ---------------------------------------------------------------------------
# 官方 CLI 登录令牌只读读取
# ---------------------------------------------------------------------------

FAKE_CODEX = "sk-codex-test-1111aaaa2222bbbb"
FAKE_QWEN = "qwen-access-test-3333cccc4444dddd"
FAKE_GH = "gho_test5555eeee6666ffff7777"
FAKE_CLAUDE = "claude-access-test8888gggg9999hhhh"
FAKE_GEMINI = "ya29.gemini-test-0000iiii1111jjjj"


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _fake_home(root: Path) -> Path:
    """造 3 个官方 CLI 已登录文件 + 1 个「有文件但不该读」的 Gemini。"""
    _write(
        root / ".codex" / "auth.json",
        json.dumps({"OPENAI_API_KEY": FAKE_CODEX, "tokens": {"access_token": FAKE_CODEX}}),
    )
    _write(
        root / ".qwen" / "oauth_creds.json",
        json.dumps({"access_token": FAKE_QWEN, "refresh_token": "refresh-not-read", "expiry_date": 1893456000000}),
    )
    _write(
        root / ".claude" / ".credentials.json",
        json.dumps({"claudeAiOauth": {"accessToken": FAKE_CLAUDE, "expiresAt": 1893456000000}}),
    )
    # Gemini 有本地凭据文件，但官方没有可复用令牌路径 → 必须 unsupported 且不读。
    _write(
        root / ".gemini" / "oauth_creds.json",
        json.dumps({"access_token": FAKE_GEMINI, "refresh_token": "r", "expiry_date": 1800000000}),
    )
    return root


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_scan_sources_detects_without_leaking_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    home = _fake_home(tmp_path / "home")

    sources = {item["source"]: item for item in cli_import.scan_sources(home=home)}
    assert len(sources) == 5
    assert set(sources) == {"codex", "qwen", "anthropic", "gemini", "copilot"}
    # hermes 已移除：Nous 走原生设备码登录，不再从 Hermes 账号库读凭据。
    assert "hermes" not in sources

    assert sources["codex"]["detected"] is True
    assert sources["codex"]["status"] == "ok"
    assert sources["qwen"]["entries"][0]["kind"] == "oauth_access_token"
    assert sources["qwen"]["entries"][0]["expires_at"] == "2030-01-01T00:00:00Z"
    assert sources["anthropic"]["detected"] is True
    assert sources["anthropic"]["action_label"] == "已登录"
    # Gemini/Copilot 官方没有令牌路径：即使本地有凭据文件也不读。
    assert sources["gemini"]["status"] == "unsupported"
    assert sources["gemini"]["detected"] is False
    assert sources["gemini"]["entries"] == []
    assert sources["gemini"]["unsupported_reason"]
    assert sources["copilot"]["status"] == "unsupported"

    for item in sources.values():
        assert item["risk_note"]
        assert item["how_to"]
        assert item["group"] == "official_cli"
        assert item["group_label"] == "官方 CLI 登录"

    serialized = json.dumps(sources, ensure_ascii=False)
    for secret in (FAKE_CODEX, FAKE_QWEN, FAKE_CLAUDE, FAKE_GEMINI):
        assert secret not in serialized


def test_codex_home_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    codex_home = tmp_path / "codex-home"
    _write(codex_home / "auth.json", json.dumps({"OPENAI_API_KEY": FAKE_CODEX}))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    credentials = cli_import.read_source("codex", home=tmp_path / "empty-home")
    assert [item.name for item in credentials] == ["OPENAI_API_KEY"]
    assert credentials[0].ref == "cred:provider:openai"
    assert FAKE_CODEX in credentials[0].value  # 内存里用于写入，绝不对外


def test_import_requires_confirm_and_keeps_source_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, vault: MemoryVault
) -> None:
    monkeypatch.delenv("CODEX_HOME", raising=False)
    home = _fake_home(tmp_path / "home")
    auth = home / ".codex" / "auth.json"
    before = _sha256(auth)

    with pytest.raises(cli_import.CliImportError) as excinfo:
        cli_import.import_source("codex", confirm=False, vault=vault, home=home)
    assert excinfo.value.code == "CONFIRM_REQUIRED"
    assert vault.list_refs() == []

    result = cli_import.import_source("codex", confirm=True, vault=vault, home=home)
    assert result["source"] == "codex"
    assert result["risk_note"]
    assert FAKE_CODEX not in json.dumps(result)
    assert vault.get("cred:provider:openai") == FAKE_CODEX
    assert _sha256(auth) == before
    assert not (home / "backup").exists()


def test_import_does_not_copy_source_into_project_dir(tmp_path: Path, vault: MemoryVault) -> None:
    home = _fake_home(tmp_path / "home")
    repo_root = Path(__file__).resolve().parents[2]
    before = {path.name for path in repo_root.glob("auth.json")}

    cli_import.import_source("anthropic", confirm=True, vault=vault, home=home)
    assert vault.get("cred:provider:anthropic") == FAKE_CLAUDE
    assert {path.name for path in repo_root.glob("auth.json")} == before


def test_scan_endpoint_and_import_endpoint(
    tmp_path: Path, client: TestClient, vault: MemoryVault, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    home = _fake_home(tmp_path / "home")
    secrets_api.set_cli_home(home)

    scan = client.get("/api/v1/secrets/import/cli", headers=AUTH)
    assert scan.status_code == 200, scan.text
    body = scan.json()
    assert body["detected_count"] == 3
    assert len(body["sources"]) == 5
    assert body["group_label"] == "官方 CLI 登录"
    assert body["risk_note"]
    for secret in (FAKE_CODEX, FAKE_QWEN, FAKE_CLAUDE, FAKE_GEMINI):
        assert secret not in scan.text

    denied = client.post(
        "/api/v1/secrets/import/cli", json={"source": "qwen", "confirm": False}, headers=AUTH
    )
    assert denied.status_code == 400
    assert denied.json()["detail"]["code"] == "CONFIRM_REQUIRED"
    assert vault.list_refs() == []

    ok = client.post(
        "/api/v1/secrets/import/cli", json={"source": "qwen", "confirm": True}, headers=AUTH
    )
    assert ok.status_code == 200, ok.text
    assert FAKE_QWEN not in ok.text
    assert vault.get("cred:provider:qwen") == FAKE_QWEN
    assert any(item["id"] == "qwen" and item["configured"] for item in client.get("/api/v1/secrets", headers=AUTH).json()["items"])


def test_scan_endpoint_unknown_source_is_404(client: TestClient, tmp_path: Path) -> None:
    secrets_api.set_cli_home(tmp_path / "home")
    response = client.post(
        "/api/v1/secrets/import/cli", json={"source": "nope", "confirm": True}, headers=AUTH
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "CLI_SOURCE_UNKNOWN"


# ---------------------------------------------------------------------------
# Provider 类型扩展与旧配置兼容
# ---------------------------------------------------------------------------


def _store(tmp_path: Path) -> ProviderStore:
    from koven.storage.paths import AppPaths

    return ProviderStore(AppPaths(tmp_path / "providers-home"), vault=MemoryVault())


def test_legacy_providers_json_without_new_fields_still_loads(tmp_path: Path) -> None:
    from koven.storage.paths import AppPaths

    paths = AppPaths(tmp_path / "legacy-home")
    (paths.config_dir / "providers.json").write_text(
        json.dumps({"providers": [{"id": "legacy", "type": "openai", "default_model": "gpt-4o"}]}),
        encoding="utf-8",
    )
    store = ProviderStore(paths, vault=MemoryVault())
    config = store.get("legacy")
    assert config.credential_kind == "api_key"
    assert config.credential_ref == ""
    assert config.vault_ref == "cred:provider:legacy"
    assert store.has_key("legacy") is False


def test_openai_compatible_requires_base_url_and_round_trips(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with pytest.raises(ProviderStoreError) as excinfo:
        store.create({"id": "vllm", "type": "openai_compatible"})
    assert excinfo.value.code == "INVALID_BASE_URL"

    record = store.create(
        {
            "id": "vllm",
            "type": "openai_compatible",
            "base_url": "http://127.0.0.1:8000/v1",
            "default_model": "local-model",
            "credential_kind": "api_key",
        },
        api_key="sk-local-test-0000aaaa1111bbbb",
    )
    assert "openai_compatible" in PROVIDER_TYPES
    assert record["type"] == "openai_compatible"
    assert record["has_key"] is True
    assert record["credential_kind"] == "api_key"


def test_credential_kind_and_custom_ref_are_validated(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with pytest.raises(ProviderStoreError) as excinfo:
        store.create({"id": "x", "type": "openai", "credential_kind": "password"})
    assert excinfo.value.code == "INVALID_CREDENTIAL_KIND"

    with pytest.raises(ProviderStoreError) as excinfo:
        store.create({"id": "x", "type": "openai", "credential_ref": "not-a-ref"})
    assert excinfo.value.code == "INVALID_CREDENTIAL_REF"

    record = store.create(
        {
            "id": "codex-sub",
            "type": "openai",
            "credential_kind": "oauth_cli_import",
            "credential_ref": "cred:provider:openai",
        },
        api_key=FAKE_CODEX,
    )
    assert record["credential_kind"] == "oauth_cli_import"
    assert record["has_key"] is True
    assert store.vault.get("cred:provider:openai") == FAKE_CODEX


def test_provider_config_from_dict_tolerates_unknown_kind() -> None:
    config = ProviderConfig.from_dict({"id": "p", "type": "openai_compatible", "credential_kind": "magic"})
    assert config.credential_kind == "api_key"
    assert config.as_public_dict()["credential_ref"] == ""


# ---------------------------------------------------------------------------
# 服务层细节
# ---------------------------------------------------------------------------


def test_service_set_rejects_oversized_value(service: SecretService) -> None:
    with pytest.raises(SecretServiceError) as excinfo:
        service.set("deepseek", "x" * 9_000)
    assert excinfo.value.code == "SECRET_TOO_LONG"


def test_service_masked_status_is_empty_when_undecryptable(vault: MemoryVault) -> None:
    class BrokenVault(MemoryVault):
        def has(self, ref: str) -> bool:
            return True

        def get(self, ref: str) -> str:
            raise RuntimeError("cannot decrypt")

    entry = CatalogEntry(
        id="deepseek",
        name="DeepSeek",
        category="model",
        docs_url="",
        optional=False,
        ref="cred:provider:deepseek",
        test_kind="http_bearer",
        test_url="https://api.deepseek.com/models",
    )
    service = SecretService(BrokenVault(), [entry])
    assert service.status_of("deepseek") == {
        "id": "deepseek",
        "configured": True,
        "masked": "",
        "capabilities": [],
    }
