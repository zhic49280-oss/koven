"""模型窗口目录 + 端点/models.dev 采集 + meta API 的行为测试。

钉住四件事：

1. 未知模型返回 ``None`` / ``null``，**不是**编出来的默认窗口；
2. ``upsert_many`` 写入后 ``lookup`` 命中，``source`` / ``verified_at`` 原样保留；
3. 原子写 + 并发写不丢数据（线程同时 upsert，最终所有键都在）；
4. 端点不可用、models.dev 返回坏数据时返回空 + 原因，且**不写脏目录/坏缓存**。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from koven.api.models import get_model_meta
from koven.providers import model_metadata as metadata
from koven.storage import model_catalog as catalog
from koven.storage.paths import AppPaths


def _entry(
    provider: str = "openai",
    model: str = "gpt-4o",
    base_url: str = "https://api.openai.com/v1",
    window: int = 128_000,
    max_output: int | None = 16_384,
) -> dict[str, object]:
    return {
        "provider_id": provider,
        "model": model,
        "base_url": base_url,
        "context_window": window,
        "max_output": max_output,
    }


def test_unknown_model_is_none_and_catalog_is_empty(tmp_path: Path) -> None:
    assert catalog.load(tmp_path) == {}
    assert catalog.lookup("openai", "does-not-exist", "https://api.openai.com/v1", paths=tmp_path) is None
    assert catalog.refresh_needed(paths=tmp_path) is True
    assert not catalog.catalog_path(tmp_path).exists()


def test_upsert_then_lookup_preserves_source_and_verified_at(tmp_path: Path) -> None:
    written = catalog.upsert_many([_entry()], "endpoint", paths=tmp_path)
    assert written == 1

    record = catalog.lookup("openai", "gpt-4o", "https://api.openai.com/v1/", paths=tmp_path)
    assert record is not None
    assert record["context_window"] == 128_000
    assert record["max_output"] == 16_384
    assert record["source"] == "endpoint"
    assert record["verified_at"].endswith("Z")

    on_disk = json.loads(catalog.catalog_path(tmp_path).read_text(encoding="utf-8"))
    key = "openai/gpt-4o@https://api.openai.com/v1"
    assert on_disk["models"][key]["context_window"] == 128_000
    assert on_disk["models"][key]["source"] == "endpoint"
    assert catalog.refresh_needed(paths=tmp_path) is False


def test_invalid_entries_are_skipped_not_defaulted(tmp_path: Path) -> None:
    written = catalog.upsert_many(
        [
            {"provider_id": "x", "model": "m", "base_url": "", "context_window": 0},
            {"provider_id": "x", "model": "m2", "base_url": "", "context_window": None},
            {"provider_id": "", "model": "m3", "base_url": "", "context_window": 1000},
        ],
        "endpoint",
        paths=tmp_path,
    )
    assert written == 0
    assert catalog.load(tmp_path) == {}

    with pytest.raises(ValueError):
        catalog.upsert_many([_entry()], "made-up", paths=tmp_path)


def test_upsert_with_apppaths_does_not_rebuild_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """写入路径不许再重建家目录（这就是 ``test_concurrent_upserts_do_not_lose_data`` 偶发失败的真凶）。

    给 ``upsert_many`` 一个 ``AppPaths`` 实例时，``_resolve`` 必须原样返回它；
    一旦有人改回每次写入都 ``AppPaths(...)``（``ensure_dirs()`` + ``Path.resolve()``），
    这些锁外的句柄就会和锁内的 ``os.replace`` 抢同一个文件，并发用例又开始随机红。
    """

    paths = AppPaths(tmp_path)
    calls: list[str] = []
    original = AppPaths.ensure_dirs

    def counting_ensure_dirs(self: AppPaths) -> None:
        calls.append(str(self.root))
        original(self)

    monkeypatch.setattr(AppPaths, "ensure_dirs", counting_ensure_dirs)
    catalog.upsert_many([_entry()], "endpoint", paths=paths)

    assert calls == []
    assert catalog.lookup("openai", "gpt-4o", "https://api.openai.com/v1", paths=paths) is not None


def test_concurrent_upserts_do_not_lose_data(tmp_path: Path) -> None:
    """8 线程并发 upsert：一条都不许丢，且不留 .tmp / 坏 JSON。

    这里必须传 ``AppPaths`` 实例（与运行时一致：``providers.model_metadata.refresh``
    在一个刷新批次里只构造一次 AppPaths，再传给 ``upsert_many``）。传裸 ``Path``
    会让每次写入都在锁外重建 ``AppPaths`` 并 ``ensure_dirs()``——那串
    ``mkdir`` / ``Path.resolve()``（Windows realpath 会持有不带 FILE_SHARE_DELETE
    的句柄）会与另一线程锁内的 ``os.replace`` 抢同一个目标文件，偶发
    ``PermissionError: [WinError 5] 拒绝访问``。也就是说偶发失败来自路径解析
    与原子替换的窗口，不是读-改-写本身（后者全程在文件锁内）。
    """

    paths = AppPaths(tmp_path)
    threads = 8
    per_thread = 10
    barrier = threading.Barrier(threads)
    failures: list[BaseException] = []

    def worker(index: int) -> None:
        try:
            barrier.wait(timeout=10)
            for item in range(per_thread):
                catalog.upsert_many(
                    [_entry(model=f"model-{index}-{item}", window=1000 + item)],
                    "endpoint",
                    paths=paths,
                )
        except BaseException as exc:  # noqa: BLE001 - 线程里必须把异常带回主线程
            failures.append(exc)

    pool = [threading.Thread(target=worker, args=(index,)) for index in range(threads)]
    for thread in pool:
        thread.start()
    for thread in pool:
        thread.join(timeout=30)

    assert failures == []
    rows = catalog.load(paths)
    assert len(rows) == threads * per_thread
    for index in range(threads):
        for item in range(per_thread):
            assert f"openai/model-{index}-{item}@https://api.openai.com/v1" in rows

    # 原子写：目录里不应残留临时文件，文件本身必须是合法 JSON。
    tmp_files = [path for path in tmp_path.iterdir() if path.name.endswith(".tmp")]
    assert tmp_files == []
    json.loads(catalog.catalog_path(paths).read_text(encoding="utf-8"))


def test_endpoint_failure_is_reported_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("连接超时")

    monkeypatch.setattr(metadata, "_http_get_json", boom)
    target = metadata.ProviderTarget(
        id="openai",
        base_url="https://api.openai.com/v1",
        protocol="openai",
        api_key="secret",
    )

    result = metadata.fetch_endpoint(target)
    assert result.entries == ()
    assert "openai" in result.error and "连接超时" in result.error

    report = metadata.refresh([target], "endpoint", paths=tmp_path)
    assert report["updated"] == 0
    assert report["errors"] and report["errors"][0]["provider"] == "openai"
    assert catalog.load(tmp_path) == {}
    assert not catalog.catalog_path(tmp_path).exists()


def test_models_dev_bad_payload_is_failure_and_never_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(metadata, "_http_get_json", lambda *_a, **_k: {"providers": {}})

    result = metadata.fetch_models_dev(paths=tmp_path, force=True)
    assert result.data is None
    assert result.error and "注册表" in result.error
    cache = tmp_path / "cache" / metadata.MODELS_DEV_CACHE_FILENAME
    assert not cache.exists()

    target = metadata.ProviderTarget(id="openai", base_url="https://api.openai.com/v1")
    report = metadata.refresh([target], "models-dev", paths=tmp_path)
    assert report["updated"] == 0
    assert catalog.load(tmp_path) == {}


def test_models_dev_alias_matching_and_zero_context_skipped(tmp_path: Path) -> None:
    # 线上 api.json 的真实形状：顶层就是 provider 映射（不是 {"providers": ...}）。
    registry = {
        "google": {
            "models": {
                "gemini-2.5-pro": {"limit": {"context": 1_048_576, "output": 65_536}},
                "gemini-invalid": {"limit": {"context": 0}},
            }
        }
    }
    target = metadata.ProviderTarget(id="gemini", base_url="https://generativelanguage.googleapis.com/v1beta")
    entries, note = metadata.models_dev_entries(registry, target)
    assert note == ""
    assert len(entries) == 1
    assert entries[0]["model"] == "gemini-2.5-pro"
    assert entries[0]["context_window"] == 1_048_576
    assert entries[0]["max_output"] == 65_536

    # 旧版/镜像的 {"providers": {...}} 包一层也要能读。
    wrapped_entries, wrapped_note = metadata.models_dev_entries({"providers": registry}, target)
    assert wrapped_note == ""
    assert wrapped_entries == entries

    # 没有别名的 provider 直接跳过，不按模型名跨 provider 猜。
    unknown = metadata.ProviderTarget(id="custom", base_url="https://example.test/v1")
    entries, note = metadata.models_dev_entries(registry, unknown)
    assert entries == []
    assert "别名" in note


def test_endpoint_payload_parses_openrouter_and_gemini_shapes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payloads = {
        "openrouter": {
            "data": [
                {"id": "openai/gpt-4o", "context_length": 128_000,
                 "top_provider": {"max_completion_tokens": 16_384}},
                {"id": "no-window-model"},
            ]
        },
        "gemini": {
            "models": [
                {"name": "models/gemini-2.5-pro", "inputTokenLimit": 1_048_576,
                 "outputTokenLimit": 65_536}
            ]
        },
    }
    monkeypatch.setattr(
        metadata,
        "_http_get_json",
        lambda url, headers=None, timeout=15.0: payloads["gemini" if "generativelanguage" in url else "openrouter"],
    )

    openrouter = metadata.fetch_endpoint(
        metadata.ProviderTarget(id="openrouter", base_url="https://openrouter.ai/api/v1")
    )
    assert openrouter.error == ""
    assert openrouter.entries[0]["model"] == "openai/gpt-4o"
    assert openrouter.entries[0]["context_window"] == 128_000
    assert len(openrouter.entries) == 1  # 没有窗口字段的条目不写

    gemini = metadata.fetch_endpoint(
        metadata.ProviderTarget(
            id="gemini", base_url="https://generativelanguage.googleapis.com/v1beta", protocol="gemini"
        )
    )
    assert gemini.entries[0]["model"] == "gemini-2.5-pro"
    assert gemini.entries[0]["context_window"] == 1_048_576


def test_refresh_models_dev_writes_catalog_with_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = {
        "openai": {
            "models": {
                "gpt-4o": {"limit": {"context": 128_000, "output": 16_384}},
                "no-limit": {},
            }
        }
    }
    monkeypatch.setattr(metadata, "_http_get_json", lambda *_a, **_k: registry)
    target = metadata.ProviderTarget(id="openai", base_url="https://api.openai.com/v1")

    report = metadata.refresh([target], "models-dev", paths=tmp_path)
    assert report["updated"] == 1
    assert report["sources"][0]["source"] == "models-dev"
    assert report["sources"][0]["error"] == ""

    record = catalog.lookup("openai", "gpt-4o", "https://api.openai.com/v1", paths=tmp_path)
    assert record is not None
    assert record["context_window"] == 128_000
    assert record["source"] == "models_dev"


def test_http_meta_endpoint_is_registered_and_guarded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真实 HTTP 路由：未带 token 401；带 token 后命中本地目录 / 未知返回 null。"""

    from fastapi.testclient import TestClient

    from koven.api.app import create_app
    from koven.runtime import handshake

    monkeypatch.setenv("KOVEN_HOME", str(tmp_path))
    catalog.upsert_many([_entry()], "endpoint")

    token = "t" * 32
    handshake.set_handshake_token(token)
    try:
        client = TestClient(create_app())
        params = {"provider": "openai", "model": "gpt-4o", "base_url": "https://api.openai.com/v1"}
        assert client.get("/api/v1/models/meta", params=params).status_code == 401

        headers = {"Authorization": f"Bearer {token}"}
        known = client.get("/api/v1/models/meta", params=params, headers=headers)
        assert known.status_code == 200
        assert known.json()["context_window"] == 128_000
        assert known.json()["source"] == "endpoint"

        unknown = client.get(
            "/api/v1/models/meta",
            params={"provider": "openai", "model": "not-there"},
            headers=headers,
        )
        assert unknown.status_code == 200
        assert unknown.json() == {"context_window": None, "reason": "unknown"}
    finally:
        handshake.clear_handshake_token()


def test_meta_api_returns_null_for_unknown_and_record_for_known(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KOVEN_HOME", str(tmp_path))

    unknown = get_model_meta(provider="openai", model="not-there", base_url="")
    assert unknown == {"context_window": None, "reason": "unknown"}

    catalog.upsert_many([_entry()], "models_dev")
    known = get_model_meta(provider="openai", model="gpt-4o", base_url="")
    assert known["context_window"] == 128_000
    assert known["source"] == "models_dev"
    assert known["verified_at"].endswith("Z")


def test_endpoint_request_propagates_extra_headers_with_api_key_placeholder() -> None:
    target = metadata.ProviderTarget(
        id="xiaomi",
        base_url="https://api.xiaomimimo.com/v1",
        protocol="openai",
        api_key="sk-mimo-secret",
        extra_headers={"api-key": "{api_key}", "x-custom": "fixed"},
    )
    url, headers = metadata._endpoint_request(target)
    assert url == "https://api.xiaomimimo.com/v1/models"
    assert headers["api-key"] == "sk-mimo-secret"
    assert headers["x-custom"] == "fixed"
