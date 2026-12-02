"""P0-05 核心基线单测：guards / skill_loader / roles.registry + FakeAgentRuntime 契约。

这些断言全部从已迁移的 ``dev_swarm`` 代码真实行为出发，不 mock 被测函数，
不使用任何“跳过 / 预期失败”标记。三块覆盖：

1. ``core.guards``：6 类危险命令命中、9 条安全命令零误报、模式数固定为 6。
2. ``core.skill_loader``：7 角色 × 阶段/UI 模式技能路由、``resolve_max_chars`` 的
   override > 注入 budget > 角色声明 > 默认 48000 逐级优先级、超预算裁剪不崩。
3. ``roles.registry``：7 角色齐备且 architect 为 #1、写禁止红线、toolset 求交只收窄。

另含交付物 1 的行为测试：``FakeAgentRuntime`` 对 01 §4.2 协议签名逐参数比对，
以及 ``MemoryVault`` 的 set/get/delete/mask。
"""

from __future__ import annotations

import inspect
from dataclasses import replace
from typing import Any

import pytest

from dev_swarm.core.guards import (
    DESTRUCTIVE_PATTERN_COUNT,
    check_cost_budget,
    check_rejection_limit,
    estimate_tokens_cost_usd,
    is_destructive_command,
)
from dev_swarm.core.skill_loader import (
    DEFAULT_MAX_CHARS,
    ROLE_SKILLS_DIR,
    build_worker_context,
    resolve_max_chars,
    select_skill_files,
)
from dev_swarm.roles.registry import (
    AUXILIARY_TASK_SPECS,
    BUILT_IN_ROLES,
    WRITE_FORBIDDEN_ROLE_IDS,
    get_role,
    list_roles_payload,
    role_toolsets,
)
from fakes import (
    AgentRuntime,
    FakeAgentRuntime,
    FakeChunk,
    MemoryVault,
    SteerPayload,
    WorkerTaskSpec,
    new_attachment,
)

# ---------------------------------------------------------------------------
# 1. guards
# ---------------------------------------------------------------------------

# 源仓 guards.py 实际存在的 6 条正则（不是泛泛的“危险命令”举例）：
#   强制推送/分支删除、git reset --hard、根/家目录 rm -rf、Windows 盘符 rd /s /q、
#   DROP/TRUNCATE DDL、磁盘格式化（mkfs / format X:）。
DESTRUCTIVE_COMMANDS = [
    "git push origin main --force",
    "git reset --hard HEAD~3",
    "rm -rf /",
    r"rd /s /q C:\ ",
    "psql -c 'DROP TABLE users;'",
    "mkfs.ext4 /dev/sda1",
]

SAFE_COMMANDS = [
    "pytest -q",
    "npm run build",
    "git status --short",
    "git diff HEAD~1 -- backend",
    "ls -la backend/tests",
    "rg -n 'restore' backend/dev_swarm",
    "python scripts/check_import_layers.py",
    "git push origin feature/p0-05",
    "rm -rf .tmp/pytest",
]


@pytest.mark.parametrize("command", DESTRUCTIVE_COMMANDS)
def test_each_destructive_pattern_blocks(command: str) -> None:
    ok, reason = is_destructive_command(command)
    assert ok is True, f"expected destructive detection for: {command}"
    assert reason.strip(), "blocked commands must carry a human-readable reason"


@pytest.mark.parametrize("command", SAFE_COMMANDS)
def test_safe_commands_have_zero_false_positives(command: str) -> None:
    assert is_destructive_command(command) == (False, "")


def test_destructive_pattern_count_is_exactly_six() -> None:
    assert DESTRUCTIVE_PATTERN_COUNT == 6
    assert len(DESTRUCTIVE_COMMANDS) == DESTRUCTIVE_PATTERN_COUNT
    # 空白命令永远放行（hook 不应对空 command 抛异常）
    assert is_destructive_command("") == (False, "")
    assert is_destructive_command("   ") == (False, "")
    # 正则大小写不敏感：同一意图的大写写法也必须拦截
    assert is_destructive_command("GIT RESET --HARD")[0] is True


