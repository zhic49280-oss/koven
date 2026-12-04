"""供应商「上次测试结果」持久化（last_test）的验收测试。

覆盖四类真实边界：

1. 成功写入：``record_test(ok=True, ...)`` 把
   ``{at, latency_ms, ok, code, model}`` 落进 ``providers.json`` 对应记录，
   既有字段与键顺序不变，其它供应商记录不受影响；
2. 失败写入：``ok=False`` + 错误码同样落盘（失败也是真实结论）；
3. 向后兼容：老 ``providers.json`` 没有 ``last_test``（或字段损坏）时照常读取，
   ``public()["last_test"]`` 为 ``None``，绝不抛错；
4. 并发写入不破坏其它字段（REST 每个请求新建 ``ProviderStore``，这里按同样方式并发）。

写盘全部落在 ``tmp_path``，不碰真实用户目录。
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dev_swarm.api.app import create_app
from dev_swarm.providers.store import ProviderStore, ProviderStoreError
from dev_swarm.providers.vault import MemoryVault
from dev_swarm.runtime import handshake
from dev_swarm.storage.paths import AppPaths

TOKEN = "1a57" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
API = "/api/v1"

#: 必然拒连的本地端点：真实发请求，但不依赖外网。
CLOSED_URL = "http://127.0.0.1:1/v1"

_LAST_TEST_KEYS = {"at", "latency_ms", "ok", "code", "model"}

#: 显然虚假的测试密钥：只应进保险库，绝不能出现在 providers.json / REST 响应里。
FAKE_SECRET = "sk-unit-test-secret-123456"


def _store(tmp_path: Path) -> ProviderStore:
    return ProviderStore(AppPaths(tmp_path / "providers-home"), vault=MemoryVault())


def _seed(
    store: ProviderStore, provider_id: str, *, model: str = "gpt-4o", api_key: str | None = None
) -> dict:
    return store.create(
        {
            "id": provider_id,
            "name": f"{provider_id} name",
            "type": "openai",
            "base_url": f"https://{provider_id}.example.com/v1",
            "default_model": model,
        },
        api_key,
    )


def _raw_items(store: ProviderStore) -> list[dict]:
    path = store.paths.config_dir / "providers.json"
    return json.loads(path.read_text(encoding="utf-8"))["providers"]


def test_record_test_success_preserves_fields_and_appends_last_test(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _seed(store, "alpha", api_key=FAKE_SECRET)
    _seed(store, "beta")
    before = _raw_items(store)
    alpha_keys = list(before[0].keys())
    beta_snapshot = dict(before[1])

    written = store.record_test(
        "alpha", ok=True, latency_ms=842, code="", model="gpt-4o-mini"
    )

    assert set(written) == _LAST_TEST_KEYS
    assert written["ok"] is True
    assert written["latency_ms"] == 842
    assert written["model"] == "gpt-4o-mini"
    assert isinstance(written["at"], int) and written["at"] > 0

    after = _raw_items(store)
    # 既有键一个不少、顺序不变；last_test 追加在末尾。
    assert list(after[0].keys()) == alpha_keys + ["last_test"]
    assert after[0]["last_test"] == written
    assert {key: after[0][key] for key in alpha_keys} == {
        key: before[0][key] for key in alpha_keys
    }
    # 另一条记录逐字节不动。
    assert after[1] == beta_snapshot

    public = store.public(after[0])
    assert public["last_test"] == written
    assert public["has_key"] is True
    serialized = json.dumps(after, ensure_ascii=False) + json.dumps(public, ensure_ascii=False)
    assert FAKE_SECRET not in serialized


def test_record_test_failure_is_persisted_too(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _seed(store, "broken", model="gpt-4o")

    written = store.record_test(
        "broken", ok=False, latency_ms=37, code="UPSTREAM_401", model="gpt-4o"
    )

    assert written["ok"] is False
    assert written["code"] == "UPSTREAM_401"
    assert written["latency_ms"] == 37

    record = next(item for item in store.list() if item["id"] == "broken")
    assert record["last_test"] == written
    assert record["has_key"] is False
    # 再次写入覆盖旧结论，不叠加。
    second = store.record_test("broken", ok=True, latency_ms=5, model="gpt-4o")
    record = next(item for item in store.list() if item["id"] == "broken")
    assert record["last_test"] == second
    assert second["ok"] is True


def test_legacy_file_without_last_test_still_reads(tmp_path: Path) -> None:
    paths = AppPaths(tmp_path / "legacy-home")
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    (paths.config_dir / "providers.json").write_text(
        json.dumps(
            {
                "providers": [
                    {
                        "id": "legacy",
                        "type": "openai",
                        "base_url": "https://legacy.example.com/v1",
                        "default_model": "gpt-4o",
                        "custom_note": "keep me",
                    },
                    {"id": "garbled", "type": "openai", "last_test": "not-a-dict"},
                    {"id": "bad-number", "type": "openai", "last_test": {"at": "soon"}},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = ProviderStore(paths, vault=MemoryVault())

    assert store.get("legacy").last_test is None
    records = {item["id"]: item for item in store.list()}
    assert records["legacy"]["last_test"] is None
    assert records["garbled"]["last_test"] is None
    assert records["bad-number"]["last_test"] is None

    written = store.record_test("legacy", ok=True, latency_ms=11, model="gpt-4o")
    raw = json.loads((paths.config_dir / "providers.json").read_text(encoding="utf-8"))
    legacy = raw["providers"][0]
    assert legacy["last_test"] == written
    assert legacy["custom_note"] == "keep me"

    with pytest.raises(ProviderStoreError) as excinfo:
        store.record_test("missing", ok=True, latency_ms=1)
    assert excinfo.value.code == "PROVIDER_NOT_FOUND"
    assert excinfo.value.status_code == 404


def test_concurrent_record_test_keeps_other_fields_intact(tmp_path: Path) -> None:
    paths = AppPaths(tmp_path / "concurrent-home")
    seed_store = ProviderStore(paths, vault=MemoryVault())
    ids = [f"p{index}" for index in range(4)]
    for provider_id in ids:
        _seed(seed_store, provider_id, model=f"{provider_id}-model")
    baseline = {item["id"]: dict(item) for item in _raw_items(seed_store)}

    def write_once(provider_id: str, attempt: int) -> None:
        # 与 REST 一致：每次调用新建 store。
        ProviderStore(paths, vault=MemoryVault()).record_test(
            provider_id, ok=attempt % 2 == 0, latency_ms=attempt, model=f"{provider_id}-model"
        )

    jobs = [(provider_id, attempt) for provider_id in ids for attempt in range(25)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda job: write_once(*job), jobs))

    items = _raw_items(seed_store)
    assert [item["id"] for item in items] == ids
    for item in items:
        original = baseline[item["id"]]
        assert item["last_test"]["latency_ms"] == 24
        assert set(item["last_test"]) == _LAST_TEST_KEYS
        without_test = {key: value for key, value in item.items() if key != "last_test"}
        assert without_test == original
    # 没有留下临时文件/半截 JSON。
    assert not list(paths.config_dir.glob("*.tmp"))


def test_test_endpoint_persists_failure_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "api-home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(home))
    handshake.set_handshake_token(TOKEN)
    try:
        with TestClient(create_app()) as client:
            created = client.post(
                f"{API}/providers",
                json={
                    "id": "closed",
                    "name": "Closed",
                    "type": "openai_compatible",
                    "base_url": CLOSED_URL,
                    "default_model": "any-model",
                },
                headers=AUTH,
            )
            assert created.status_code == 201, created.text
            assert created.json()["last_test"] is None

            response = client.post(f"{API}/providers/closed/test", headers=AUTH)
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["ok"] is False
            assert body["latency_ms"] >= 0
            assert body["error_code"]

            listed = client.get(f"{API}/providers", headers=AUTH)
            assert listed.status_code == 200
            record = next(item for item in listed.json() if item["id"] == "closed")
            assert record["last_test"] is not None
            assert set(record["last_test"]) == _LAST_TEST_KEYS
            assert record["last_test"]["ok"] is False
            assert record["last_test"]["code"] == body["error_code"]
            assert record["last_test"]["latency_ms"] >= 0
            assert record["has_key"] is False
    finally:
        handshake.clear_handshake_token()


def test_update_keeps_test_history_only_when_connection_unchanged(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _seed(store, "keep")
    written = store.record_test("keep", ok=True, latency_ms=9, model="gpt-4o")

    renamed = store.update("keep", {"name": "new name"})
    assert renamed["last_test"] == written

    changed = store.update("keep", {"base_url": "https://other.example.com/v1"})
    assert changed["last_test"] is None
    raw = next(item for item in _raw_items(store) if item["id"] == "keep")
    assert "last_test" not in raw
