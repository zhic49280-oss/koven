"""``model.reasoning_effort`` 与 ``gateway.host/port`` 的真实接线。

覆盖点：

1. **三档映射表**：Anthropic ``thinking.budget_tokens`` = low 1024 / medium 4096 /
   high 16384，且 ``max_tokens`` 必须严格大于预算；OpenAI 系只在「端点类型 +
   推理模型族」都对得上时才发顶层 ``reasoning_effort``；
2. **不支持时忽略**：Gemini / 本机 CLI / 第三方 OpenAI 兼容端点一律不发，
   并在 done chunk 的 meta 里带可读 ``ignored_reason``——绝不假装生效；
3. **优先级**：角色档案 > ``config.yaml model.reasoning_effort`` > 不传
   （不注入 medium 默认档位），从编排器真派发一路走到 WorkerTaskSpec 与网关入参；
4. **serve 监听值**：``--host/--port`` 省略时取 ``config.yaml gateway.*``，
   显式参数优先，``status`` / ``doctor`` 与 ``serve`` 共用同一个解析函数。

网络全部用 ``httpx.MockTransport`` 模拟 SSE；数据根全部落在 ``tmp_path``。
"""

from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path
from typing import Any

import httpx
import pytest

from koven import cli
from koven.core.db import SwarmDB
from koven.providers.adapters.gemini_adapter import GeminiAdapter
from koven.providers.gateway import LLMGateway
from koven.providers.reasoning import (
    THINKING_BUDGETS,
    plan_reasoning,
    normalize_reasoning_effort,
)
from koven.providers.types import NormalizedChunk, ProviderConfig, TokenUsage
from koven.roles.profiles import profile_reasoning_effort
from koven.runtime.interfaces import WorkerResult, WorkerTaskSpec
from koven.runtime.worker_loop import LocalWorkerLoop, WorkerBudget
from koven.storage.runtime_settings import model_reasoning_effort, resolve_reasoning_effort
from orchestrator_support import make_orchestrator, make_project_session, open_db

SESSION = "sess-wiring"


# ---------------------------------------------------------------------------
# 夹具：隔离家目录 + 假 SSE 客户端
# ---------------------------------------------------------------------------


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    return target


def write_config(home: Path, text: str) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(text, encoding="utf-8")
    return home / "config.yaml"


def _provider(kind: str, model: str, provider_id: str = "p1") -> ProviderConfig:
    return ProviderConfig.from_dict(
        {
            "id": provider_id,
            "type": kind,
            "base_url": "https://fake.local/v1",
            "default_model": model,
            "models": [model],
            "timeout_s": 5.0,
        }
    )


class _Recorder:
    def __init__(self, body: bytes = b"") -> None:
        self.requests: list[dict[str, Any]] = []
        self.body = body

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(
            {"url": str(request.url), "json": json.loads(request.content or b"{}")}
        )
        return httpx.Response(200, content=self.body)


def _client() -> tuple[httpx.AsyncClient, _Recorder]:
    recorder = _Recorder()
    return httpx.AsyncClient(transport=httpx.MockTransport(recorder)), recorder


async def _stream(gateway: LLMGateway, **kwargs: Any) -> list[NormalizedChunk]:
    chunks: list[NormalizedChunk] = []
    async for chunk in gateway.stream_chat(
        [{"role": "user", "content": "hi"}], None, session_id=SESSION, **kwargs
    ):
        chunks.append(chunk)
    return chunks


def _done_meta(chunks: list[NormalizedChunk]) -> dict[str, Any]:
    done = [chunk for chunk in chunks if chunk.kind == "done"]
    assert done, "必须有 done chunk"
    return dict(done[-1].meta.get("reasoning") or {})


# ---------------------------------------------------------------------------
# 1. 三档映射表
# ---------------------------------------------------------------------------


