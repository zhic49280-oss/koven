"""会话级模型选择契约（v14）的真实行为测试。

覆盖：

1. 迁移 v14 只追加 ``swarm_sessions.provider_id/model`` 两列，旧库升级后历史行
   取到空串（「没选」不等于「选了某个默认值」）；
2. ``PATCH /sessions/{id}`` 校验供应商存在、模型在该供应商的 ``models`` 里，
   非法 400；可单独清空 provider（连带清空 model）或只清空 model；
3. ``POST /sessions/{id}/turns`` 的 ``provider_id/model`` 覆盖优先级：
   本次覆盖 > 会话存储 > 供应商 ``default_model``；覆盖不落库；非法覆盖 400；
4. ``LocalAgentRuntime`` 在 spec 缺路由时用会话选择补全（spec/run 覆盖优先），
   传给网关的是真实 ``provider_id`` / ``model``；
5. snapshot 的 ``session`` 返回当前 provider/model（前端据此显示真实选择）。
"""

from __future__ import annotations

import asyncio
import copy
import os
import shutil
import sqlite3
import uuid
from collections.abc import AsyncIterator, Iterator, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

import httpx
import pytest

from koven.api.app import create_app
from koven.api.swarm_service import SwarmService
from koven.core.db import SwarmDB
from koven.core.migrations import (
    MIGRATIONS,
    apply_migrations,
    current_version,
    split_sql_statements,
)
from koven.providers.types import NormalizedChunk, TokenUsage
from koven.runtime import handshake
from koven.runtime.agent_runtime import LocalAgentRuntime
from koven.runtime.interfaces import WorkerTaskSpec
from koven.storage.config_store import ConfigStore
from koven.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "session-model"
TOKEN = "sm14" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}

PROVIDERS = [
    {
        "id": "alpha",
        "name": "Alpha",
        "type": "openai",
        "base_url": "",
        "default_model": "alpha-default",
        "models": ["alpha-default", "alpha-large"],
        "enabled": True,
    },
    {
        "id": "beta",
        "name": "Beta",
        "type": "openai",
        "base_url": "",
        "default_model": "beta-default",
        "models": ["beta-default", "beta-large"],
        "enabled": True,
    },
]


def _rmtree(path: Path) -> None:
    if not path.exists():
        return

    def _onerror(func, target, _exc):  # noqa: ANN001 - shutil 3.11 回调签名
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    _rmtree(FIXTURE_HOME)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    _rmtree(FIXTURE_HOME)


@pytest.fixture()
def workspace(home: Path) -> Iterator[Path]:
    root = home / f"ws-{uuid.uuid4().hex[:6]}"
    root.mkdir(parents=True, exist_ok=True)
    yield root
    _rmtree(root)


def _write_providers(home: Path) -> None:
    ConfigStore(AppPaths(str(home))).write("providers.json", {"providers": copy.deepcopy(PROVIDERS)})


@pytest.fixture()
async def client(home: Path) -> AsyncIterator[httpx.AsyncClient]:
    handshake.set_handshake_token(TOKEN)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://sidecar.test", headers=AUTH, timeout=60.0
    ) as http_client:
        yield http_client
    handshake.clear_handshake_token()
    SwarmService.reset_instance()


class RecordingGateway:
    """记录每次 ``stream_chat`` 的真实路由参数；文本按脚本返回。"""

    def __init__(self, texts: Sequence[str] | None = None) -> None:
        self.texts = list(texts or ["收到。"])
        self.requests: list[dict[str, Any]] = []

    def provider(self, provider_id: str = "") -> SimpleNamespace:
        spec = next((item for item in PROVIDERS if item["id"] == provider_id), None)
        return SimpleNamespace(
            id=provider_id or (spec or {}).get("id", "fake"),
            type="openai",
            default_model=str((spec or {}).get("default_model") or ""),
            models=list((spec or {}).get("models") or []),
        )

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[NormalizedChunk]:
        self.requests.append(
            {
                "provider_id": kwargs.get("provider_id", ""),
                "model": kwargs.get("model", ""),
                "messages": copy.deepcopy([dict(message) for message in messages]),
            }
        )
        text = self.texts.pop(0) if self.texts else "收到。"
        yield NormalizedChunk(kind="text", text=text)
        yield NormalizedChunk(
            kind="usage", usage=TokenUsage(prompt_tokens=3, completion_tokens=2)
        )
        yield NormalizedChunk(kind="done", finish_reason="stop")

    async def aclose(self) -> None:
        return None


