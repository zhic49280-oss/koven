"""P5-02：对话/推进 API 与组合根（``SwarmService``）的行为测试。

覆盖（全部真 ``SwarmDB`` + 真 ``ControllerLoop`` + 真编排器，只把模型换成脚本网关）：

1. 发消息 → user turn + architect turn 双落库，响应 ``ok=true``；
2. 脚本网关先给 ``koven_init_run`` 工具调用 → 真建 Run，且**默认值注入**把
   ``repo_path`` 指向会话 worktree、``dod_commands`` 落到 Run 上；
3. 空消息 → 422 ``EMPTY_TURN``；未知会话 → 404；无 Provider → 409 ``PROVIDER_MISSING``
   （绝不伪造成功）；
4. ``/advance`` 机械收口：把无剩余卡的 Run 置 ``completed`` 并返回卡片真实状态；
5. ``GatewayBrain`` 把 OpenAI 风格增量拼成完整工具调用；``_tool_schemas`` 产出
   合法 JSON Schema（``CONTROLLER_TOOLS`` 里那份占位 schema 不能直接喂模型）。
"""

from __future__ import annotations

import copy
import os
import shutil
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any, Mapping, Sequence

import httpx
import pytest

from koven.api.app import create_app
from koven.api.swarm_service import GatewayBrain, SwarmService, _tool_schemas
from koven.core.db import SwarmDB
from koven.providers.types import NormalizedChunk, TokenUsage
from koven.runtime import handshake
from koven.runtime.controller_loop import CONTROLLER_TOOLS
from koven.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp"
FIXTURE_HOME = TMP_ROOT / "turns-home"

TOKEN = "p502" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _rmtree(path: Path) -> None:
    def _onerror(func, target, _exc):  # noqa: ANN001 - shutil 回调签名
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


class ScriptedGateway:
    """脚本化网关：每次调用消费一个 ``steps`` 元素（text / tool_calls / usage）。"""

    def __init__(self, steps: Sequence[Mapping[str, Any]]) -> None:
        self.steps = [dict(step) for step in steps]
        self.requests: list[dict[str, Any]] = []
        self.closed = False

    def provider(self, provider_id: str = "") -> Any:  # pragma: no cover - 协议占位
        from types import SimpleNamespace

        return SimpleNamespace(id=provider_id or "fake", type="openai")

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[NormalizedChunk]:
        self.requests.append(
            {
                "messages": copy.deepcopy([dict(m) for m in messages]),
                "reasoning_effort": kwargs.get("reasoning_effort"),
            }
        )
        step = self.steps.pop(0) if self.steps else {"text": "（脚本耗尽）"}
        for offset, call in enumerate(step.get("tool_calls") or []):
            yield NormalizedChunk(
                kind="tool_call_delta",
                tool_call_index=int(call.get("index", offset)),
                tool_call_id=str(call.get("id") or f"call_{offset}"),
                tool_call_name=str(call.get("name") or ""),
                arguments_delta=str(call.get("arguments") or "{}"),
            )
        if step.get("text"):
            yield NormalizedChunk(kind="text", text=str(step["text"]))
        yield NormalizedChunk(kind="usage", usage=TokenUsage(prompt_tokens=10, completion_tokens=5))
        yield NormalizedChunk(kind="done", finish_reason="stop")

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    _rmtree(FIXTURE_HOME)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    _rmtree(FIXTURE_HOME)


@pytest.fixture()
def workspace(home: Path) -> Path:
    root = home / f"ws-{uuid.uuid4().hex[:6]}"
    root.mkdir(parents=True, exist_ok=True)
    (root / "greet.py").write_text('def greet():\n    return "hello"\n', encoding="utf-8")
    return root