def test_cost_and_rejection_breakers_use_strict_thresholds() -> None:
    assert estimate_tokens_cost_usd("claude-opus", 0, 0) == 0.0
    # 供应商直接回报的 cost 优先于价目表
    assert estimate_tokens_cost_usd("claude-opus", 5000, 2000, {"total_cost_usd": 0.08}) == 0.08
    over_ok, over_reason = check_cost_budget(0.08, 0.05)
    assert over_ok is True
    assert "reached cap" in over_reason
    assert check_cost_budget(0.04, 0.05)[0] is False
    # max_* <= 0 视为未启用熔断，永不误触发
    assert check_cost_budget(9.99, 0)[0] is False
    assert check_rejection_limit(2, 2)[0] is True
    assert check_rejection_limit(1, 2)[0] is False
    assert check_rejection_limit(99, 0)[0] is False


# ---------------------------------------------------------------------------
# 2. skill_loader
# ---------------------------------------------------------------------------

SHARED_REJECTION = ["shared/systematic-debugging.md", "shared/receiving-code-review.md"]
VERIFIER_FULL = ["verifier/verification-before-completion.md", "verifier/dogfood-qa.md"]

SKILL_ROUTING_CASES = [
    ("architect", "develop", "app", ["architect/writing-plans.md"]),
    ("architect", "rejection", "app", ["architect/writing-plans.md"]),
    ("researcher", "develop", "app", ["researcher/repo-recon.md"]),
    ("researcher", "debug", "app", ["researcher/repo-recon.md"]),
    ("frontend", "develop", "app", ["frontend/frontend-design.md"]),
    ("frontend", "develop", "prototype", ["frontend/claude-design.md"]),
    ("frontend", "rejection", "app", SHARED_REJECTION),
    ("backend", "develop", "app", ["backend/tdd.md"]),
    ("backend", "fix", "app", SHARED_REJECTION),
    ("security", "develop", "app", ["security/security-audit.md"]),
    ("docs", "develop", "app", ["docs/technical-docs.md"]),
    ("docs", "rejection", "app", ["shared/receiving-code-review.md", "docs/technical-docs.md"]),
    ("verifier", "develop", "app", VERIFIER_FULL),
    ("verifier", "ui", "cli", VERIFIER_FULL),
    ("verifier", "develop", "cli", ["verifier/verification-before-completion.md"]),
]


@pytest.mark.parametrize(("role", "stage", "ui_mode", "expected"), SKILL_ROUTING_CASES)
def test_stage_and_ui_mode_route_to_existing_skill_files(
    role: str, stage: str, ui_mode: str, expected: list[str]
) -> None:
    selected = select_skill_files(role, stage=stage, ui_mode=ui_mode)
    assert selected == expected
    # 路由结果必须真实存在于 role_skills/ 且非空，防止“路由到空气”
    for rel in selected:
        path = ROLE_SKILLS_DIR / rel
        assert path.is_file(), f"missing routed skill file: {rel}"
        assert path.read_text(encoding="utf-8").strip(), f"empty skill file: {rel}"


def test_every_role_has_at_least_one_routed_skill_and_never_global_skills() -> None:
    for role_id in BUILT_IN_ROLES:
        selected = select_skill_files(role_id)
        assert selected, f"{role_id} must route to at least one private skill"
        assert len(selected) <= 2, "worker may load at most 2 mutually exclusive skills"
        assert all("skills/" not in rel for rel in selected)


def test_unknown_role_is_rejected_by_routing_and_registry() -> None:
    with pytest.raises(ValueError):
        select_skill_files("wizard")
    with pytest.raises(ValueError):
        get_role("wizard")