def _db() -> SwarmDB:
    return SwarmDB(AppPaths().db_path)


# ---------------------------------------------------------------------------
# 1. 迁移
# ---------------------------------------------------------------------------


def test_v14_migration_adds_provider_model_columns(tmp_path: Path) -> None:
    conn = sqlite3.connect(tmp_path / "fresh.sqlite")
    applied = apply_migrations(conn)
    assert applied == [version for version, _sql, _desc in MIGRATIONS]
    columns = {row[1]: row for row in conn.execute("PRAGMA table_info(swarm_sessions)")}
    assert columns["provider_id"][4] == "''"
    assert columns["model"][4] == "''"
    assert current_version(conn) == max(version for version, _sql, _desc in MIGRATIONS)
    assert apply_migrations(conn) == []  # 幂等
    conn.close()


def test_v14_upgrades_v13_database_without_rewriting_history(tmp_path: Path) -> None:
    conn = sqlite3.connect(tmp_path / "old.sqlite")
    for version, sql, description in MIGRATIONS[:13]:
        for statement in split_sql_statements(sql):
            conn.execute(statement)
        conn.execute(
            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, 0)",
            (version, description),
        )
    conn.execute(
        "INSERT INTO projects (id, name, root_path, created_at, updated_at) "
        "VALUES ('p1', 'p', 'C:/repo', 0, 0)"
    )
    conn.execute(
        "INSERT INTO swarm_sessions (id, project_id, title, created_at, updated_at) "
        "VALUES ('s1', 'p1', 'old', 0, 0)"
    )
    conn.commit()
    assert current_version(conn) == 13

    assert apply_migrations(conn) == [
        version for version, _sql, _desc in MIGRATIONS if version > 13
    ]
    row = conn.execute(
        "SELECT provider_id, model FROM swarm_sessions WHERE id = 's1'"
    ).fetchone()
    assert row == ("", "")
    conn.close()


# ---------------------------------------------------------------------------
# 2. PATCH 校验
# ---------------------------------------------------------------------------


async def _add_project(client: httpx.AsyncClient, workspace: Path) -> dict[str, Any]:
    response = await client.post("/api/v1/projects", json={"root_path": str(workspace)})
    assert response.status_code == 201, response.text
    return response.json()


