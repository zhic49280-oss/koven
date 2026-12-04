"""生图工具与订阅型能力来源（secrets_catalog 的 ``media`` 分类）。

验收点：

- 生图条目都在 ``media`` 分类，且都给出 ``provider_hint``（界面据此归入「图像生成」组）；
- 有真实鉴权校验端点的条目用厂商公开地址，没有的必须 ``unsupported``，不许假绿点；
- 订阅型条目 ``via="subscription"``，没有可写入的 Key（``takes_key`` 为假）；
- REST 目录接口把 ``via`` / ``provider_hint`` 暴露给前端。
"""

from __future__ import annotations

from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from dev_swarm.api import secrets as secrets_api
from dev_swarm.api.app import create_app
from dev_swarm.providers.vault import MemoryVault
from dev_swarm.runtime import handshake
from dev_swarm.secrets.catalog import CatalogEntry, CatalogError, load_catalog
from dev_swarm.secrets.service import SecretService, SecretServiceError

TOKEN = "p601" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}

IMAGE_IDS = {
    "fal",
    "replicate",
    "stability",
    "siliconflow",
    "openai-image",
    "gemini-image",
    "hermes-image",
    "codex-image",
    "google-image-sub",
}
SUBSCRIPTION_IDS = {"hermes-image", "codex-image", "google-image-sub"}

#: 每个 Key 型生图条目的测试地址必须落在厂商自己的域名（防止抄错/编造）。
EXPECTED_TEST_HOSTS = {
    "replicate": "api.replicate.com",
    "stability": "api.stability.ai",
    "siliconflow": "api.siliconflow.cn",
    "openai-image": "api.openai.com",
    "gemini-image": "generativelanguage.googleapis.com",
}


def _entries() -> dict[str, CatalogEntry]:
    return {entry.id: entry for entry in load_catalog()}


def test_image_entries_exist_in_media_with_provider_hint() -> None:
    entries = _entries()
    missing = IMAGE_IDS - set(entries)
    assert not missing, f"缺少生图条目：{sorted(missing)}"
    for image_id in IMAGE_IDS:
        entry = entries[image_id]
        assert entry.category == "media", image_id
        assert entry.via in {"api_key", "subscription", "cli"}, image_id
        assert entry.provider_hint.strip(), image_id
        assert entry.docs_url.startswith("https://"), image_id


def test_key_entries_use_vendor_test_endpoints() -> None:
    entries = _entries()
    for image_id, host in EXPECTED_TEST_HOSTS.items():
        entry = entries[image_id]
        assert entry.supported is True, image_id
        assert urlparse(entry.test_url).hostname == host, image_id
    # fal 没有公开的鉴权校验端点：必须如实标 unsupported。
    assert entries["fal"].test_kind == "unsupported"


def test_subscription_entries_do_not_take_a_key() -> None:
    entries = _entries()
    for image_id in SUBSCRIPTION_IDS:
        entry = entries[image_id]
        assert entry.via == "subscription", image_id
        assert entry.takes_key is False, image_id
        assert entry.test_kind == "unsupported", image_id
        assert entry.supported is False, image_id
        # 订阅型条目没有可校验端点，测试不能发请求、不能假成功。
        assert entry.test_url == "", image_id


def test_catalog_exposes_via_and_provider_hint() -> None:
    payload = _entries()["hermes-image"].to_dict()
    assert payload["via"] == "subscription"
    assert payload["provider_hint"] == "Nous Portal 订阅 · fal 队列"
    assert "value" not in payload


def test_invalid_via_is_rejected() -> None:
    with pytest.raises(CatalogError):
        CatalogEntry.from_mapping(
            {
                "id": "bogus",
                "category": "media",
                "ref": "cred:provider:bogus",
                "test_kind": "unsupported",
                "via": "magic",
            }
        )


def test_subscription_entries_reject_key_writes() -> None:
    vault = MemoryVault()
    service = SecretService(vault)
    with pytest.raises(SecretServiceError) as excinfo:
        service.set("hermes-image", "should-not-be-stored")
    assert excinfo.value.code == "SECRET_NOT_WRITABLE"
    assert vault.list_refs() == []


def test_catalog_endpoint_returns_new_fields() -> None:
    handshake.set_handshake_token(TOKEN)
    secrets_api.set_secret_service_factory(lambda: SecretService(MemoryVault()))
    try:
        with TestClient(create_app()) as client:
            response = client.get("/api/v1/secrets/catalog", headers=AUTH)
    finally:
        secrets_api.set_secret_service_factory(None)
        handshake.clear_handshake_token()

    assert response.status_code == 200, response.text
    items = {item["id"]: item for item in response.json()["items"]}
    assert items["fal"]["provider_hint"] == "FLUX / nano-banana / gpt-image"
    assert items["fal"]["capabilities"] == ["image"]
    assert items["firecrawl"]["capabilities"] == ["search", "extract"]
    assert items["hermes-image"]["via"] == "subscription"
    assert items["hermes-image"]["supported"] is False