class FixedBudget:
    """ContextBudget 测试实现：记录调用并按配置返回字符上限。"""

    def __init__(self, value: Any, *, raises: bool = False) -> None:
        self.value = value
        self.raises = raises
        self.calls: list[str] = []

    def max_chars(self, role_id: str) -> int:
        self.calls.append(role_id)
        if self.raises:
            raise ValueError("budget backend unavailable")
        return int(self.value)


def test_resolve_max_chars_override_beats_budget_and_role(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(
        BUILT_IN_ROLES, "backend", replace(BUILT_IN_ROLES["backend"], max_context_chars=12345)
    )
    budget = FixedBudget(2222)
    assert resolve_max_chars("backend", 999, budget=budget) == 999
    # override 命中时不应再去问 budget 策略
    assert budget.calls == []


def test_resolve_max_chars_budget_beats_role_declaration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(
        BUILT_IN_ROLES, "backend", replace(BUILT_IN_ROLES["backend"], max_context_chars=12345)
    )
    budget = FixedBudget(2222)
    assert resolve_max_chars("backend", budget=budget) == 2222
    assert budget.calls == ["backend"]


def test_resolve_max_chars_uses_role_declaration_without_override_or_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(
        BUILT_IN_ROLES, "frontend", replace(BUILT_IN_ROLES["frontend"], max_context_chars=7777)
    )
    assert resolve_max_chars("frontend") == 7777
    assert resolve_max_chars("frontend", 0) == 7777  # 非正 override 视为未配置


def test_resolve_max_chars_falls_back_to_default_48000() -> None:
    assert DEFAULT_MAX_CHARS == 48_000
    # 已注册但未声明预算的角色 → 默认 48k
    assert BUILT_IN_ROLES["backend"].max_context_chars is None
    assert resolve_max_chars("backend") == 48_000
    # 完全未知的角色也不崩，仍回退默认值
    assert resolve_max_chars("wizard") == 48_000
    assert resolve_max_chars("backend", default=12000) == 12000


def test_resolve_max_chars_survives_broken_budget_and_negative_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(
        BUILT_IN_ROLES, "docs", replace(BUILT_IN_ROLES["docs"], max_context_chars=6000)
    )
    assert resolve_max_chars("docs", budget=FixedBudget(0)) == 6000
    assert resolve_max_chars("docs", budget=FixedBudget(0, raises=True)) == 6000
    assert resolve_max_chars("docs", -100) == 6000


def test_worker_context_clips_to_budget_with_truncation_notice() -> None:
    huge_contract = "POST /v1/orders -> 201: " + ("x" * 50_000)
    context = build_worker_context(
        role="backend",
        stage="rejection",
        ui_mode="app",
        card={
            "id": "c-p0-05",
            "title": "Orders API",
            "wave": 1,
            "attempt": 2,
            "ownership": ["api/orders.py"],
            "last_rejection_reason": "Missing 404 check",
        },
        contract_md=huge_contract,
        max_chars=4000,
    )
    assert len(context) <= 4000
    # 超预算时必须留下可读的裁剪预警，而不是静默丢内容或抛异常
    assert "truncated to fit context budget" in context
    assert "api/orders.py" in context
    assert "Missing 404 check" in context


# ---------------------------------------------------------------------------
# 3. roles.registry
# ---------------------------------------------------------------------------

EXPECTED_ROLES = ("architect", "researcher", "frontend", "backend", "security", "docs", "verifier")


def test_seven_roles_registered_with_architect_first() -> None:
    assert tuple(BUILT_IN_ROLES) == EXPECTED_ROLES
    assert len(BUILT_IN_ROLES) == 7
    assert next(iter(BUILT_IN_ROLES)) == "architect"
    payload = list_roles_payload()
    assert [item["id"] for item in payload] == list(EXPECTED_ROLES)
    assert payload[0]["badge"] == "A"
    assert len(AUXILIARY_TASK_SPECS) == 7
    assert tuple(spec["key"] for spec in AUXILIARY_TASK_SPECS) == tuple(
        BUILT_IN_ROLES[r].aux_task_key for r in EXPECTED_ROLES
    )


def test_write_forbidden_roles_declare_red_line_and_no_exec_capability() -> None:
    assert set(WRITE_FORBIDDEN_ROLE_IDS) == {"architect", "researcher", "security"}
    provider = FixedToolsets({"file", "terminal", "browser", "web", "devswarm", "skills"})

    for role_id in WRITE_FORBIDDEN_ROLE_IDS:
        spec = get_role(role_id)
        granted = role_toolsets(role_id, provider=provider)
        # 写/删/执行能力只挂在 terminal / browser 能力组上；注册表红线：物理不授予。
        assert "terminal" not in granted
        assert "browser" not in granted
        assert "skills" not in granted
        assert set(spec.desired_toolsets) <= {"file", "web", "devswarm"}

    assert "READ-ONLY" in get_role("researcher").boundaries
    assert "READ-ONLY" in get_role("security").boundaries
    assert "rather than writing bulk feature code" in get_role("architect").boundaries


def test_write_forbidden_roles_strip_exec_toolsets_even_if_spec_drifts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """红线必须由 role_toolsets 强制执行，而不是仅靠 RoleSpec 当前值“碰巧”没写。"""
    drifted = replace(
        BUILT_IN_ROLES["security"],
        desired_toolsets=("file", "terminal", "web", "browser"),
    )
    monkeypatch.setitem(BUILT_IN_ROLES, "security", drifted)
    full = FixedToolsets({"file", "terminal", "browser", "web", "devswarm"})

    assert role_toolsets("security", provider=full) == ("file", "web")
    assert role_toolsets("security") == ("file", "web")
    # 非只读角色不受这条硬裁切影响
    assert "terminal" in role_toolsets("backend", provider=full)


def test_role_toolsets_intersects_provider_and_only_narrows() -> None:
    full = FixedToolsets({"file", "terminal", "web", "browser", "devswarm", "skills", "hermes-cli"})
    for role_id in EXPECTED_ROLES:
        spec = get_role(role_id)
        assert role_toolsets(role_id, provider=full) == tuple(
            t for t in spec.desired_toolsets if t != "skills"
        )
        assert "skills" not in role_toolsets(role_id, provider=full)
        assert "hermes-cli" not in role_toolsets(role_id, provider=full)

    partial = FixedToolsets({"file"})
    assert role_toolsets("backend", provider=partial) == ("file",)
    assert role_toolsets("frontend", provider=partial) == ("file",)
    assert role_toolsets("architect", provider=partial) == ("file",)


def test_empty_provider_yields_empty_set_and_never_silently_broadens() -> None:
    empty = FixedToolsets(set())
    for role_id in EXPECTED_ROLES:
        assert role_toolsets(role_id, provider=empty) == ()
    # provider 必须按角色 id 被询问，不能拿错角色的授予结果
    assert empty.calls == list(EXPECTED_ROLES)
    # 未注入 provider 时返回角色声明的完整能力组（不含 skills）
    assert role_toolsets("security") == ("file", "web", "devswarm")
    with pytest.raises(ValueError):
        role_toolsets("wizard", provider=empty)


class FixedToolsets:
    """ToolsetProvider 测试实现：返回固定能力组并记录被询问的角色。"""

    def __init__(self, toolsets: set[str]) -> None:
        self._toolsets = tuple(sorted(toolsets))
        self.calls: list[str] = []

    def available_toolsets(self, role_id: str) -> tuple[str, ...]:
        self.calls.append(role_id)
        return self._toolsets


# ---------------------------------------------------------------------------
# 4. FakeAgentRuntime / MemoryVault（交付物 1 的行为覆盖）
# ---------------------------------------------------------------------------

PROTOCOL_SIGNATURES: dict[str, tuple[str, ...]] = {
    "run_controller_turn": (
        "self",
        "session_id",
        "user_text",
        "attachments",
        "system_context",
        "provider_id",
        "model",
        "reasoning_effort",
    ),
    "spawn_worker": ("self", "spec"),
    "steer_worker": ("self", "handle_id", "payload"),
    "cancel_worker": ("self", "handle_id", "reason"),
    "cancel_session": ("self", "session_id"),
    "subscribe_events": ("self", "session_id"),
}


def _spec(**overrides: Any) -> WorkerTaskSpec:
    base: dict[str, Any] = {
        "session_id": "ses_1",
        "run_id": "run_1",
        "card_id": "card_1",
        "role": "backend",
        "worker_role": "developer",
        "stage": "develop",
        "goal": "Implement orders API",
        "system_context": "## Card\n- owner: api/orders.py",
        "working_directory": "E:/tmp/wt/ses_1",
        "ownership_globs": ("api/orders.py",),
        "provider_id": "nous",
        "model": "deepseek/deepseek-v4.1-flash-1017",
    }
    base.update(overrides)
    return WorkerTaskSpec(**base)


def test_fake_runtime_matches_documented_protocol() -> None:
    fake = FakeAgentRuntime()
    assert isinstance(fake, AgentRuntime), "FakeAgentRuntime must satisfy 01 §4.2 structurally"
    for method_name, params in PROTOCOL_SIGNATURES.items():
        signature = inspect.signature(getattr(FakeAgentRuntime, method_name))
        assert tuple(signature.parameters) == params, f"{method_name} signature drifted from 01 §4.2"

    turn_sig = inspect.signature(FakeAgentRuntime.run_controller_turn)
    assert all(
        p.kind is inspect.Parameter.KEYWORD_ONLY
        for name, p in turn_sig.parameters.items()
        if name not in ("self",)
    )
    assert turn_sig.parameters["reasoning_effort"].default == "high"
    assert turn_sig.parameters["attachments"].default == ()
    assert inspect.signature(FakeAgentRuntime.cancel_worker).parameters["reason"].default == ""
    # 交付物里写的短名只是协议方法的同一实现，不是第二份逻辑
    assert FakeAgentRuntime.steer is FakeAgentRuntime.steer_worker
    assert FakeAgentRuntime.cancel is FakeAgentRuntime.cancel_worker


async def test_spawn_worker_records_spec_and_emits_start_event() -> None:
    fake = FakeAgentRuntime(project_id="proj-x")
    spec = _spec()
    handle = await fake.spawn_worker(spec)

    assert handle.handle_id == "wk_0001"
    assert (handle.session_id, handle.run_id, handle.card_id, handle.role) == (
        "ses_1",
        "run_1",
        "card_1",
        "backend",
    )
    assert handle.status == "running"
    assert fake.specs == [spec]
    assert fake.handle("wk_0001") is handle

    events = fake.drain_events()
    assert [ev.type for ev in events] == ["worker.started"]
    assert events[0].actor == "backend"
    assert events[0].card_id == "card_1"
    assert events[0].payload["handle_id"] == "wk_0001"
    assert fake.drain_events() == []


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"role": "wizard"}, ValueError),
        ({"worker_role": "architect"}, ValueError),
        ({"card_id": ""}, ValueError),
        ({"reasoning_effort": "extreme"}, ValueError),
        ({"timeout_seconds": 0}, ValueError),
        ({"max_turns": 0}, ValueError),
    ],
)
async def test_spawn_worker_rejects_invalid_specs(overrides: dict[str, Any], error: type[Exception]) -> None:
    fake = FakeAgentRuntime()
    with pytest.raises(error):
        await fake.spawn_worker(_spec(**overrides))
    assert fake.handles == {}