async def _add_session(client: httpx.AsyncClient, project: dict[str, Any]) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/projects/{project['id']}/sessions",
        json={"title": "模型选择", "workspace_mode": "direct_workspace"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_patch_validates_and_persists_session_route(
    client: httpx.AsyncClient, home: Path, workspace: Path
) -> None:
    _write_providers(home)
    project = await _add_project(client, workspace)
    session = await _add_session(client, project)
    assert session["provider_id"] == "" and session["model"] == ""

    # 合法：provider + 其 models 里的模型
    patched = await client.patch(
        f"/api/v1/sessions/{session['id']}",
        json={"provider_id": "alpha", "model": "alpha-large"},
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert (body["provider_id"], body["model"]) == ("alpha", "alpha-large")

    # 供应商不存在 → 400
    unknown = await client.patch(
        f"/api/v1/sessions/{session['id']}", json={"provider_id": "nope"}
    )
    assert unknown.status_code == 400, unknown.text
    assert unknown.json()["detail"]["code"] == "PROVIDER_NOT_FOUND"

    # 模型不在该供应商的 models 里 → 400
    bad_model = await client.patch(
        f"/api/v1/sessions/{session['id']}",
        json={"provider_id": "alpha", "model": "gpt-nope"},
    )
    assert bad_model.status_code == 400, bad_model.text
    assert bad_model.json()["detail"]["code"] == "MODEL_NOT_FOUND"

    # 只清空 model：保留 provider，运行时回退 default_model
    cleared_model = await client.patch(
        f"/api/v1/sessions/{session['id']}", json={"model": ""}
    )
    assert cleared_model.status_code == 200, cleared_model.text
    assert cleared_model.json()["provider_id"] == "alpha"
    assert cleared_model.json()["model"] == ""

    # 清空 provider 连带清空 model（不留下孤儿模型）
    cleared = await client.patch(
        f"/api/v1/sessions/{session['id']}", json={"provider_id": ""}
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["provider_id"] == ""
    assert cleared.json()["model"] == ""

    # snapshot 的 session 也带同一份真实值
    await client.patch(
        f"/api/v1/sessions/{session['id']}",
        json={"provider_id": "beta", "model": "beta-large"},
    )
    snapshot = await client.get(f"/api/v1/sessions/{session['id']}/snapshot")
    assert snapshot.status_code == 200, snapshot.text
    selected = snapshot.json()["session"]
    assert (selected["provider_id"], selected["model"]) == ("beta", "beta-large")


async def test_patch_model_without_provider_is_rejected(
    client: httpx.AsyncClient, home: Path, workspace: Path
) -> None:
    _write_providers(home)
    project = await _add_project(client, workspace)
    session = await _add_session(client, project)

    response = await client.patch(
        f"/api/v1/sessions/{session['id']}", json={"model": "alpha-large"}
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "SESSION_MODEL_REQUIRES_PROVIDER"


# ---------------------------------------------------------------------------
# 3. turns 覆盖优先级
# ---------------------------------------------------------------------------


def _seed_session(
    db: SwarmDB, workspace: Path, *, provider_id: str, model: str
) -> str:
    project = db.create_project(name="turns", root_path=str(workspace), vcs_type="plain")
    session = db.create_session(
        project_id=str(project["id"]),
        title="turns-route",
        workspace_mode="direct_workspace",
        worktree_path=str(workspace),
        provider_id=provider_id,
        model=model,
    )
    return str(session["id"])


def _install_service(monkeypatch: pytest.MonkeyPatch, service: SwarmService) -> None:
    monkeypatch.setattr(SwarmService, "_instance", service)


async def test_turn_uses_session_route_when_no_override(
    client: httpx.AsyncClient, home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_providers(home)
    db = _db()
    session = _seed_session(db, workspace, provider_id="alpha", model="alpha-large")
    gateway = RecordingGateway(["会话路由回复。"])
    _install_service(monkeypatch, SwarmService(AppPaths(str(home)), db=db, gateway=gateway))

    response = await client.post(f"/api/v1/sessions/{session}/turns", json={"content": "hi"})
    assert response.status_code == 200, response.text
    assert gateway.requests[0]["provider_id"] == "alpha"
    assert gateway.requests[0]["model"] == "alpha-large"


async def test_turn_override_wins_and_is_not_persisted(
    client: httpx.AsyncClient, home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_providers(home)
    db = _db()
    session = _seed_session(db, workspace, provider_id="alpha", model="alpha-large")
    gateway = RecordingGateway(["覆盖回复。", "第二轮回退会话值。"])
    _install_service(monkeypatch, SwarmService(AppPaths(str(home)), db=db, gateway=gateway))

    overridden = await client.post(
        f"/api/v1/sessions/{session}/turns",
        json={"content": "用 beta", "provider_id": "beta", "model": "beta-large"},
    )
    assert overridden.status_code == 200, overridden.text
    assert (gateway.requests[0]["provider_id"], gateway.requests[0]["model"]) == (
        "beta",
        "beta-large",
    )
    stored = db.get_session(session)
    assert stored is not None
    assert (stored["provider_id"], stored["model"]) == ("alpha", "alpha-large")

    again = await client.post(f"/api/v1/sessions/{session}/turns", json={"content": "再问"})
    assert again.status_code == 200, again.text
    assert (gateway.requests[1]["provider_id"], gateway.requests[1]["model"]) == (
        "alpha",
        "alpha-large",
    )


async def test_turn_empty_model_falls_back_to_provider_default(
    client: httpx.AsyncClient, home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_providers(home)
    db = _db()
    session = _seed_session(db, workspace, provider_id="alpha", model="")
    gateway = RecordingGateway(["默认模型回复。"])
    _install_service(monkeypatch, SwarmService(AppPaths(str(home)), db=db, gateway=gateway))

    response = await client.post(f"/api/v1/sessions/{session}/turns", json={"content": "hi"})
    assert response.status_code == 200, response.text
    assert gateway.requests[0]["provider_id"] == "alpha"
    assert gateway.requests[0]["model"] == "alpha-default"


async def test_turn_invalid_override_returns_400_before_writing_turn(
    client: httpx.AsyncClient, home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_providers(home)
    db = _db()
    session = _seed_session(db, workspace, provider_id="alpha", model="alpha-large")
    gateway = RecordingGateway(["不该被调用。"])
    _install_service(monkeypatch, SwarmService(AppPaths(str(home)), db=db, gateway=gateway))

    response = await client.post(
        f"/api/v1/sessions/{session}/turns",
        json={"content": "hi", "provider_id": "ghost"},
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "PROVIDER_NOT_FOUND"
    assert db.list_turns(session) == []
    assert gateway.requests == []


# ---------------------------------------------------------------------------
# 4. runtime 真正使用会话选择
# ---------------------------------------------------------------------------


def _spec(session_id: str, workspace: Path, **overrides: Any) -> WorkerTaskSpec:
    values: dict[str, Any] = {
        "session_id": session_id,
        "run_id": "run-1",
        "card_id": "card-1",
        "role": "backend",
        "goal": "验证会话模型选择",
        "system_context": "你是后端工程师。",
        "working_directory": str(workspace),
        "provider_id": "",
        "model": "",
        "worker_id": "wk_route",
    }
    values.update(overrides)
    return WorkerTaskSpec(**values)


def test_runtime_fills_provider_and_model_from_session(
    home: Path, workspace: Path
) -> None:
    _write_providers(home)
    db = _db()
    session = _seed_session(db, workspace, provider_id="alpha", model="")
    gateway = RecordingGateway(["runtime 回复。"])
    runtime = LocalAgentRuntime(gateway, db=db)

    result = asyncio.run(runtime.run(_spec(session, workspace)))

    assert result.status == "succeeded"
    assert gateway.requests[0]["provider_id"] == "alpha"
    assert gateway.requests[0]["model"] == "alpha-default"


def test_runtime_spec_route_wins_over_session(home: Path, workspace: Path) -> None:
    _write_providers(home)
    db = _db()
    session = _seed_session(db, workspace, provider_id="alpha", model="alpha-large")
    gateway = RecordingGateway(["run 覆盖回复。"])
    runtime = LocalAgentRuntime(gateway, db=db)

    result = asyncio.run(
        runtime.run(_spec(session, workspace, provider_id="beta", model="beta-large"))
    )

    assert result.status == "succeeded"
    assert (gateway.requests[0]["provider_id"], gateway.requests[0]["model"]) == (
        "beta",
        "beta-large",
    )


# ---------------------------------------------------------------------------
# 5. 协作总控按会话路由换 brain（不影响其它会话的单例）
# ---------------------------------------------------------------------------


def test_controller_loop_uses_route_specific_brain() -> None:
    from koven.runtime.controller_loop import ControllerLoop

    default_brain = object()
    created: list[tuple[str, str]] = []

    def factory(provider_id: str, model: str) -> object:
        created.append((provider_id, model))
        return object()

    loop = ControllerLoop(
        orchestrator=SimpleNamespace(),
        runtime=None,
        db=None,
        brain=default_brain,
        provider_id="alpha",
        model="alpha-default",
        brain_factory=factory,
        config=SimpleNamespace(),
    )

    assert loop._brain_for_route(("alpha", "alpha-default")) is default_brain
    assert loop._brain_for_route(None) is default_brain
    routed = loop._brain_for_route(("beta", "beta-large"))
    assert routed is not default_brain
    assert created == [("beta", "beta-large")]