def test_anthropic_budget_table_and_max_tokens_rule() -> None:
    assert THINKING_BUDGETS == {"low": 1024, "medium": 4096, "high": 16384}
    for effort, budget in THINKING_BUDGETS.items():
        plan = plan_reasoning("anthropic", effort, model="claude-sonnet-4-5", max_tokens=4096)
        assert plan.applied is True
        assert (plan.field, plan.value) == ("thinking.budget_tokens", budget)
        # Anthropic 要求 max_tokens > budget_tokens。
        assert plan.max_tokens is not None and plan.max_tokens > budget
        assert plan.as_meta()["source"] == "low=1024/medium=4096/high=16384"


def test_anthropic_keeps_explicit_large_max_tokens() -> None:
    plan = plan_reasoning("anthropic", "low", max_tokens=32_000)
    assert plan.applied is True
    assert plan.max_tokens == 32_000  # 已经够大就不再抬高


def test_normalize_rejects_unknown_and_keeps_none() -> None:
    assert normalize_reasoning_effort(" HIGH ") == "high"
    assert normalize_reasoning_effort("") is None
    assert normalize_reasoning_effort(None) is None
    assert normalize_reasoning_effort("ultra") is None


# ---------------------------------------------------------------------------
# 2. 适配器真实请求体 + done meta
# ---------------------------------------------------------------------------


def test_openai_reasoning_model_receives_reasoning_effort() -> None:
    async def run() -> tuple[dict[str, Any], dict[str, Any]]:
        client, recorder = _client()
        gateway = LLMGateway([_provider("openai", "gpt-5.1")], http_client=client)
        chunks = await _stream(gateway, provider_id="p1", reasoning_effort="high")
        await gateway.aclose()
        return recorder.requests[0]["json"], _done_meta(chunks)

    payload, meta = asyncio.run(run())
    assert payload["reasoning_effort"] == "high"
    assert meta["applied"] is True and meta["field"] == "reasoning_effort"


def test_openai_non_reasoning_model_ignores_with_reason() -> None:
    async def run() -> tuple[dict[str, Any], dict[str, Any]]:
        client, recorder = _client()
        gateway = LLMGateway([_provider("openai", "gpt-4o")], http_client=client)
        chunks = await _stream(gateway, provider_id="p1", reasoning_effort="medium")
        await gateway.aclose()
        return recorder.requests[0]["json"], _done_meta(chunks)

    payload, meta = asyncio.run(run())
    assert "reasoning_effort" not in payload
    assert meta["applied"] is False
    assert meta["ignored_reason"] == "model_does_not_support_reasoning_effort"


def test_openai_compatible_endpoint_ignores_with_reason() -> None:
    async def run() -> tuple[dict[str, Any], dict[str, Any]]:
        client, recorder = _client()
        gateway = LLMGateway(
            [_provider("openai_compatible", "gpt-5.1")], http_client=client
        )
        chunks = await _stream(gateway, provider_id="p1", reasoning_effort="high")
        await gateway.aclose()
        return recorder.requests[0]["json"], _done_meta(chunks)

    payload, meta = asyncio.run(run())
    assert "reasoning_effort" not in payload
    assert meta["ignored_reason"] == "endpoint_does_not_accept_reasoning_effort"


def test_anthropic_request_body_has_thinking_budget() -> None:
    async def run() -> tuple[dict[str, Any], dict[str, Any]]:
        client, recorder = _client()
        gateway = LLMGateway([_provider("anthropic", "claude-sonnet-4-5")], http_client=client)
        chunks = await _stream(gateway, provider_id="p1", reasoning_effort="medium")
        await gateway.aclose()
        return recorder.requests[0]["json"], _done_meta(chunks)

    payload, meta = asyncio.run(run())
    assert payload["thinking"] == {"type": "enabled", "budget_tokens": 4096}
    assert payload["max_tokens"] > 4096
    assert meta["field"] == "thinking.budget_tokens" and meta["value"] == 4096