def _seed(home: Path, workspace: Path) -> tuple[SwarmDB, str, str]:
    db = SwarmDB(AppPaths(str(home)).db_path)
    project = db.create_project(
        name="turns",
        root_path=str(workspace),
        vcs_type="plain",
        default_dod_commands=["python -m pytest -q"],
    )
    session = db.create_session(
        project_id=str(project["id"]),
        title="p5-02",
        workspace_mode="plain",
        worktree_path=str(workspace),
        base_branch="main",
    )
    return db, str(project["id"]), str(session["id"])


def _install(monkeypatch: pytest.MonkeyPatch, service: SwarmService) -> None:
    monkeypatch.setattr(SwarmService, "_instance", service)


@pytest.fixture()
async def client(home: Path):
    handshake.set_handshake_token(TOKEN)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://sidecar.test", headers=AUTH, timeout=60.0
    ) as http_client:
        yield http_client
    handshake.clear_handshake_token()
    SwarmService.reset_instance()


# ---------------------------------------------------------------------------
# 1. 只回文本：两轮 turn 真实落库
# ---------------------------------------------------------------------------


async def test_create_turn_persists_user_and_architect_turns(
    client: httpx.AsyncClient, home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, _project, session = _seed(home, workspace)
    gateway = ScriptedGateway([{"text": "已了解目标，先不改代码。"}])
    service = SwarmService(AppPaths(str(home)), db=db, gateway=gateway)
    _install(monkeypatch, service)

    response = await client.post(
        f"/api/v1/sessions/{session}/turns",
        json={"content": "把 greet 改成 hello world", "attachments": []},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True and body["blocked"] is False
    assert body["rounds"] == 1
    assert body["final_text"] == "已了解目标，先不改代码。"

    turns = db.list_turns(session)
    assert [turn["role"] for turn in turns] == ["user", "architect"]
    assert turns[0]["content"] == "把 greet 改成 hello world"
    assert turns[1]["content"] == "已了解目标，先不改代码。"
    assert body["user_turn_id"] == turns[0]["id"]
    assert gateway.closed is False


async def test_chat_turn_persists_ordered_segments(
    client: httpx.AsyncClient, home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """chat 写回必须带上 harness 产出的有序片段，而不只是拼接后的正文。"""

    db, _project, session = _seed(home, workspace)
    service = SwarmService(
        AppPaths(str(home)), db=db, gateway=ScriptedGateway([{"text": "先看结论。"}])
    )
    _install(monkeypatch, service)

    response = await client.post(
        f"/api/v1/sessions/{session}/turns",
        json={"content": "列一下待办"},
    )

    assert response.status_code == 200, response.text
    turns = db.list_turns(session)
    assert [turn["role"] for turn in turns] == ["user", "architect"]
    assert turns[1]["segments"] == [{"kind": "text", "text": "先看结论。"}]


async def test_segments_write_failure_falls_back_to_legacy_format(
    client: httpx.AsyncClient,
    home: Path,
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """片段列写失败（如旧库未迁移）只记 warning，聊天本身仍然成功。"""

    db, _project, session = _seed(home, workspace)
    original = db.add_chat_turn

    def _fail_on_segments(**kwargs: Any) -> dict[str, Any]:
        if "segments" in kwargs:
            raise RuntimeError("segments_json 不存在")
        return original(**kwargs)

    monkeypatch.setattr(db, "add_chat_turn", _fail_on_segments)
    service = SwarmService(
        AppPaths(str(home)), db=db, gateway=ScriptedGateway([{"text": "照常回复。"}])
    )
    _install(monkeypatch, service)

    with caplog.at_level("WARNING", logger="koven.api.swarm_service"):
        response = await client.post(
            f"/api/v1/sessions/{session}/turns", json={"content": "你好"}
        )

    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    turns = db.list_turns(session)
    assert [turn["role"] for turn in turns] == ["user", "architect"]
    assert turns[1]["segments"] == []  # 回退旧格式
    assert any("segments_json" in record.message for record in caplog.records)


async def test_turn_attachment_refs_persist_without_base64(
    client: httpx.AsyncClient, home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, _project, session = _seed(home, workspace)
    service = SwarmService(AppPaths(str(home)), db=db, gateway=ScriptedGateway([{"text": "收到截图。"}]))
    _install(monkeypatch, service)

    response = await client.post(
        f"/api/v1/sessions/{session}/turns",
        json={"content": "看这张图", "attachments": [{"id": "att_1", "mime": "image/png"}]},
    )

    assert response.status_code == 200, response.text
    turns = db.list_turns(session)
    assert turns[0]["attachments"] == [{"id": "att_1", "mime": "image/png"}]
    assert all("data:" not in turn["content"] for turn in turns)


# ---------------------------------------------------------------------------
# 2. 真工具调用：建 Run + 默认值注入
# ---------------------------------------------------------------------------


async def test_controller_tool_call_creates_run_with_defaults(
    client: httpx.AsyncClient, home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, _project, session = _seed(home, workspace)
    gateway = ScriptedGateway(
        [
            {
                "tool_calls": [
                    {
                        "id": "call_init",
                        "name": "koven_init_run",
                        "arguments": '{"goal": "把 greet 改成 hello world", "title": "greet"}',
                    }
                ]
            },
            {"text": "已建 Run，等待子成员执行。"},
        ]
    )
    service = SwarmService(AppPaths(str(home)), db=db, gateway=gateway)
    _install(monkeypatch, service)

    response = await client.post(
        f"/api/v1/sessions/{session}/turns",
        json={"content": "把 greet 改成 hello world，并补一个测试"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["run_id"], body
    assert [call["name"] for call in body["tool_calls"]] == ["koven_init_run"]
    assert body["tool_calls"][0]["ok"] is True

    run = db.get_run(session, body["run_id"])
    assert run is not None
    assert run["mode"] == "collab"
    assert run["repo_path"] == str(workspace)
    assert run["dod_commands"] == ["python -m pytest -q"]
    assert run["phase"] == "planning"  # 派发前仍为 planning；dispatch_wave 才转 running
    # 模型没传 tool schema 占位 → 适配层必须换成真 JSON Schema
    assert gateway.requests and gateway.requests[0]


async def test_lock_contract_without_ownership_gets_default_boundary(
    client: httpx.AsyncClient, home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, _project, session = _seed(home, workspace)
    gateway = ScriptedGateway(
        [
            {
                "tool_calls": [
                    {
                        "id": "call_init",
                        "name": "koven_init_run",
                        "arguments": '{"goal": "改 greet", "title": "greet"}',
                    }
                ]
            },
            {"text": "Run 已建，下一轮锁契约。"},
        ]
    )
    service = SwarmService(AppPaths(str(home)), db=db, gateway=gateway)
    _install(monkeypatch, service)

    first = await client.post(f"/api/v1/sessions/{session}/turns", json={"content": "开始"})
    assert first.status_code == 200, first.text
    run_id = first.json()["run_id"]
    assert run_id

    # 第二轮：模型给出没有 ownership 的卡片 → 组合根只补缺失字段
    gateway.steps = [
        {
            "tool_calls": [
                {
                    "id": "call_lock",
                    "name": "koven_lock_contract",
                    "arguments": (
                        '{"run_id": "%s", "contract_md": "## Contract - 只改 greet.py",'
                        ' "cards": [{"role": "backend", "title": "改 greet",'
                        ' "goal": "把返回值改成 hello world"}]}'
                    )
                    % run_id,
                }
            ]
        },
        {"text": "契约已锁定。"},
    ]
    second = await client.post(f"/api/v1/sessions/{session}/turns", json={"content": "锁契约"})
    assert second.status_code == 200, second.text
    assert second.json()["tool_calls"] == [{"name": "koven_lock_contract", "ok": True}]

    cards = db.list_cards(session, run_id=run_id)
    assert len(cards) == 1
    assert cards[0]["ownership"] == ["**"]
    assert cards[0]["role"] == "backend"


# ---------------------------------------------------------------------------
# 3. 失败路径必须结构化，不伪造成功
# ---------------------------------------------------------------------------


async def test_empty_message_rejected(client: httpx.AsyncClient, home: Path, workspace: Path) -> None:
    db, _project, session = _seed(home, workspace)
    SwarmService._instance = SwarmService(AppPaths(str(home)), db=db, gateway=ScriptedGateway([]))

    response = await client.post(f"/api/v1/sessions/{session}/turns", json={"content": "   "})

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "EMPTY_TURN"


async def test_unknown_session_is_404(client: httpx.AsyncClient, home: Path) -> None:
    SwarmService._instance = SwarmService(
        AppPaths(str(home)), db=SwarmDB(AppPaths(str(home)).db_path), gateway=ScriptedGateway([])
    )
    response = await client.post("/api/v1/sessions/sess_missing/turns", json={"content": "hi"})
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "SESSION_NOT_FOUND"


async def test_missing_provider_is_409_not_fake_success(
    client: httpx.AsyncClient, home: Path, workspace: Path
) -> None:
    db, _project, session = _seed(home, workspace)
    # gateway=None：服务必须去 ProviderStore 取配置，取不到就 409
    SwarmService._instance = SwarmService(AppPaths(str(home)), db=db)

    response = await client.post(f"/api/v1/sessions/{session}/turns", json={"content": "hi"})

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "PROVIDER_MISSING"
    assert db.list_turns(session) == []


# ---------------------------------------------------------------------------
# 4. 机械推进
# ---------------------------------------------------------------------------


async def test_advance_completes_run(
    client: httpx.AsyncClient, home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, _project, session = _seed(home, workspace)
    SwarmService._instance = SwarmService(AppPaths(str(home)), db=db, gateway=ScriptedGateway([]))
    run = db.create_run(session_id=session, title="t", goal="g", mode="batch", phase="running")
    card = db.create_card(
        session_id=session,
        run_id=str(run["id"]),
        role="backend",
        title="done card",
        goal="g",
        status="done",
    )

    response = await client.post(f"/api/v1/sessions/{session}/runs/{run['id']}/advance")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["phase"] == "completed"
    assert body["cards"] == [
        {"id": card["id"], "role": "backend", "status": "done", "title": "done card"}
    ]


async def test_interrupt_marks_run_and_open_cards(
    client: httpx.AsyncClient, home: Path, workspace: Path
) -> None:
    """用户点「停止」：run 与未收口的卡都要变 interrupted，已完成的卡不动。"""

    db, _project, session = _seed(home, workspace)
    SwarmService._instance = SwarmService(AppPaths(str(home)), db=db, gateway=ScriptedGateway([]))
    run = db.create_run(session_id=session, title="t", goal="g", mode="collab", phase="running")
    open_card = db.create_card(
        session_id=session, run_id=str(run["id"]), role="backend", title="working", goal="g", status="develop"
    )
    done_card = db.create_card(
        session_id=session, run_id=str(run["id"]), role="frontend", title="finished", goal="g", status="done"
    )

    response = await client.post(f"/api/v1/sessions/{session}/runs/{run['id']}/interrupt")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["phase"] == "interrupted"
    assert body["stopped_cards"] == [open_card["id"]]
    assert db.get_run(session, str(run["id"]))["phase"] == "interrupted"
    cards = {card["id"]: card["status"] for card in db.list_cards(session, run_id=str(run["id"]))}
    assert cards[open_card["id"]] == "interrupted"
    assert cards[done_card["id"]] == "done"


async def test_interrupt_unknown_run_is_404(client: httpx.AsyncClient, home: Path, workspace: Path) -> None:
    db, _project, session = _seed(home, workspace)
    SwarmService._instance = SwarmService(AppPaths(str(home)), db=db, gateway=ScriptedGateway([]))

    response = await client.post(f"/api/v1/sessions/{session}/runs/run-nope/interrupt")

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "RUN_NOT_FOUND"


# ---------------------------------------------------------------------------
# 5. 适配层单元
# ---------------------------------------------------------------------------


async def test_gateway_brain_merges_tool_call_deltas() -> None:
    gateway = ScriptedGateway(
        [
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call_a",
                        "name": "koven_dispatch_wave",
                        "arguments": '{"run_id": "run_1"}',
                    }
                ]
            }
        ]
    )
    brain = GatewayBrain(gateway)  # type: ignore[arg-type]
    chunks = [chunk async for chunk in brain.stream(session_id="s1", messages=[], tools=[])]
    tool_chunks = [chunk for chunk in chunks if chunk.tool_name]
    assert [(c.tool_name, dict(c.tool_args)) for c in tool_chunks] == [
        ("koven_dispatch_wave", {"run_id": "run_1"})
    ]
    assert brain.calls == 1


def test_tool_schemas_are_real_json_schema() -> None:
    schemas = _tool_schemas(list(CONTROLLER_TOOLS))
    assert len(schemas) == len(CONTROLLER_TOOLS)
    for item in schemas:
        assert item["type"] == "function"
        function = item["function"]
        assert function["name"]
        assert function["parameters"]["type"] == "object"
        assert "properties" in function["parameters"]
    init = next(item for item in schemas if item["function"]["name"] == "koven_init_run")
    assert "goal" in init["function"]["parameters"]["required"]


async def test_cancel_chat_turn_returns_false_when_idle_and_cancels_active_turn(
    client: httpx.AsyncClient, home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    db, _project, session = _seed(home, workspace)

    class SlowGateway(ScriptedGateway):
        def __init__(self) -> None:
            super().__init__([])
            self.started = asyncio.Event()

        async def stream_chat(self, messages: Any, tools: Any = None, **kwargs: Any):  # type: ignore[override]
            self.started.set()
            yield NormalizedChunk(kind="text", text="partial ")
            await asyncio.sleep(30)
            yield NormalizedChunk(kind="done", finish_reason="stop")

    gateway = SlowGateway()
    service = SwarmService(AppPaths(str(home)), db=db, gateway=gateway)
    _install(monkeypatch, service)

    idle = await client.post(f"/api/v1/sessions/{session}/cancel")
    assert idle.status_code == 200, idle.text
    assert idle.json() == {"ok": True, "cancelled": False}

    turn_task = asyncio.create_task(
        client.post(f"/api/v1/sessions/{session}/turns", json={"content": "慢回复测试"})
    )
    await asyncio.wait_for(gateway.started.wait(), timeout=5.0)
    cancelled = await client.post(f"/api/v1/sessions/{session}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json() == {"ok": True, "cancelled": True}

    resp = await asyncio.wait_for(turn_task, timeout=5.0)
    assert resp.status_code == 200, resp.text
    assert resp.json()["reason"] == "cancelled"

    missing = await client.post("/api/v1/sessions/sess-nope/cancel")
    assert missing.status_code == 404


async def test_turn_forwards_reasoning_effort_and_rejects_invalid(
    client: httpx.AsyncClient, home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, _project, session = _seed(home, workspace)
    gateway = ScriptedGateway([{"text": "done"}])
    service = SwarmService(AppPaths(str(home)), db=db, gateway=gateway)
    _install(monkeypatch, service)

    ok_resp = await client.post(
        f"/api/v1/sessions/{session}/turns",
        json={"content": "检查推理档位", "reasoning_effort": "high"},
    )
    assert ok_resp.status_code == 200, ok_resp.text
    assert gateway.requests
    assert gateway.requests[0]["reasoning_effort"] == "high"

    bad_resp = await client.post(
        f"/api/v1/sessions/{session}/turns",
        json={"content": "非法档位", "reasoning_effort": "extreme"},
    )
    assert bad_resp.status_code == 422