async def test_spawn_worker_rejects_non_spec_object() -> None:
    with pytest.raises(TypeError):
        await FakeAgentRuntime().spawn_worker({"role": "backend"})  # type: ignore[arg-type]


async def test_steer_queues_payload_and_rejects_unknown_or_terminal_handles() -> None:
    fake = FakeAgentRuntime()
    handle = await fake.spawn_worker(_spec())
    payload = SteerPayload(
        author="user",
        text="Use HS256 for the JWT signature.",
        attachments=(new_attachment(1),),
        card_id="card_1",
    )

    assert await fake.steer_worker(handle.handle_id, payload) is True
    assert await fake.steer(handle.handle_id, SteerPayload(author="architect", text="Keep 404 shape.")) is True
    queued = fake.drain_steers(handle.handle_id)
    assert [p.text for p in queued] == [
        "Use HS256 for the JWT signature.",
        "Keep 404 shape.",
    ]
    assert queued[0].attachments[0].mime_type == "image/png"

    steer_events = [ev for ev in fake.drain_events() if ev.type == "worker.steer"]
    assert len(steer_events) == 2
    assert steer_events[0].payload["attachments"] == 1
    assert steer_events[0].payload["author"] == "user"

    assert await fake.steer_worker("wk_9999", payload) is False
    with pytest.raises(TypeError):
        await fake.steer_worker(handle.handle_id, "not-a-payload")  # type: ignore[arg-type]

    assert await fake.cancel(handle.handle_id, reason="done") is True
    assert await fake.steer_worker(handle.handle_id, payload) is False