def test_gemini_explicitly_ignores_reasoning_effort() -> None:
    async def run() -> tuple[dict[str, Any], dict[str, Any]]:
        client, recorder = _client()
        gateway = LLMGateway([_provider("gemini", "gemini-2.5-pro")], http_client=client)
        chunks = await _stream(gateway, provider_id="p1", reasoning_effort="low")
        await gateway.aclose()
        return recorder.requests[0]["json"], _done_meta(chunks)

    payload, meta = asyncio.run(run())
    assert "thinking" not in payload and "reasoning_effort" not in payload
    assert meta["applied"] is False
    assert meta["ignored_reason"] == "protocol_does_not_support_reasoning_effort"


def test_no_effort_sends_nothing_and_reports_not_set() -> None:
    async def run() -> tuple[dict[str, Any], dict[str, Any]]:
        client, recorder = _client()
        gateway = LLMGateway([_provider("openai", "gpt-5.1")], http_client=client)
        chunks = await _stream(gateway, provider_id="p1")
        await gateway.aclose()
        return recorder.requests[0]["json"], _done_meta(chunks)

    payload, meta = asyncio.run(run())
    assert "reasoning_effort" not in payload
    assert meta["applied"] is False
    assert meta["ignored_reason"] == "reasoning_effort_not_set"


def test_gemini_adapter_module_ignores_without_network() -> None:
    """适配器单独调用时也必须显式忽略（不是靠网关兜底）。"""

    async def run() -> dict[str, Any]:
        client, recorder = _client()
        adapter = GeminiAdapter(client)
        chunks = [
            chunk
            async for chunk in adapter.stream_chat(
                [{"role": "user", "content": "hi"}],
                None,
                {"model": "gemini-2.5-pro", "reasoning_effort": "high", "api_key": "k"},
            )
        ]
        await client.aclose()
        assert "thinkingConfig" not in json.dumps(recorder.requests[0]["json"])
        return _done_meta(chunks)

    meta = asyncio.run(run())
    assert meta["ignored_reason"] == "protocol_does_not_support_reasoning_effort"


# ---------------------------------------------------------------------------
# 3. 优先级：角色档案 > config.yaml > 不传
# ---------------------------------------------------------------------------


def test_priority_table() -> None:
    assert resolve_reasoning_effort("high", "low") == ("high", "role_profile")
    assert resolve_reasoning_effort(None, "low") == ("low", "config")
    assert resolve_reasoning_effort("", None) == (None, "unset")
    # 非法值不算数，也不能把另一侧的好值吞掉。
    assert resolve_reasoning_effort("ultra", "medium") == ("medium", "config")
    assert resolve_reasoning_effort("ultra", "bogus") == (None, "unset")


def test_config_effort_reads_only_explicit_key(home: Path) -> None:
    assert model_reasoning_effort(home) is None  # 文件不存在 → 不传

    write_config(home, "model:\n  provider: xiaomi\n")
    assert model_reasoning_effort(home) is None  # 没写这个键 → 不传（不是 medium）

    write_config(home, "model:\n  reasoning_effort: high\n")
    assert model_reasoning_effort(home) == "high"

    write_config(home, "model:\n  reasoning_effort: ultra\n")
    assert model_reasoning_effort(home) is None


def test_profile_effort_user_override_wins_over_factory_default(home: Path) -> None:
    assert profile_reasoning_effort("backend", home) == "medium"  # 出厂默认
    config_dir = home / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "role_profiles.json").write_text(
        json.dumps({"version": 1, "profiles": {"backend": {"model": "gpt-5", "reasoning_effort": "high"}}}),
        encoding="utf-8",
    )
    assert profile_reasoning_effort("backend", home) == "high"
    # 只改 model 时不能把出厂档位冲成 RoleProfile 的字段默认值。
    (config_dir / "role_profiles.json").write_text(
        json.dumps({"version": 1, "profiles": {"architect": {"model": "claude-opus-4-1"}}}),
        encoding="utf-8",
    )
    assert profile_reasoning_effort("architect", home) == "high"


class _CaptureRuntime:
    """只记录 WorkerTaskSpec 的运行时替身。"""

    def __init__(self) -> None:
        self.specs: list[Any] = []

    async def run(self, spec: Any) -> WorkerResult:
        self.specs.append(spec)
        return WorkerResult(status="succeeded", turns=1, tokens=1, output="ok")


