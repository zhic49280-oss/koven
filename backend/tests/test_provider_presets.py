"""B-D1b 验收：提供方预设目录 + 按预设创建供应商。

覆盖三个真实边界：

1. 预设目录是**静态元数据**：28 条（26 家 + 小米套餐 + 自定义入口），分组含
   ``custom``，响应里永远没有密钥字段；
2. ``from-preset`` 只做校验 + 落库 + 真实探测：``custom`` / ``xiaomi-plan`` 缺
   ``base_url`` 必须是 400 ``BASE_URL_REQUIRED``，未知 id 必须 404
   ``PRESET_NOT_FOUND``，探测失败也照样 201（不乐观置为可用）；
3. 旧 ``providers.json``（早于 extra_headers / credential_* 字段）可继续读取，
   新增供应商不会丢老记录。

探测请求全部打到 ``127.0.0.1:1``（必然拒连），不依赖外网，也不 stub 结果。
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dev_swarm.api.app import create_app
from dev_swarm.providers.presets import PresetError, get_preset, load_presets
from dev_swarm.runtime import handshake

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "provider-presets-home"

TOKEN = "b1d1" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
API = "/api/v1"

#: 必然拒连的本地端点：真实发起请求，但不会碰到外网，也不会等超时。
CLOSED_URL = "http://127.0.0.1:1/v1"


@pytest.fixture()
def fixture_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)
    (FIXTURE_HOME / "config").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)


@pytest.fixture()
def client(fixture_home: Path) -> Iterator[TestClient]:
    handshake.set_handshake_token(TOKEN)
    with TestClient(create_app()) as test_client:
        yield test_client
    handshake.clear_handshake_token()


def _presets(client: TestClient) -> dict:
    response = client.get(f"{API}/providers/presets", headers=AUTH)
    assert response.status_code == 200, response.text
    return response.json()


def _detail(response) -> dict:  # noqa: ANN001 - httpx.Response
    body = response.json()
    assert isinstance(body.get("detail"), dict), body
    return body["detail"]


def test_preset_catalog_has_100_plus_entries_and_custom_group(client: TestClient) -> None:
    body = _presets(client)
    ids = [preset["id"] for preset in body["presets"]]
    assert 100 <= len(ids) <= 130, len(ids)
    assert len(set(ids)) == len(ids)
    assert {"deepseek", "xiaomi-plan", "custom", "ollama"} <= set(ids)
    assert [group["id"] for group in body["groups"]] == [
        "cn",
        "global",
        "gateway",
        "local",
        "custom",
    ]


def test_preset_payload_exposes_requires_url_and_never_a_secret(client: TestClient) -> None:
    body = _presets(client)
    deepseek = next(preset for preset in body["presets"] if preset["id"] == "deepseek")
    assert deepseek["key_label"] == "粘贴 DeepSeek 密钥"
    assert deepseek["requires_url"] is False
    assert deepseek["base_url"].startswith("https://")

    xiaomi_plan = next(preset for preset in body["presets"] if preset["id"] == "xiaomi-plan")
    assert xiaomi_plan["requires_url"] is True
    assert xiaomi_plan["base_url"] == ""

    custom = next(preset for preset in body["presets"] if preset["id"] == "custom")
    assert custom["group"] == "custom"
    assert custom["requires_url"] is True
    assert custom["models"] == []

    # 静态目录里不可能出现密钥本体字段（api_key_prefix 只是格式提示）。
    for preset in body["presets"]:
        assert "api_key" not in preset
        assert "secret" not in preset


def test_preset_catalog_carries_billing_variants_with_distinct_endpoints(
    client: TestClient,
) -> None:
    body = _presets(client)
    zhipu = next(preset for preset in body["presets"] if preset["id"] == "zhipu")
    variants = {variant["id"]: variant for variant in zhipu["variants"]}
    assert set(variants) == {"payg", "coding-plan"}
    assert variants["payg"]["billing"] == "payg"
    assert variants["coding-plan"]["billing"] == "plan"
    assert (
        variants["payg"]["base_url"]
        != variants["coding-plan"]["base_url"]
        == "https://open.bigmodel.cn/api/coding/paas/v4"
    )

    # 小米 Token Plan 端点确实随账户而定：只能留空 + requires_url，不许编。
    xiaomi = next(preset for preset in body["presets"] if preset["id"] == "xiaomi")
    plan = next(variant for variant in xiaomi["variants"] if variant["billing"] == "plan")
    assert plan["requires_url"] is True
    assert plan["base_url"] == ""

    # 旧条目没有 variants 字段请求里也应出现空数组（前端无需判 undefined）。
    deepseek = next(preset for preset in body["presets"] if preset["id"] == "deepseek")
    assert deepseek["variants"] == []


def test_from_preset_uses_variant_base_url(client: TestClient) -> None:
    """选中订阅 variant 时，落库的 base_url 必须与按量付费不同。"""
    for variant_id, expected in (
        ("payg", "https://open.bigmodel.cn/api/paas/v4"),
        ("coding-plan", "https://open.bigmodel.cn/api/coding/paas/v4"),
    ):
        preset = get_preset("zhipu")
        variant = preset.variant(variant_id)
        assert variant is not None
        base_url = variant.base_url or CLOSED_URL
        response = client.post(
            f"{API}/providers/from-preset",
            json={
                "preset_id": "zhipu",
                "name": f"Zhipu {variant_id}",
                "base_url": base_url,
                "api_key": "test-zhipu-key",
            },
            headers=AUTH,
        )
        assert response.status_code == 201, response.text
        provider = response.json()["provider"]
        assert provider["base_url"] == expected
        # 每轮都清掉，避免第二次 409。
        client.delete(f"{API}/providers/{provider['id']}", headers=AUTH)


def test_invalid_variant_is_rejected(tmp_path: Path) -> None:
    """variants 的 base_url 同样不许编：空且未标 requires_url 直接报错。"""
    document = {
        "presets": [
            {
                "id": "bad-vendor",
                "name": "Bad Vendor",
                "group": "cn",
                "protocol": "openai_compatible",
                "base_url": "https://api.example.com/v1",
                "models": ["m"],
                "variants": [
                    {"id": "payg", "billing": "payg", "base_url": ""},
                ],
            }
        ]
    }
    target = tmp_path / "presets.json"
    target.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(PresetError) as caught:
        load_presets(target)
    assert "base_url" in str(caught.value)

    document["presets"][0]["variants"][0]["base_url"] = "https://api.example.com/v1"
    document["presets"][0]["variants"][0]["billing"] = "free"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(PresetError) as caught:
        load_presets(target)
    assert "billing" in str(caught.value)


def test_xiaomi_plan_without_base_url_is_rejected(client: TestClient) -> None:
    response = client.post(
        f"{API}/providers/from-preset",
        json={"preset_id": "xiaomi-plan", "api_key": "test-plan-key"},
        headers=AUTH,
    )
    assert response.status_code == 400
    detail = _detail(response)
    assert detail["code"] == "BASE_URL_REQUIRED"
    assert "base_url" in detail["message"]


def test_custom_without_model_is_rejected(client: TestClient) -> None:
    response = client.post(
        f"{API}/providers/from-preset",
        json={"preset_id": "custom", "api_key": "test-key", "base_url": CLOSED_URL},
        headers=AUTH,
    )
    assert response.status_code == 400
    assert _detail(response)["code"] == "MODEL_REQUIRED"


def test_unknown_preset_is_404(client: TestClient) -> None:
    response = client.post(
        f"{API}/providers/from-preset",
        json={"preset_id": "no-such-vendor", "api_key": "x"},
        headers=AUTH,
    )
    assert response.status_code == 404
    assert _detail(response)["code"] == "PRESET_NOT_FOUND"


def test_custom_entry_creates_provider_and_records_real_failure(client: TestClient) -> None:
    response = client.post(
        f"{API}/providers/from-preset",
        json={
            "preset_id": "custom",
            "name": "My Gateway",
            "protocol": "anthropic",
            "base_url": CLOSED_URL,
            "model": "my-model",
            "api_key": "test-custom-key",
        },
        headers=AUTH,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    provider = body["provider"]
    assert provider["id"].startswith("custom-my-gateway")
    assert provider["name"] == "My Gateway"
    assert provider["type"] == "anthropic"
    assert provider["base_url"] == CLOSED_URL
    assert provider["default_model"] == "my-model"
    assert provider["has_key"] is True
    assert "api_key" not in provider

    # 真实探测：连不上就是连不上，不允许被当成可用。
    assert body["test"]["ok"] is False
    assert body["test"]["error_code"] != ""

    listed = client.get(f"{API}/providers", headers=AUTH).json()
    assert [row["id"] for row in listed] == [provider["id"]]


def test_xiaomi_plan_with_url_saves_header_placeholder(client: TestClient) -> None:
    response = client.post(
        f"{API}/providers/from-preset",
        json={
            "preset_id": "xiaomi-plan",
            "base_url": "http://127.0.0.1:1/v1",
            "api_key": "test-plan-key",
        },
        headers=AUTH,
    )
    assert response.status_code == 201, response.text
    provider = response.json()["provider"]
    assert provider["id"] == "xiaomi-plan"
    assert provider["default_model"] == "mimo-v2.6-pro"
    assert provider["extra_headers"] == {"api-key": "{api_key}"}
    # 明文密钥绝不进 providers.json。
    raw = (FIXTURE_HOME / "config" / "providers.json").read_text(encoding="utf-8")
    assert "test-plan-key" not in raw


def test_legacy_providers_json_is_preserved(client: TestClient, fixture_home: Path) -> None:
    legacy = {
        "providers": [
            {
                "id": "legacy",
                "name": "Legacy",
                "type": "openai",
                "base_url": "http://127.0.0.1:9/v1",
                "default_model": "gpt-legacy",
                "models": ["gpt-legacy"],
                "enabled": True,
            }
        ]
    }
    (fixture_home / "config" / "providers.json").write_text(
        json.dumps(legacy), encoding="utf-8"
    )

    before = client.get(f"{API}/providers", headers=AUTH)
    assert before.status_code == 200
    rows = before.json()
    assert [row["id"] for row in rows] == ["legacy"]
    assert rows[0]["has_key"] is False

    created = client.post(
        f"{API}/providers/from-preset",
        json={
            "preset_id": "deepseek",
            "base_url": "http://127.0.0.1:1/v1",
            "api_key": "test-deepseek-key",
        },
        headers=AUTH,
    )
    assert created.status_code == 201, created.text
    ids = [row["id"] for row in client.get(f"{API}/providers", headers=AUTH).json()]
    assert ids == ["legacy", "deepseek"]