async def test_cancel_sets_status_and_is_idempotent() -> None:
    fake = FakeAgentRuntime()
    handle = await fake.spawn_worker(_spec())
    assert await fake.cancel_worker(handle.handle_id, reason="user stop") is True
    assert handle.status == "cancelled"
    assert await fake.cancel_worker(handle.handle_id) is False
    assert await fake.cancel_worker("wk_9999") is False

    cancelled = [ev for ev in fake.drain_events() if ev.type == "worker.cancelled"]
    assert len(cancelled) == 1
    assert cancelled[0].payload["reason"] == "user stop"


async def test_cancel_session_only_touches_its_own_workers() -> None:
    fake = FakeAgentRuntime()
    a1 = await fake.spawn_worker(_spec(session_id="ses_a", card_id="card_a1"))
    a2 = await fake.spawn_worker(_spec(session_id="ses_a", card_id="card_a2"))
    b1 = await fake.spawn_worker(_spec(session_id="ses_b", card_id="card_b1"))

    await fake.cancel_session("ses_a")

    assert a1.status == a2.status == "cancelled"
    assert b1.status == "running"
    assert fake.cancelled_sessions == ["ses_a"]
    assert "session.cancelled" in [ev.type for ev in fake.drain_events()]


async def test_run_controller_turn_records_inputs_and_emits_events() -> None:
    fake = FakeAgentRuntime()
    attachment = new_attachment(2)
    await fake.run_controller_turn(
        session_id="ses_ctrl",
        user_text="拆解登录改造",
        attachments=(attachment,),
        system_context="## Architect Context",
        provider_id="nous",
        model="deepseek/deepseek-v4.1-flash-1017",
    )

    assert len(fake.controller_turns) == 1
    record = fake.controller_turns[0]
    assert record["session_id"] == "ses_ctrl"
    assert record["attachments"] == (attachment,)
    assert record["reasoning_effort"] == "high"

    events = fake.drain_events("ses_ctrl")
    assert [ev.type for ev in events] == ["llm.delta", "llm.done"]
    assert events[0].actor == "architect"
    assert events[1].payload["attachments"] == 1
    with pytest.raises(ValueError):
        await fake.run_controller_turn(
            session_id="ses_ctrl",
            user_text="",
            system_context="",
            provider_id="nous",
            model="m",
        )