async def _dispatch_with_effort(
    tmp_path: Path,
    *,
    config_text: str,
    profiles: dict[str, Any] | None = None,
) -> tuple[list[Any], list[tuple[str, dict[str, Any]]]]:
    home = tmp_path / "home"
    write_config(home, config_text)
    if profiles is not None:
        (home / "config").mkdir(parents=True, exist_ok=True)
        (home / "config" / "role_profiles.json").write_text(
            json.dumps({"version": 1, "profiles": profiles}), encoding="utf-8"
        )
    db: SwarmDB = open_db(tmp_path / "data")
    try:
        ctx = make_project_session(db, tmp_path / "repo")
        events: list[tuple[str, dict[str, Any]]] = []
        runtime = _CaptureRuntime()
        orch = make_orchestrator(
            db,
            runtime,
            home=home,
            repo_root=str(tmp_path / "repo"),
            event_sink=lambda name, payload: events.append((name, dict(payload))),
        )
        created = orch.init_run(
            {"session_id": str(ctx["session"]["id"]), "title": "t", "goal": "g", "mode": "collab"}
        )
        run = created["run"]
        db.create_card(
            session_id=str(ctx["session"]["id"]),
            run_id=run["id"],
            role="backend",
            title="BE",
            goal="BE",
            wave=1,
        )
        orch.dispatch_wave({"run_id": run["id"], "wave": 1})
        await orch.wait_wave(run["id"], 1)
        return runtime.specs, events
    finally:
        db.close()


async def test_orchestrator_passes_role_profile_effort_into_spec(tmp_path: Path) -> None:
    specs, events = await _dispatch_with_effort(
        tmp_path,
        config_text="model:\n  reasoning_effort: low\n",
        profiles={"backend": {"model": "gpt-5", "reasoning_effort": "high"}},
    )
    assert specs, "必须真的派发出一个 WorkerTaskSpec"
    assert specs[0].reasoning_effort == "high"
    started = [payload for name, payload in events if name == "worker.started"]
    assert started and started[0]["reasoning_effort_source"] == "role_profile"
    assert started[0]["reasoning_effort"] == "high"


async def test_orchestrator_falls_back_to_config_when_profile_unset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "koven.core.orchestrator.profile_reasoning_effort", lambda role, paths=None: None
    )
    specs, events = await _dispatch_with_effort(
        tmp_path, config_text="model:\n  reasoning_effort: low\n"
    )
    assert specs[0].reasoning_effort == "low"
    started = [payload for name, payload in events if name == "worker.started"]
    assert started[0]["reasoning_effort_source"] == "config"


async def test_worker_loop_forwards_spec_effort_to_gateway(tmp_path: Path) -> None:
    class _CaptureGateway:
        def __init__(self) -> None:
            self.kwargs: list[dict[str, Any]] = []

        async def stream_chat(self, messages, tools=None, **kwargs):  # noqa: ARG002
            self.kwargs.append(dict(kwargs))
            yield NormalizedChunk(kind="text", text="ok")
            yield NormalizedChunk(kind="usage", usage=TokenUsage(prompt_tokens=1, completion_tokens=1))
            yield NormalizedChunk(kind="done", finish_reason="stop")

    gateway = _CaptureGateway()
    spec = WorkerTaskSpec(
        session_id=SESSION,
        run_id="run-wiring",
        card_id="card-wiring",
        role="backend",
        goal="verify effort plumbing",
        system_context="system",
        working_directory=str(tmp_path / "repo"),
        reasoning_effort="high",
        max_turns=1,
    )
    loop = LocalWorkerLoop(
        spec,
        gateway,
        worker_id="wk_wiring",
        budget=WorkerBudget(max_turns=1, timeout_seconds=10, context_window=100_000),
    )
    result = await loop.run()
    assert result.status == "succeeded"
    assert gateway.kwargs and gateway.kwargs[0]["reasoning_effort"] == "high"


