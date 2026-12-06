"""Claude Code / Qwen CLI provider：真实登录态 + 可核实的模型清单（不走 CLI 搜索）。

覆盖的边界：

1. 清单只给官方文档能核实的 id：``claude`` / ``qwen`` 有，其余 CLI **空列表不编**；
   每条清单都带 ``source``（文档 URL）与 ``checked_at``；
2. 扫描只在「装了 + 登录了」时给模型清单；没登录就是空（不给「看起来能用」的选项）；
3. ``POST /providers/cli/{id}`` 只用真证据：找不到可执行文件 → ``CLI_NOT_INSTALLED``；
   装了没登录 → ``CLI_NOT_LOGGED_IN``；成功则落一条 ``type=cli_agent`` + 官方清单；
4. ``GET /providers`` / ``GET /providers/{id}/models`` 返回同一份清单；登录态消失后
   ``/models`` 明确报 ``AUTH_FAILED``（401），不是空列表；
5. ``native_search`` 恒为 False：CLI 自带搜索不是 Koven 工具，请求里写 True 也存成 False；
6. 别名 ``claude-code`` / ``qwen-code`` 落到官方 id（``claude`` / ``qwen``）。

假 CLI 一律用 ``sys.executable`` 跑临时脚本（与 ``test_cli_agent.py`` 同构），
``--version`` 用注入的 probe；登录态用 tmp home 下的真实文件路径。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from koven.api.app import create_app
from koven.providers import cli_agent as cli_module
from koven.providers.cli_agent import CLI_IDS, CliAgent, scan_cli, scan_clis
from koven.providers.cli_models import (
    CLI_MODEL_CATALOG,
    catalog_for,
    default_model_for,
    models_for,
)
from koven.providers.errors import LLMError, LLMErrorCode
from koven.providers.gateway import LLMGateway
from koven.providers.store import ProviderStore
from koven.providers.types import ProviderConfig
from koven.runtime import handshake

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "cli-provider-models-home"
TOKEN = "c1a0" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
API = "/api/v1"

PYTHON = sys.executable


# ---------------------------------------------------------------------------
# 假 CLI + 假 home
# ---------------------------------------------------------------------------


def make_fake_cli(tmp_path: Path, name: str, body: str = "") -> Path:
    """真实可执行文件：Windows 用 ``.cmd`` 包一层，POSIX 用 sh 脚本。"""

    script = tmp_path / f"{name}_impl.py"
    script.write_text(
        body or "import sys\nsys.stdin.read()\nsys.stdout.write('ok')\n", encoding="utf-8"
    )
    if os.name == "nt":
        launcher = tmp_path / f"{name}.cmd"
        launcher.write_text(f'@echo off\r\n"{PYTHON}" "{script}" %*\r\n', encoding="utf-8")
    else:
        launcher = tmp_path / f"{name}"
        launcher.write_text(f'#!/bin/sh\nexec "{PYTHON}" "{script}" "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
    return launcher


def fake_home_with_login(tmp_path: Path, relative: str) -> Path:
    """造一个「已登录」的 home：只放登录文件路径，不写任何凭据内容。"""

    home = tmp_path / "home"
    target = home / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{}", encoding="utf-8")
    return home


@pytest.fixture()
def cli_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """把 CLI 探测全部指到 tmp：which / --version / home 都不碰真实机器。"""

    launcher = make_fake_cli(tmp_path, "fake-cli")
    monkeypatch.setattr(cli_module, "resolve_executable", lambda *a, **kw: str(launcher))
    monkeypatch.setattr(cli_module, "_run_version", lambda argv, timeout: "fake-cli 1.2.3")
    env: dict[str, Any] = {"launcher": launcher, "tmp": tmp_path}

    def use_home(home: Path) -> None:
        monkeypatch.setattr(cli_module, "default_home", lambda: home)
        env["home"] = home

    env["use_home"] = use_home
    yield env


@pytest.fixture()
def api_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    home = FIXTURE_HOME
    shutil.rmtree(home, ignore_errors=True)
    (home / "config").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(home))
    yield home
    shutil.rmtree(home, ignore_errors=True)


@pytest.fixture()
def client(api_home: Path) -> Iterator[TestClient]:
    handshake.set_handshake_token(TOKEN)
    try:
        with TestClient(create_app()) as test_client:
            yield test_client
    finally:
        handshake.clear_handshake_token()


# ---------------------------------------------------------------------------
# 1. 清单本身：只列官方文档能核实的 id
# ---------------------------------------------------------------------------


def test_catalog_covers_only_documented_clis() -> None:
    assert set(CLI_MODEL_CATALOG) <= set(CLI_IDS)
    assert set(CLI_MODEL_CATALOG) == {"claude", "qwen"}

    for catalog in CLI_MODEL_CATALOG.values():
        assert catalog.models, f"{catalog.cli_id} 不该是空清单"
        assert catalog.source.startswith("https://"), catalog.cli_id
        assert len(catalog.checked_at) == 10 and catalog.checked_at[4] == "-"
        assert catalog.default_model in catalog.models

    # 官方文档没有模型清单的 CLI：空列表，不猜。
    for cli_id in ("hermes", "codex", "gemini", "opencode", "aider"):
        assert models_for(cli_id) == ()
        assert default_model_for(cli_id) == ""
        assert catalog_for(cli_id) is None

    assert catalog_for("nope") is None


def test_claude_catalog_lists_aliases_and_full_ids() -> None:
    models = models_for("claude")
    # 官方 model-config 文档里的别名
    for alias in ("sonnet", "opus", "haiku", "fable", "best", "opusplan"):
        assert alias in models
    # 官方 Models overview 列出的完整 API 名
    assert "claude-opus-5-5" in models
    assert default_model_for("claude") == "sonnet"
    assert catalog_for("claude").source.startswith("https://code.claude.com/")  # type: ignore[union-attr]


def test_qwen_catalog_lists_only_qwen_models() -> None:
    models = models_for("qwen")
    assert "qwen3-coder-plus" in models
    assert default_model_for("qwen") == "qwen3-coder-plus"
    # 官方文档同一节里的第三方模型不属于 Qwen provider
    assert all(not item.startswith(("glm-", "kimi-", "MiniMax-")) for item in models)
    assert catalog_for("qwen").source.startswith("https://qwenlm.github.io/")  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# 2. 扫描：登录态决定是否给清单
# ---------------------------------------------------------------------------


def test_scan_gives_models_only_when_logged_in(cli_env: dict[str, Any], tmp_path: Path) -> None:
    logged_in = fake_home_with_login(tmp_path, ".claude.json")
    statuses = {
        item.id: item
        for item in scan_clis(
            home=logged_in,
            specs=(cli_module.find_spec("claude"), cli_module.find_spec("qwen")),  # type: ignore[arg-type]
            which=lambda name: str(cli_env["launcher"]),
            env={},
            version_probe=lambda argv, timeout: "fake 1.0",
        )
    }
    claude = statuses["claude"]
    assert claude.available is True
    assert claude.models == models_for("claude")
    assert claude.models_source == catalog_for("claude").source  # type: ignore[union-attr]
    assert claude.native_search is False
    assert "models" in claude.as_dict()

    # qwen 没有登录文件 → 不给清单，但如实报原因
    qwen = statuses["qwen"]
    assert qwen.logged_in is False
    assert qwen.models == ()
    assert qwen.models_source == ""
    assert "登录态" in qwen.reason


def test_scan_cli_unknown_returns_none() -> None:
    assert scan_cli("nope") is None


# ---------------------------------------------------------------------------
# 3. REST：建 provider 只用真证据
# ---------------------------------------------------------------------------


def _login_and_scan(cli_env: dict[str, Any], tmp_path: Path, relative: str) -> Path:
    home = fake_home_with_login(tmp_path, relative)
    cli_env["use_home"](home)
    return home


def test_create_cli_provider_records_documented_models(
    client: TestClient, cli_env: dict[str, Any], tmp_path: Path
) -> None:
    _login_and_scan(cli_env, tmp_path, ".claude.json")

    created = client.post(f"{API}/providers/cli/claude", headers=AUTH)
    assert created.status_code == 201, created.text
    provider = created.json()
    assert provider["id"] == "cli-claude"
    assert provider["type"] == "cli_agent"
    assert provider["cli_id"] == "claude"
    assert provider["models"] == list(models_for("claude"))
    assert provider["default_model"] == "sonnet"
    assert provider["models_source"] == catalog_for("claude").source  # type: ignore[union-attr]
    assert provider["native_search"] is False
    assert provider["credential_kind"] == "oauth_cli_import"
    assert provider["has_key"] is False

    listed = client.get(f"{API}/providers", headers=AUTH)
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["models"] == list(models_for("claude"))

    models = client.get(f"{API}/providers/cli-claude/models", headers=AUTH)
    assert models.status_code == 200, models.text
    assert models.json() == {
        "provider_id": "cli-claude",
        "models": list(models_for("claude")),
    }


def test_create_cli_provider_requires_install(
    client: TestClient,
    cli_env: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_env["use_home"](fake_home_with_login(tmp_path, ".claude.json"))
    # PATH 里找不到（cli_env 默认让 which 命中假 CLI，这里改成空）
    monkeypatch.setattr(cli_module, "resolve_executable", lambda *a, **kw: "")

    created = client.post(f"{API}/providers/cli/claude", headers=AUTH)
    assert created.status_code == 400, created.text
    detail = created.json()["detail"]
    assert detail["code"] == "CLI_NOT_INSTALLED"
    assert "claude" in detail["message"]
    # 失败不落库
    assert client.get(f"{API}/providers", headers=AUTH).json() == []


def test_create_cli_provider_requires_login(
    client: TestClient, cli_env: dict[str, Any], tmp_path: Path
) -> None:
    empty = tmp_path / "empty-home"
    empty.mkdir()
    cli_env["use_home"](empty)

    created = client.post(f"{API}/providers/cli/qwen", headers=AUTH)
    assert created.status_code == 400, created.text
    detail = created.json()["detail"]
    assert detail["code"] == "CLI_NOT_LOGGED_IN"
    assert "登录" in detail["message"]
    assert client.get(f"{API}/providers", headers=AUTH).json() == []


def test_models_endpoint_reports_logged_out(
    client: TestClient, cli_env: dict[str, Any], tmp_path: Path
) -> None:
    _login_and_scan(cli_env, tmp_path, ".qwen/oauth_creds.json")
    created = client.post(f"{API}/providers/cli/qwen", headers=AUTH)
    assert created.status_code == 201, created.text

    # 用户登出 / 换了 home：清单接口必须明确报错，而不是给空列表或旧缓存
    empty = tmp_path / "logged-out-home"
    empty.mkdir()
    cli_env["use_home"](empty)

    models = client.get(f"{API}/providers/cli-qwen/models", headers=AUTH)
    assert models.status_code == 401, models.text
    detail = models.json()["detail"]
    assert detail["code"] == "AUTH_FAILED"
    assert "登录" in detail["message"]


def test_cli_alias_maps_to_official_id(
    client: TestClient, cli_env: dict[str, Any], tmp_path: Path
) -> None:
    _login_and_scan(cli_env, tmp_path, ".claude.json")
    created = client.post(f"{API}/providers/cli/claude-code", headers=AUTH)
    assert created.status_code == 201, created.text
    provider = created.json()
    assert provider["id"] == "cli-claude"
    assert provider["cli_id"] == "claude"

    duplicate = client.post(f"{API}/providers/cli/claude", headers=AUTH)
    assert duplicate.status_code == 409


# ---------------------------------------------------------------------------
# 4. native_search 恒 False + 老记录补清单
# ---------------------------------------------------------------------------


def test_native_search_cannot_be_enabled(
    client: TestClient, api_home: Path
) -> None:
    created = client.post(
        f"{API}/providers",
        json={
            "id": "cli-qwen-manual",
            "type": "cli_agent",
            "cli_id": "qwen",
            "models": ["qwen3-coder-plus"],
            "native_search": True,
            "models_source": "https://example.invalid/x",
        },
        headers=AUTH,
    )
    assert created.status_code == 201, created.text
    assert created.json()["native_search"] is False

    store = ProviderStore()
    record = store.create({"id": "cli-qwen-manual-2", "type": "cli_agent", "cli_id": "qwen"})
    assert record["native_search"] is False
    # 旧配置写了 true 也按 False 读
    cfg = ProviderConfig.from_dict({"id": "x", "type": "cli_agent", "native_search": True})
    assert cfg.native_search is False


def test_listing_fills_models_for_legacy_cli_records(
    client: TestClient, api_home: Path
) -> None:
    store = ProviderStore()
    store.create({"id": "cli-qwen", "type": "cli_agent", "cli_id": "qwen"})  # models 为空

    listed = client.get(f"{API}/providers", headers=AUTH)
    assert listed.status_code == 200, listed.text
    provider = listed.json()[0]
    assert provider["models"] == list(models_for("qwen"))
    assert provider["models_source"] == catalog_for("qwen").source  # type: ignore[union-attr]
    assert provider["default_model"] == "qwen3-coder-plus"


def test_cli_model_choice_reaches_argv(tmp_path: Path) -> None:
    """选了模型就必须真传给 CLI（``--model <id>``），没选就不传空值。"""

    launcher = make_fake_cli(
        tmp_path,
        "argv-cli",
        "import json, sys\n"
        "sys.stdin.read()\n"
        "sys.stdout.write(json.dumps(sys.argv[1:]))\n",
    )
    spec = cli_module.find_spec("claude")
    assert spec is not None

    chosen = CliAgent(spec, launcher=[str(launcher)], model="opus").run("hi")
    assert chosen.ok is True
    assert json.loads(chosen.text) == ["--model", "opus", "-p", "--tools", ""]
    assert all("hi" != part for part in chosen.command)

    plain = CliAgent(spec, launcher=[str(launcher)]).run("hi")
    assert "--model" not in json.loads(plain.text)


def test_gateway_passes_selected_model_to_cli(
    cli_env: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launcher = make_fake_cli(
        tmp_path,
        "argv-gateway",
        "import json, sys\n"
        "sys.stdin.read()\n"
        "sys.stdout.write(json.dumps(sys.argv[1:]))\n",
    )
    monkeypatch.setattr(cli_module, "resolve_executable", lambda *a, **kw: str(launcher))
    provider = ProviderConfig.from_dict(
        {
            "id": "cli-claude",
            "type": "cli_agent",
            "cli_id": "claude",
            "default_model": "haiku",
            "models": ["haiku", "opus"],
        }
    )
    gateway = LLMGateway([provider])

    async def stream(model: str) -> list[Any]:
        return [
            chunk
            async for chunk in gateway.stream_chat(
                [{"role": "user", "content": "ping"}], model=model
            )
        ]

    text = "".join(chunk.text for chunk in asyncio.run(stream("opus")) if chunk.kind == "text")
    assert json.loads(text) == ["--model", "opus", "-p", "--tools", ""]

    text = "".join(chunk.text for chunk in asyncio.run(stream("")) if chunk.kind == "text")
    assert json.loads(text)[:2] == ["--model", "haiku"]  # 空 model → 供应商默认模型


# ---------------------------------------------------------------------------
# 5. gateway 层：/models 的 CLI 分支
# ---------------------------------------------------------------------------


def test_gateway_list_models_for_cli_provider(
    cli_env: dict[str, Any], tmp_path: Path
) -> None:
    provider = ProviderConfig.from_dict(
        {"id": "cli-claude", "type": "cli_agent", "cli_id": "claude"}
    )
    gateway = LLMGateway([provider])

    _login_and_scan(cli_env, tmp_path, ".claude.json")
    assert asyncio.run(gateway.list_models("cli-claude")) == list(models_for("claude"))

    empty = tmp_path / "no-login"
    empty.mkdir()
    cli_env["use_home"](empty)
    with pytest.raises(LLMError) as excinfo:
        asyncio.run(gateway.list_models("cli-claude"))
    assert excinfo.value.code is LLMErrorCode.AUTH_FAILED


def test_gateway_list_models_without_catalog_is_honest(
    cli_env: dict[str, Any], tmp_path: Path
) -> None:
    """hermes 没有官方模型清单：不编，报 MODEL_NOT_FOUND；用户手填的 models 才认。"""

    hermes = ProviderConfig.from_dict({"id": "cli-hermes", "type": "cli_agent", "cli_id": "hermes"})
    gateway = LLMGateway([hermes])
    cli_env["use_home"](fake_home_with_login(tmp_path, ".hermes/.env"))

    with pytest.raises(LLMError) as excinfo:
        asyncio.run(gateway.list_models("cli-hermes"))
    assert excinfo.value.code is LLMErrorCode.MODEL_NOT_FOUND
    assert "不猜" in str(excinfo.value) or "权威" in str(excinfo.value) or "可核实" in str(excinfo.value)

    manual = ProviderConfig.from_dict(
        {
            "id": "cli-hermes",
            "type": "cli_agent",
            "cli_id": "hermes",
            "models": ["hermes-4"],
        }
    )
    assert asyncio.run(LLMGateway([manual]).list_models("cli-hermes")) == ["hermes-4"]