async def test_stream_chat_replays_scripted_chunks_and_mirrors_events() -> None:
    fake = FakeAgentRuntime()
    handle = await fake.spawn_worker(_spec())
    fake.drain_events()  # 丢弃 spawn 的 worker.started，只观察流式事件
    fake.script(
        handle.handle_id,
        [
            {"kind": "reasoning", "text": "Need the orders contract first."},
            {"kind": "text", "text": "Reading the locked contract."},
            {"kind": "tool_call", "tool_name": "read_file", "tool_args": {"path": "api/orders.py"}, "call_id": "call_1"},
        ],
    )

    chunks = [chunk async for chunk in fake.stream_chat(handle_id=handle.handle_id, prompt="start")]
    assert [chunk.kind for chunk in chunks] == ["reasoning", "text", "tool_call"]
    assert chunks[0] == FakeChunk(kind="reasoning", text="Need the orders contract first.")
    assert chunks[2].tool_name == "read_file"

    events = fake.drain_events()
    assert [ev.type for ev in events] == ["llm.delta", "llm.delta", "tool.started", "llm.done"]
    assert events[0].payload["reasoning"] == "Need the orders contract first."
    assert events[1].payload["delta"] == "Reading the locked contract."
    assert events[2].payload["args"] == {"path": "api/orders.py"}
    seqs = [ev.seq for ev in events]
    assert len(set(seqs)) == 4 and seqs == sorted(seqs)
    assert seqs[0] >= 2  # spawn_worker 已占用 seq=1，流式事件在其后单调递增
    assert all(ev.card_id == "card_1" for ev in events)