async def test_chat_brain_forwards_config_effort_to_gateway() -> None:
    """聊天（非角色档案路径）从 config.yaml 取值，验证 config 层不是死代码。"""

    class _CaptureGateway:
        def __init__(self) -> None:
            self.kwargs: list[dict[str, Any]] = []

        async def stream_chat(self, messages, tools=None, **kwargs):  # noqa: ARG002
            self.kwargs.append(dict(kwargs))
            yield NormalizedChunk(kind="text", text="ok")
            yield NormalizedChunk(kind="done", finish_reason="stop")

    from koven.api.swarm_service import ChatBrain

    gateway = _CaptureGateway()
    brain = ChatBrain(gateway, provider_id="p1", model="gpt-5.1", reasoning_effort="medium")
    chunks = [chunk async for chunk in brain.stream([{"role": "user", "content": "hi"}], [])]
    assert chunks
    assert gateway.kwargs and gateway.kwargs[0]["reasoning_effort"] == "medium"


# ---------------------------------------------------------------------------
# 4. gateway.host / gateway.port：serve / status / doctor 同源
# ---------------------------------------------------------------------------


def test_endpoint_precedence_cli_config_default(home: Path) -> None:
    # 没有 config.yaml：全默认。
    assert cli.resolve_gateway_endpoint(home) == ("127.0.0.1", 8765, "default")

    write_config(home, "gateway:\n  host: 0.0.0.0\n  port: 9001\n")
    assert cli.resolve_gateway_endpoint(home) == ("0.0.0.0", 9001, "config")
    # 显式参数优先（host 用 cli、port 用 config → 最弱来源 config）。
    assert cli.resolve_gateway_endpoint(home, host="127.0.0.1") == (
        "127.0.0.1",
        9001,
        "config",
    )
    assert cli.resolve_gateway_endpoint(home, host="127.0.0.1", port=9100) == (
        "127.0.0.1",
        9100,
        "cli",
    )
    # 显式 0 = 内核分配，不能被 config 覆盖。
    assert cli.resolve_gateway_endpoint(home, port=0)[1] == 0


def test_serve_uses_config_when_flags_omitted(home: Path) -> None:
    write_config(home, "gateway:\n  host: 127.0.0.1\n  port: 9123\n")
    args = cli.build_parser().parse_args(["serve"])

    assert cli._validate_serve(args, home)[:2] == ("127.0.0.1", 9123)
    assert cli._resolve_serve_target(args, home) == ("127.0.0.1", 9123, "config")

    explicit = cli.build_parser().parse_args(["serve", "--host", "127.0.0.1", "--port", "0"])
    assert cli._validate_serve(explicit, home)[:2] == ("127.0.0.1", 0)
    assert cli._resolve_serve_target(explicit, home)[2] == "cli"


def test_serve_without_home_keeps_old_defaults() -> None:
    """``_validate_serve(args)`` 旧调用形态仍可用，且绝不读真实家目录。"""

    args = cli.build_parser().parse_args(["serve"])
    assert cli._validate_serve(args)[:2] == ("127.0.0.1", 0)
    assert cli._resolve_serve_target(args)[2] == "default"


def test_status_reports_same_resolved_endpoint(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_config(home, "gateway:\n  host: 127.0.0.1\n  port: 9210\n")

    code = cli.main(["status", "--json"])

    payload = json.loads(capsys.readouterr().out)
    assert code == 0 and payload["running"] is False
    expected_host, expected_port, expected_source = cli.resolve_gateway_endpoint(home)
    assert (payload["expected_host"], payload["expected_port"]) == (expected_host, expected_port)
    assert payload["endpoint_source"] == expected_source == "config"
    assert payload["port"] is None  # 未运行时不冒充「正在监听」


def _free_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])
    finally:
        probe.close()


def test_doctor_port_check_uses_same_resolver(home: Path) -> None:
    port = _free_port()
    write_config(home, f"gateway:\n  host: 127.0.0.1\n  port: {port}\n")

    ok, detail = cli._check_port(home)

    assert ok is True
    assert f"127.0.0.1:{port}" in detail
    assert "source=config" in detail
