"""运行时窗口解析：真实来源（``storage.model_catalog``）优先于估算表。

钉住四件事：

1. 目录命中时用目录里的真实窗口，``window_source="model_catalog"``，并把
   ``verified_at`` / ``source``（``endpoint`` / ``models_dev``）带进 ``session_fold``；
2. 目录未命中时回落 ``config.agent.context_window``（仍是真实来源，可折叠）；
3. 目录和配置都没有时不折叠，``reason="context_window_unavailable"`` 可读；
4. 目录文件损坏 / 记录非法时 ``lookup`` 返回 ``None`` 且不抛，窗口解析继续回落。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from koven.core.db import SwarmDB
from koven.roles.profiles import default_profile
from koven.runtime.agent_runtime import LocalAgentRuntime
from koven.runtime.interfaces import WorkerTaskSpec
from koven.runtime.worker_loop import LocalWorkerLoop
from koven.storage import model_catalog

BASE_URL = "https://api.example.com/v1"


class _Gateway:
    """最小网关：只有 ``provider()``，够窗口解析用。"""

    def __init__(self, provider: Any = None) -> None:
        self._provider = provider

    def provider(self, provider_id: str = "") -> Any:
        if self._provider is None:
            raise KeyError(provider_id or "no-provider")
        return self._provider


def _gateway(provider_type: str = "openai", base_url: str = BASE_URL) -> _Gateway:
    return _Gateway(
        SimpleNamespace(type=provider_type, base_url=base_url, default_model="gpt-4o")
    )


def _spec(
    tmp_path: Path, *, provider_id: str = "openai", model: str = "gpt-4o", **over: Any
) -> WorkerTaskSpec:
    payload: dict[str, Any] = {
        "session_id": "sess-catalog",
        "run_id": "run-catalog",
        "card_id": "card-catalog",
        "role": "backend",
        "goal": "验证窗口解析",
        "system_context": "你是后端工程师。",
        "working_directory": str(tmp_path),
        "provider_id": provider_id,
        "model": model,
    }
    payload.update(over)
    return WorkerTaskSpec(**payload)


def _config(context_window: int = 0) -> SimpleNamespace:
    return SimpleNamespace(
        agent=SimpleNamespace(context_window=context_window),
        compression=SimpleNamespace(max_context_ratio=0.5, keep_recent_turns=4),
    )


def _runtime(tmp_path: Path, *, window: int = 0, gateway: Any = None) -> LocalAgentRuntime:
    return LocalAgentRuntime(
        gateway if gateway is not None else _gateway(),
        config=_config(window),
        paths=tmp_path,
    )


def _seed_catalog(
    tmp_path: Path,
    *,
    window: int = 64_000,
    model: str = "gpt-4o",
    source: str = "endpoint",
) -> None:
    written = model_catalog.upsert_many(
        [
            {
                "provider_id": "openai",
                "model": model,
                "base_url": BASE_URL,
                "context_window": window,
            }
        ],
        source,
        paths=tmp_path,
    )
    assert written == 1


@pytest.fixture()
def db(tmp_path: Path) -> SwarmDB:
    database = SwarmDB(tmp_path / "catalog.db")
    try:
        yield database
    finally:
        database.close()


@pytest.fixture()
def session(db: SwarmDB, tmp_path: Path) -> str:
    project = db.create_project(name="window", root_path=str(tmp_path / "repo"))
    created = db.create_session(project_id=project["id"], title="window resolution")
    return str(created["id"])


def test_catalog_hit_beats_config_and_records_provenance(tmp_path: Path) -> None:
    _seed_catalog(tmp_path, window=64_000)
    runtime = _runtime(tmp_path, window=999_000)

    budget = runtime._build_budget(_spec(tmp_path), default_profile("backend"))

    # 目录真值优先于 config.agent.context_window；estimated=False 才会参与折叠。
    assert budget.context_window == 64_000
    assert budget.context_window_estimated is False
    assert budget.context_window_source == "model_catalog"
    assert budget.context_window_verified_at.endswith("Z")
    assert budget.context_window_verified_source == "endpoint"


def test_models_dev_source_is_carried_through(tmp_path: Path) -> None:
    _seed_catalog(tmp_path, window=200_000, source="models_dev")
    runtime = _runtime(tmp_path)

    budget = runtime._build_budget(_spec(tmp_path), default_profile("backend"))

    assert budget.context_window == 200_000
    assert budget.context_window_source == "model_catalog"
    assert budget.context_window_verified_source == "models_dev"


def test_catalog_hit_uses_provider_default_model_when_spec_omits_model(tmp_path: Path) -> None:
    _seed_catalog(tmp_path, window=64_000)
    runtime = _runtime(tmp_path)

    budget = runtime._build_budget(_spec(tmp_path, model=""), default_profile("backend"))

    # spec.model 为空时按网关同样的顺序取 provider.default_model 去查目录。
    assert budget.context_window == 64_000
    assert budget.context_window_source == "model_catalog"


def test_spec_window_still_wins_over_catalog(tmp_path: Path) -> None:
    _seed_catalog(tmp_path, window=64_000)
    runtime = _runtime(tmp_path)

    budget = runtime._build_budget(
        _spec(tmp_path, context_window=32_000), default_profile("backend")
    )

    assert budget.context_window == 32_000
    assert budget.context_window_source == "spec.context_window"
    assert budget.context_window_verified_at == ""


async def test_catalog_window_reaches_session_fold_with_provenance(
    db: SwarmDB, session: str, tmp_path: Path
) -> None:
    _seed_catalog(tmp_path, window=64_000)
    runtime = _runtime(tmp_path)
    spec = _spec(tmp_path, session_id=session, run_id="run-1", card_id="card-1")
    budget = runtime._build_budget(spec, default_profile("backend"))

    loop = LocalWorkerLoop(
        spec,
        gateway=_gateway(),
        worker_id="wk_catalog",
        budget=budget,
        db=db,
        config=_config(),
    )
    fold = await loop._fold_persisted_session()

    assert fold["enabled"] is True
    assert fold["window_source"] == "model_catalog"
    assert fold["context_window"] == 64_000
    assert fold["verified_at"] == budget.context_window_verified_at
    assert fold["source"] == "endpoint"


def test_catalog_miss_falls_back_to_config(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path, window=32_000)  # 目录为空

    budget = runtime._build_budget(_spec(tmp_path), default_profile("backend"))

    assert budget.context_window == 32_000
    assert budget.context_window_estimated is False
    assert budget.context_window_source == "config.agent.context_window"
    assert budget.context_window_verified_at == ""


async def test_catalog_miss_uses_config_window_in_session_fold(
    db: SwarmDB, session: str, tmp_path: Path
) -> None:
    runtime = _runtime(tmp_path, window=32_000)
    spec = _spec(tmp_path, session_id=session, run_id="run-1", card_id="card-1")
    budget = runtime._build_budget(spec, default_profile("backend"))

    loop = LocalWorkerLoop(
        spec,
        gateway=_gateway(),
        worker_id="wk_config",
        budget=budget,
        db=db,
        config=_config(),
    )
    fold = await loop._fold_persisted_session()

    assert fold["enabled"] is True
    assert fold["window_source"] == "config.agent.context_window"
    assert fold["context_window"] == 32_000


async def test_no_catalog_no_config_does_not_fold(
    db: SwarmDB, session: str, tmp_path: Path
) -> None:
    runtime = _runtime(tmp_path, window=0)  # 目录空、config 未配置

    budget = runtime._build_budget(_spec(tmp_path), default_profile("backend"))
    assert budget.context_window_estimated is True
    assert budget.context_window_source == "provider_type_default:openai"

    spec = _spec(tmp_path, session_id=session, run_id="run-1", card_id="card-1")
    loop = LocalWorkerLoop(
        spec,
        gateway=_gateway(),
        worker_id="wk_estimated",
        budget=budget,
        db=db,
        config=_config(),
    )
    fold = await loop._fold_persisted_session()

    # 估算窗口不得用来折叠；reason 必须能读懂为什么没折叠。
    assert fold["enabled"] is False
    assert fold["folded"] is False
    assert fold["reason"] == "context_window_unavailable"
    assert fold["window_source"] == "provider_type_default:openai"


def test_unknown_provider_falls_back_to_global_default(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path, window=0, gateway=_Gateway(None))

    budget = runtime._build_budget(_spec(tmp_path), default_profile("backend"))

    assert budget.context_window_estimated is True
    assert budget.context_window_source == "default_context_window"


def test_lookup_on_corrupt_catalog_returns_none_without_raising(tmp_path: Path) -> None:
    (tmp_path / model_catalog.MODEL_CATALOG_FILENAME).write_text(
        "{ this is not json", encoding="utf-8"
    )

    assert model_catalog.lookup("openai", "gpt-4o", BASE_URL, paths=tmp_path) is None
    assert model_catalog.load(tmp_path) == {}


def test_lookup_on_invalid_records_returns_none(tmp_path: Path) -> None:
    (tmp_path / model_catalog.MODEL_CATALOG_FILENAME).write_text(
        json.dumps(
            {
                "models": {
                    "openai/gpt-4o@https://api.example.com/v1": {
                        "context_window": "128k",  # 字符串不是数字
                        "source": "endpoint",
                        "verified_at": "2026-12-01T00:00:00Z",
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    assert model_catalog.lookup("openai", "gpt-4o", BASE_URL, paths=tmp_path) is None


def test_corrupt_catalog_does_not_break_window_resolution(tmp_path: Path) -> None:
    (tmp_path / model_catalog.MODEL_CATALOG_FILENAME).write_text("<<<broken>>>", encoding="utf-8")
    runtime = _runtime(tmp_path, window=48_000)

    budget = runtime._build_budget(_spec(tmp_path), default_profile("backend"))

    assert budget.context_window == 48_000
    assert budget.context_window_source == "config.agent.context_window"


def test_lookup_on_missing_file_returns_none(tmp_path: Path) -> None:
    assert model_catalog.lookup("openai", "gpt-4o", BASE_URL, paths=tmp_path) is None


def test_catalog_lookup_requires_paths_injected(tmp_path: Path) -> None:
    _seed_catalog(tmp_path, window=64_000)
    # 未注入 paths 时（旧装配/单测）不读家目录：走 config，而不是碰巧命中。
    runtime = LocalAgentRuntime(_gateway(), config=_config(12_000))

    budget = runtime._build_budget(_spec(tmp_path), default_profile("backend"))

    assert budget.context_window == 12_000
    assert budget.context_window_source == "config.agent.context_window"