async def test_stream_chat_uses_default_script_and_validates_inputs() -> None:
    fake = FakeAgentRuntime()
    fake.script("default", [{"kind": "text", "text": "hello"}])
    chunks = [chunk async for chunk in fake.stream_chat(prompt="hi")]
    assert [chunk.text for chunk in chunks] == ["hello"]

    with pytest.raises(ValueError):
        [chunk async for chunk in FakeAgentRuntime().stream_chat(prompt="no script")]
    with pytest.raises(ValueError):
        FakeChunk(kind="tool_call", text="missing name")
    with pytest.raises(ValueError):
        FakeChunk(kind="audio", text="nope")  # type: ignore[arg-type]


async def test_drain_events_filters_by_session_without_losing_the_rest() -> None:
    fake = FakeAgentRuntime()
    fake.emit("llm.delta", session_id="ses_a", actor="architect")
    fake.emit("llm.delta", session_id="ses_b", actor="architect")
    fake.emit("llm.done", session_id="ses_a", actor="architect")

    a_events = fake.drain_events("ses_a")
    assert [ev.type for ev in a_events] == ["llm.delta", "llm.done"]
    assert [ev.session_id for ev in fake.drain_events()] == ["ses_b"]


async def test_subscribe_events_streams_matching_session_then_closes() -> None:
    fake = FakeAgentRuntime()
    fake.emit("llm.delta", session_id="ses_a", actor="architect")
    fake.emit("llm.delta", session_id="ses_b", actor="backend")
    fake.emit("llm.done", session_id="ses_a", actor="architect")
    fake.close_event_stream()

    received = [event.type async for event in fake.subscribe_events("ses_a")]
    assert received == ["llm.delta", "llm.done"]


def test_memory_vault_set_get_delete_mask() -> None:
    vault = MemoryVault()
    vault.set("cred:provider:openai_main", "sk-live-0123456789a9f2")
    vault.set("cred:mcp:github:GITHUB_TOKEN", "ghp_short")

    assert vault.get("cred:provider:openai_main") == "sk-live-0123456789a9f2"
    assert vault.has("cred:provider:openai_main") is True
    assert vault.keys() == ("cred:mcp:github:GITHUB_TOKEN", "cred:provider:openai_main")
    assert len(vault) == 2

    masked = vault.mask("cred:provider:openai_main")
    assert masked == "sk-****a9f2"
    assert "0123456789" not in masked
    assert vault.mask("cred:mcp:github:GITHUB_TOKEN") == "ghp****hort"

    assert vault.delete("cred:provider:openai_main") is True
    assert vault.delete("cred:provider:openai_main") is False
    assert vault.has("cred:provider:openai_main") is False
    with pytest.raises(KeyError):
        vault.get("cred:provider:openai_main")
    with pytest.raises(KeyError):
        vault.mask("cred:provider:openai_main")

    with pytest.raises(ValueError):
        vault.set("", "value")
    with pytest.raises(ValueError):
        vault.set("key", "")
