"""Tests for keyless local provider auto-discovery and ``/api/v1/health`` ``web_ui`` flag."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from koven.api.app import create_app
from koven.providers.adapters.openai_compat import _headers as openai_compat_headers
from koven.providers.local_discovery import discover_local_providers, fetch_local_models
from koven.providers.store import ProviderStore
from koven.runtime import handshake
from koven.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "local-discovery-home"
TOKEN = "1d15" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)
    (FIXTURE_HOME / "config").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)


def test_fetch_local_models_omits_auth_header_and_handles_formats() -> None:
    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        url = str(request.url)
        if url == "http://127.0.0.1:1234/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen3-coder"}, {"id": "qwen3-coder"}]})
        if url == "http://127.0.0.1:11434/v1/models":
            return httpx.Response(200, json={"models": [{"name": "models/llama3.2"}]})
        if url == "http://127.0.0.1:8000/v1/models":
            return httpx.Response(500, text="oops")
        return httpx.Response(200, content=b"not-json")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert fetch_local_models("http://127.0.0.1:1234/v1", client=client) == ["qwen3-coder"]
        assert fetch_local_models("http://127.0.0.1:11434/v1", client=client) == ["llama3.2"]
        assert fetch_local_models("http://127.0.0.1:8000/v1", client=client) == []
        assert fetch_local_models("http://127.0.0.1:9000/v1", client=client) == []

    assert all("authorization" not in {k.lower() for k in h} for h in seen_headers)
    assert "Authorization" not in openai_compat_headers({"api_key": ""})
    assert openai_compat_headers({"api_key": "sk-test"})["Authorization"] == "Bearer sk-test"


def test_discover_local_providers_creates_keyless_and_dedups_port_8080(home: Path) -> None:
    store = ProviderStore(paths=AppPaths(home))
    probed: list[str] = []

    def fake_fetch(base_url: str) -> list[str]:
        probed.append(base_url)
        return {
            "http://127.0.0.1:1234/v1": ["qwen3-coder-30b", "deepseek-r1"],
            "http://127.0.0.1:11434/v1": ["llama3.2:latest"],
            "http://127.0.0.1:8080/v1": ["gemma-3-27b"],
        }.get(base_url, [])

    found = discover_local_providers(store, fetcher=fake_fetch)

    assert len([u for u in probed if u == "http://127.0.0.1:8080/v1"]) == 1
    found_ids = [item["id"] for item in found]
    assert "lmstudio" in found_ids
    assert "ollama" in found_ids
    # llama-cpp and localai share :8080 -> only one created
    assert len([i for i in found_ids if i in {"llama-cpp", "localai"}]) == 1

    listed = {row["id"]: row for row in store.list()}
    assert listed["lmstudio"]["enabled"] is True
    assert listed["lmstudio"]["has_key"] is False
    assert listed["lmstudio"]["default_model"] == "qwen3-coder-30b"
    assert listed["lmstudio"]["models"] == ["qwen3-coder-30b", "deepseek-r1"]


def test_discover_local_providers_strips_placeholder_and_preserves_disabled(home: Path) -> None:
    store = ProviderStore(paths=AppPaths(home))
    store.create(
        {
            "id": "lmstudio",
            "name": "LM Studio",
            "type": "openai_compatible",
            "base_url": "http://127.0.0.1:1234/v1",
            "default_model": "local-model",
            "models": ["local-model"],
            "enabled": False,
        }
    )

    found = discover_local_providers(
        store,
        fetcher=lambda url: ["custom-qwen3"] if url == "http://127.0.0.1:1234/v1" else [],
    )
    assert len(found) == 1
    assert found[0]["created"] is False

    cfg = store.get("lmstudio")
    assert cfg.models == ["custom-qwen3"]
    assert cfg.default_model == "custom-qwen3"
    assert cfg.enabled is False


def test_local_discover_api_and_health_web_ui(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import koven.api.providers as providers_api

    monkeypatch.setattr(
        providers_api,
        "discover_local_providers",
        lambda: [
            {
                "id": "lmstudio",
                "name": "LM Studio",
                "base_url": "http://127.0.0.1:1234/v1",
                "models": ["qwen3"],
                "created": True,
            }
        ],
    )
    bundle = tmp_path / "web_dist"
    bundle.mkdir(parents=True, exist_ok=True)
    (bundle / "index.html").write_text("<html><body>Koven</body></html>", encoding="utf-8")
    monkeypatch.setenv("KOVEN_WEB_DIST", str(bundle))

    handshake.set_handshake_token(TOKEN)
    try:
        with TestClient(create_app()) as client:
            health = client.get("/api/v1/health")
            assert health.status_code == 200
            assert health.json()["web_ui"] is True

            res = client.post("/api/v1/providers/local/discover", headers=AUTH)
            assert res.status_code == 200
            assert res.json() == {
                "discovered": [
                    {
                        "id": "lmstudio",
                        "name": "LM Studio",
                        "base_url": "http://127.0.0.1:1234/v1",
                        "models": ["qwen3"],
                        "created": True,
                    }
                ]
            }

        monkeypatch.setenv("KOVEN_WEB_DIST", str(tmp_path / "missing-dist"))
        with TestClient(create_app()) as client:
            assert client.get("/api/v1/health").json()["web_ui"] is False
    finally:
        handshake.clear_handshake_token()
