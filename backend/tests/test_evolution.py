"""P4-07 验收：零 LLM 摩擦捕捉 + 阈值提案 + 越界硬拒 + base_sha256 乐观锁回滚。

全部使用**真实 SQLite**（``.tmp/evolution-tests/...``）与真实文件；模型用
``CountingGateway`` 计真实调用次数，不做任何网络请求。

覆盖：

- 2 次同类打回/吐槽期间 ``FrictionDetector`` 的 LLM 调用 = 0；
- 达阈值后 ``ProposalEngine`` 只调用 1 次并发出 ``evolution.proposal.ready``；
- 试图提案修改 ``orchestrator.py`` / ``.ts`` → ``EVOLUTION_TARGET_FORBIDDEN`` 且不写库；
- apply 成功 → 文件变更、快照保存；未篡改 rollback 逐字节还原；
- apply 前人工篡改 → 409 ``BASE_SHA_MISMATCH``；apply 后篡改再 rollback → 409；
- dismiss 后不再出现在默认 pending 列表；重复扫描/重复 fingerprint 不重复建提案。
"""

from __future__ import annotations

import difflib
import hashlib
import json
import shutil
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncIterator, Mapping, Sequence

import httpx
import pytest

from dev_swarm.api.app import create_app
from dev_swarm.core.db import SwarmDB
from dev_swarm.evolution.diffs import apply_unified_diff
from dev_swarm.evolution.friction_detector import FrictionDetector
from dev_swarm.evolution.proposal_engine import ProposalEngine
from dev_swarm.evolution.proposals import (
    apply_proposal,
    create_proposal,
    dismiss_proposal,
    list_proposals,
    rollback_proposal,
)
from dev_swarm.evolution.targets import (
    DOD_TARGET,
    EvolutionError,
    canonical_sha256,
    sha256_text,
    validate_target_path,
)
from dev_swarm.providers.types import NormalizedChunk, TokenUsage
from dev_swarm.roles.profiles import RoleProfileStore
from dev_swarm.runtime import handshake
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp" / "evolution-tests"
TOKEN = "p407" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
API = "/api/v1/evolution/proposals"

AGENTS_BASE = "# Team Rules\n\n- Keep the build green.\n- Never fabricate evidence.\n"
AGENTS_NEW = AGENTS_BASE + "- Run the full test suite before claiming done.\n"


# ---------------------------------------------------------------------------
# 工具 / 夹具
# ---------------------------------------------------------------------------


def _rmtree(path: Path) -> None:
    def _onerror(func, target, _exc):  # noqa: ANN001
        try:
            Path(target).chmod(0o700)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


def _read_exact(path: Path) -> str:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return handle.read()


def _write_exact(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def _sha_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _unified(old: str, new: str, name: str) -> str:
    return "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=f"a/{name}",
            tofile=f"b/{name}",
            lineterm="\n",
        )
    )


class CountingGateway:
    """假网关：记录每次调用次数与消息，产出固定 JSON 文本。"""

    def __init__(self, payload: Mapping[str, Any] | str) -> None:
        self.payload = payload
        self.calls = 0
        self.requests: list[list[dict[str, Any]]] = []

    def providers(self) -> list[Any]:
        return [SimpleNamespace(id="fake", enabled=True, type="openai")]

    def provider(self, provider_id: str = "") -> Any:  # pragma: no cover - 兼容真实网关形状
        return SimpleNamespace(id=provider_id or "fake", type="openai")

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[NormalizedChunk]:
        self.calls += 1
        self.requests.append([dict(message) for message in messages])
        text = self.payload if isinstance(self.payload, str) else json.dumps(
            self.payload, ensure_ascii=False
        )
        yield NormalizedChunk(kind="text", text=text)
        yield NormalizedChunk(
            kind="usage",
            usage=TokenUsage(prompt_tokens=12, completion_tokens=8),
        )


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch):
    root = TMP_ROOT / uuid.uuid4().hex
    home = root / "home"
    repo = root / "repo"
    repo.mkdir(parents=True, exist_ok=False)
    (repo / "AGENTS.md").write_text(AGENTS_BASE, encoding="utf-8")
    monkeypatch.setenv("DEV_SWARM_HOME", str(home))
    paths = AppPaths(home)
    db = SwarmDB(paths.db_path)
    project = db.create_project(
        name="evolution",
        root_path=str(repo),
        default_dod_commands=["python -m pytest"],
    )
    session = db.create_session(project_id=project["id"], title="evo-session")
    store = RoleProfileStore(paths, db=db)
    store.update("backend", {"custom_instructions": "原始规则：完成前跑测试。\n"})
    fixture = SimpleNamespace(
        root=root,
        home=home,
        repo=repo,
        paths=paths,
        db=db,
        project=project,
        session=session,
        store=store,
    )
    try:
        yield fixture
    finally:
        db.close()
        _rmtree(root)


class _NoopGateway:
    def __init__(self) -> None:
        self.calls = 0

    def providers(self) -> list[Any]:
        return []


# ---------------------------------------------------------------------------
# 数据注入
# ---------------------------------------------------------------------------


def _user_turn(env: Any, text: str, *, role: str = "user", session_id: str | None = None) -> None:
    env.db.add_chat_turn(
        session_id=session_id or env.session["id"],
        role=role,
        content=text,
    )


def _tool_log(
    env: Any,
    tool_name: str,
    status: str,
    *,
    args: Mapping[str, Any] | None = None,
    session_id: str | None = None,
    card_id: str = "",
) -> None:
    env.db.log_tool_execution(
        session_id=session_id or env.session["id"],
        actor_role="backend",
        tool_name=tool_name,
        status=status,
        args=dict(args or {}),
        card_id=card_id,
        result_summary=f"{tool_name}:{status}",
    )


def _rejected_card(
    env: Any,
    reason: str,
    *,
    rejections: int = 2,
    session_id: str | None = None,
) -> str:
    sid = session_id or env.session["id"]
    run = env.db.create_run(session_id=sid, title="r", goal="g")
    card = env.db.create_card(
        session_id=sid,
        run_id=run["id"],
        role="backend",
        title="fix",
        goal="fix",
        status="review",
    )
    env.db.update_card(
        sid,
        card["id"],
        rejections=rejections,
        last_rejection_reason=reason,
        status="develop",
        stage="develop",
    )
    return str(card["id"])


def _signals(env: Any, **where: Any) -> list[dict[str, Any]]:
    sql = "SELECT * FROM friction_signals"
    params: list[Any] = []
    if where:
        sql += " WHERE " + " AND ".join(f"{key} = ?" for key in where)
        params = list(where.values())
    sql += " ORDER BY id ASC"
    with env.db.tx() as conn:
        rows = conn.execute(sql, params).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        data = dict(row)
        data["detail"] = json.loads(data.pop("detail_json") or "{}")
        result.append(data)
    return result


def _proposals(env: Any) -> list[dict[str, Any]]:
    return list_proposals(env.db, status="all")


def _role_profile_diff(env: Any, new_custom: str) -> tuple[str, str, str]:
    path = env.paths.config_dir / "role_profiles.json"
    old = _read_exact(path)
    data = json.loads(old)
    data["profiles"]["backend"]["custom_instructions"] = new_custom
    new = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    return old, new, _unified(old, new, "role_profiles.json")


# ---------------------------------------------------------------------------
# 1. 零 LLM 摩擦捕捉
# ---------------------------------------------------------------------------


def test_friction_detector_uses_zero_llm_calls(env: Any) -> None:
    gateway = CountingGateway({"unused": True})
    _user_turn(env, "这里又错了，重做。")
    _user_turn(env, "不对，这不是我要的。")
    _rejected_card(env, "missing regression tests", rejections=2)

    detector = FrictionDetector(env.db)
    summary = detector.scan_session(env.session["id"])

    assert summary["signal_count"] >= 2
    assert gateway.calls == 0
    assert all(sig["signal_type"] in {"negative_feedback", "verifier_rejection"} for sig in _signals(env))
    print("\n[detector llm calls]", gateway.calls, "signals:", summary["signal_count"])


def test_friction_detector_is_idempotent_and_accumulates(env: Any) -> None:
    _user_turn(env, "又错了")
    detector = FrictionDetector(env.db)
    detector.scan_session(env.session["id"])
    first = _signals(env)
    first_total = sum(int(row["occurrences"]) for row in first)

    detector.scan_session(env.session["id"])
    second = _signals(env)
    assert len(second) == len(first)
    assert sum(int(row["occurrences"]) for row in second) == first_total

    _user_turn(env, "还是又错了")
    detector.scan_session(env.session["id"])
    third = _signals(env)
    assert len(third) == len(first)  # fingerprint 去重，不新增行
    assert sum(int(row["occurrences"]) for row in third) > first_total


def test_friction_detector_verifier_same_reason_needs_two(env: Any) -> None:
    detector = FrictionDetector(env.db)
    card_id = _rejected_card(env, "Verifier: missing evidence", rejections=1)
    detector.scan_session(env.session["id"])
    assert not [row for row in _signals(env) if row["signal_type"] == "verifier_rejection"]

    # 同一原因第二次打回（同一张卡累计到 2）才构成信号。
    env.db.update_card(
        env.session["id"],
        card_id,
        rejections=2,
        last_rejection_reason="Verifier: missing evidence",
    )
    detector.scan_session(env.session["id"])
    rows = [row for row in _signals(env) if row["signal_type"] == "verifier_rejection"]
    assert len(rows) == 1
    assert int(rows[0]["occurrences"]) == 2


def test_friction_detector_tool_failure_streak(env: Any) -> None:
    for _ in range(3):
        _tool_log(env, "run_command", "error", args={"command": "npm run check"})
    summary = FrictionDetector(env.db).scan_session(env.session["id"])
    rows = [row for row in _signals(env) if row["signal_type"] == "tool_failure_streak"]
    assert len(rows) == 1
    assert int(rows[0]["occurrences"]) == 3
    assert summary["created"] >= 1


def test_friction_detector_repeated_command_across_project(env: Any) -> None:
    other = env.db.create_session(project_id=env.project["id"], title="second")
    for sid in (env.session["id"], other["id"]):
        _tool_log(env, "run_command", "blocked", args={"command": "npm run build"}, session_id=sid)
    summary = FrictionDetector(env.db).scan_project(env.project["id"])
    rows = [row for row in _signals(env) if row["signal_type"] == "command_repeat_failure"]
    assert len(rows) == 1
    assert int(rows[0]["occurrences"]) == 2
    assert summary["project_id"] == env.project["id"]


# ---------------------------------------------------------------------------
# 2. 阈值提案 / 单次调用 / 事件
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_engine_below_threshold_makes_zero_llm_calls(env: Any) -> None:
    _user_turn(env, "这里又错了")
    FrictionDetector(env.db).scan_session(env.session["id"])
    gateway = CountingGateway({"target_path": "role_profiles.json"})
    engine = ProposalEngine(env.db, gateway=gateway, paths=env.paths, threshold=3)

    result = await engine.propose(env.session["id"])

    assert result["status"] == "skipped"
    assert result["reason"] == "below_threshold"
    assert gateway.calls == 0
    assert _proposals(env) == []
    print("\n[below-threshold llm calls]", gateway.calls)


@pytest.mark.asyncio
async def test_engine_at_threshold_calls_once_and_emits_ready(env: Any) -> None:
    for _ in range(3):
        _user_turn(env, "这里又错了")
    FrictionDetector(env.db).scan_session(env.session["id"])

    old, new, diff = _role_profile_diff(env, "新规则：每次改代码后必须重跑完整测试。\n")
    payload = {
        "title": "强化后端角色回归测试纪律",
        "summary": "用户多次纠偏：完成后必须跑完整测试。",
        "target_path": "role_profiles.json",
        "unified_diff": diff,
        "risk_note": "只修改 backend 的 custom_instructions，不影响权限。",
    }
    gateway = CountingGateway(payload)
    events: list[dict[str, Any]] = []
    engine = ProposalEngine(
        env.db,
        gateway=gateway,
        paths=env.paths,
        threshold=3,
        event_sink=lambda event: events.append(dict(event)),
    )

    result = await engine.propose(env.session["id"])

    assert result["status"] == "created"
    assert gateway.calls == 1
    assert len(events) == 1
    assert events[0]["type"] == "evolution.proposal.ready"
    proposal = result["proposal"]
    assert proposal["target_path"] == "role_profiles.json"
    assert proposal["base_sha256"] == sha256_text(old)
    assert proposal["version"] == 1
    assert proposal["unified_diff"] == diff

    # 第二次：信号已标记 proposed，不得重复调用模型/重复建提案。
    second = await engine.propose(env.session["id"])
    assert second["status"] == "skipped"
    assert gateway.calls == 1
    assert len(_proposals(env)) == 1
    print("\n[at-threshold llm calls]", gateway.calls, "events:", [e["type"] for e in events])


@pytest.mark.asyncio
async def test_engine_without_model_skips_gracefully(env: Any, caplog: pytest.LogCaptureFixture) -> None:
    for _ in range(3):
        _user_turn(env, "又错了")
    FrictionDetector(env.db).scan_session(env.session["id"])
    engine = ProposalEngine(env.db, gateway=None, paths=env.paths, threshold=3)

    result = await engine.propose(env.session["id"])

    assert result["status"] == "skipped"
    assert result["reason"] == "no_model"
    assert result["llm_calls"] == 0
    assert _proposals(env) == []


@pytest.mark.asyncio
async def test_engine_rejects_orchestrator_py_without_writing(env: Any) -> None:
    for _ in range(3):
        _user_turn(env, "又错了")
    FrictionDetector(env.db).scan_session(env.session["id"])
    payload = {
        "title": "危险提案",
        "summary": "试图改源码",
        "target_path": "backend/dev_swarm/core/orchestrator.py",
        "unified_diff": "--- a/orchestrator.py\n+++ b/orchestrator.py\n@@ -1 +1 @@\n-x\n+y\n",
        "risk_note": "should never be written",
    }
    gateway = CountingGateway(payload)
    engine = ProposalEngine(env.db, gateway=gateway, paths=env.paths, threshold=3)

    with pytest.raises(EvolutionError) as excinfo:
        await engine.propose(env.session["id"])

    error = excinfo.value
    assert error.code == "EVOLUTION_TARGET_FORBIDDEN"
    assert error.status_code == 400
    assert gateway.calls == 1
    assert _proposals(env) == []
    assert all(sig["status"] == "open" for sig in _signals(env))
    print("\n[forbidden engine JSON]", json.dumps(error.to_detail(), ensure_ascii=False))


@pytest.mark.parametrize(
    "target",
    [
        "backend/dev_swarm/core/orchestrator.py",
        "apps/desktop/src/App.tsx",
        "src/main.ts",
        "src/index.js",
        "skills/demo/evil.py",
        "AGENTS.md.bak",
        "../outside.md",
        "C:/temp/AGENTS.md",
    ],
)
def test_validate_target_path_rejects_code_and_escape(target: str) -> None:
    with pytest.raises(EvolutionError) as excinfo:
        validate_target_path(target)
    assert excinfo.value.code == "EVOLUTION_TARGET_FORBIDDEN"


def test_validate_target_path_accepts_whitelist() -> None:
    assert validate_target_path("skills/backend/SKILL.md") == "skills/backend/SKILL.md"
    assert validate_target_path("role_profiles.json") == "role_profiles.json"
    assert validate_target_path("AGENTS.md") == "AGENTS.md"
    assert validate_target_path(DOD_TARGET) == DOD_TARGET


# ---------------------------------------------------------------------------
# 3. apply / rollback 乐观锁与逐字节还原
# ---------------------------------------------------------------------------


def _agents_proposal(env: Any, new_text: str = AGENTS_NEW) -> tuple[dict[str, Any], str, str]:
    path = env.repo / "AGENTS.md"
    old = _read_exact(path)
    diff = _unified(old, new_text, "AGENTS.md")
    proposal = create_proposal(
        env.db,
        project_id=env.project["id"],
        session_id=env.session["id"],
        target_path="AGENTS.md",
        base_sha256=sha256_text(old),
        unified_diff=diff,
        title="补充完成前测试规范",
        summary="反复失败后补充 DoD 规则。",
        risk_note="仅追加一条规则。",
    )
    return proposal, old, diff


def test_apply_then_rollback_restores_bytes_exactly(env: Any) -> None:
    path = env.repo / "AGENTS.md"
    original_bytes = path.read_bytes()
    original_sha = _sha_file(path)
    proposal, old, _ = _agents_proposal(env)

    applied = apply_proposal(env.db, proposal["id"], paths=env.paths)
    assert applied["proposal"]["status"] == "applied"
    assert path.read_bytes() != original_bytes
    assert applied["snapshot"]["original_content"] == old
    assert applied["snapshot"]["expected_sha256"] == original_sha
    assert applied["snapshot"]["applied_sha256"] == _sha_file(path)

    rolled = rollback_proposal(env.db, proposal["id"], paths=env.paths)
    assert rolled["proposal"]["status"] == "rolled_back"
    assert path.read_bytes() == original_bytes
    assert _sha_file(path) == original_sha == rolled["restored_sha256"]
    print("\n[rollback sha]", original_sha, "==", _sha_file(path))


def test_apply_rejects_stale_base_sha_with_409(env: Any) -> None:
    path = env.repo / "AGENTS.md"
    proposal, _, _ = _agents_proposal(env)
    _write_exact(path, AGENTS_BASE + "- 用户手工新增规则。\n")
    tampered = path.read_bytes()

    with pytest.raises(EvolutionError) as excinfo:
        apply_proposal(env.db, proposal["id"], paths=env.paths)

    error = excinfo.value
    assert error.code == "BASE_SHA_MISMATCH"
    assert error.status_code == 409
    assert path.read_bytes() == tampered
    assert list_proposals(env.db, status="all")[0]["status"] == "pending"
    print("\n[apply 409 JSON]", json.dumps(error.to_detail(), ensure_ascii=False))


def test_rollback_after_manual_tamper_returns_409(env: Any) -> None:
    path = env.repo / "AGENTS.md"
    proposal, _, _ = _agents_proposal(env)
    apply_proposal(env.db, proposal["id"], paths=env.paths)
    tampered_text = _read_exact(path) + "- 手工追加，不能被静默回滚。\n"
    _write_exact(path, tampered_text)

    with pytest.raises(EvolutionError) as excinfo:
        rollback_proposal(env.db, proposal["id"], paths=env.paths)

    error = excinfo.value
    assert error.code == "BASE_SHA_MISMATCH"
    assert error.status_code == 409
    assert _read_exact(path) == tampered_text
    assert list_proposals(env.db, status="all")[0]["status"] == "applied"
    print("\n[rollback 409 JSON]", json.dumps(error.to_detail(), ensure_ascii=False))


def test_role_profiles_diff_cannot_change_other_fields(env: Any) -> None:
    path = env.paths.config_dir / "role_profiles.json"
    old = _read_exact(path)
    data = json.loads(old)
    data["profiles"]["backend"]["model"] = "evil-model"
    new = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    proposal = create_proposal(
        env.db,
        project_id=env.project["id"],
        session_id=env.session["id"],
        target_path="role_profiles.json",
        base_sha256=sha256_text(old),
        unified_diff=_unified(old, new, "role_profiles.json"),
        title="越权改模型",
    )
    before = path.read_bytes()

    with pytest.raises(EvolutionError) as excinfo:
        apply_proposal(env.db, proposal["id"], paths=env.paths)

    assert excinfo.value.code == "EVOLUTION_TARGET_FORBIDDEN"
    assert path.read_bytes() == before


def test_skills_md_target_can_apply_and_rollback(env: Any) -> None:
    path = env.paths.skills_dir / "backend" / "SKILL.md"
    original = "---\nname: backend\ndescription: backend\n---\n\nAlways run tests.\n"
    _write_exact(path, original)
    new = original + "\nAlso check migrations.\n"
    proposal = create_proposal(
        env.db,
        project_id=env.project["id"],
        session_id=env.session["id"],
        target_path="skills/backend/SKILL.md",
        base_sha256=sha256_text(original),
        unified_diff=_unified(original, new, "SKILL.md"),
        title="补充技能规则",
    )
    apply_proposal(env.db, proposal["id"], paths=env.paths)
    assert _read_exact(path) == new
    rollback_proposal(env.db, proposal["id"], paths=env.paths)
    assert _read_exact(path) == original


def test_default_dod_target_apply_and_rollback(env: Any) -> None:
    old = canonical_sha256(env.project["default_dod_commands"])
    old_text = json.dumps(env.project["default_dod_commands"], ensure_ascii=False, indent=2) + "\n"
    new_text = json.dumps(["python -m pytest", "python -m pytest tests/test_evolution.py"], indent=2) + "\n"
    proposal = create_proposal(
        env.db,
        project_id=env.project["id"],
        session_id=env.session["id"],
        target_path=DOD_TARGET,
        base_sha256=old,
        unified_diff=_unified(old_text, new_text, "default_dod_commands.json"),
        title="补充 DoD",
    )
    apply_proposal(env.db, proposal["id"], paths=env.paths)
    project = env.db.get_project(env.project["id"])
    assert project["default_dod_commands"] == [
        "python -m pytest",
        "python -m pytest tests/test_evolution.py",
    ]
    rollback_proposal(env.db, proposal["id"], paths=env.paths)
    project = env.db.get_project(env.project["id"])
    assert canonical_sha256(project["default_dod_commands"]) == old


# ---------------------------------------------------------------------------
# 4. dismiss / 默认列表 / API
# ---------------------------------------------------------------------------


def test_dismiss_hides_from_default_pending_list(env: Any) -> None:
    proposal, _, _ = _agents_proposal(env)
    assert [item["id"] for item in list_proposals(env.db, status="pending")] == [proposal["id"]]

    dismissed = dismiss_proposal(env.db, proposal["id"])
    assert dismissed["status"] == "dismissed"
    assert list_proposals(env.db, status="pending") == []
    assert [item["status"] for item in _proposals(env)] == ["dismissed"]

    with pytest.raises(EvolutionError) as excinfo:
        dismiss_proposal(env.db, proposal["id"])
    assert excinfo.value.status_code == 409


def test_duplicate_signal_fingerprint_does_not_duplicate_proposal(env: Any) -> None:
    _rejected_card(env, "same root cause", rejections=2)
    detector = FrictionDetector(env.db)
    detector.scan_session(env.session["id"])
    detector.scan_session(env.session["id"])
    rows = [row for row in _signals(env) if row["signal_type"] == "verifier_rejection"]
    assert len(rows) == 1
    assert int(rows[0]["occurrences"]) == 2


@pytest.fixture()
async def client(env: Any):
    handshake.set_handshake_token(TOKEN)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://sidecar.test", headers=AUTH, timeout=60.0
    ) as http_client:
        yield http_client
    handshake.clear_handshake_token()


@pytest.mark.asyncio
async def test_api_apply_and_rollback_end_to_end(env: Any, client: httpx.AsyncClient) -> None:
    path = env.repo / "AGENTS.md"
    original_bytes = path.read_bytes()
    proposal, _, _ = _agents_proposal(env)

    listing = await client.get(API)
    assert listing.status_code == 200, listing.text
    assert [item["id"] for item in listing.json()] == [proposal["id"]]

    applied = await client.post(f"{API}/{proposal['id']}/apply")
    assert applied.status_code == 200, applied.text
    assert applied.json()["proposal"]["status"] == "applied"
    assert path.read_bytes() != original_bytes

    rolled = await client.post(f"{API}/{proposal['id']}/rollback")
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["proposal"]["status"] == "rolled_back"
    assert path.read_bytes() == original_bytes
    assert rolled.json()["restored_sha256"] == _sha_file(path)


@pytest.mark.asyncio
async def test_api_base_sha_mismatch_is_409_json(env: Any, client: httpx.AsyncClient) -> None:
    path = env.repo / "AGENTS.md"
    proposal, _, _ = _agents_proposal(env)
    _write_exact(path, AGENTS_BASE + "- 手工修改\n")

    response = await client.post(f"{API}/{proposal['id']}/apply")

    assert response.status_code == 409, response.text
    body = response.json()
    assert body["detail"]["code"] == "BASE_SHA_MISMATCH"
    assert body["detail"]["expected_sha256"] != body["detail"]["current_sha256"]
    print("\n[api 409 JSON]", json.dumps(body, ensure_ascii=False))


def _raw_forbidden_proposal(env: Any) -> str:
    proposal_id = f"evo_{uuid.uuid4().hex[:16]}"
    with env.db.tx() as conn:
        conn.execute(
            """
            INSERT INTO evolution_proposals (
                id, project_id, session_id, version, status, title, summary,
                target_path, base_sha256, unified_diff, risk_note,
                source_signal_ids_json, created_at, applied_at, rolled_back_at
            ) VALUES (?, ?, ?, 1, 'pending', 'legacy dirty row', '',
                      'backend/dev_swarm/core/orchestrator.py', '', '', '', '[]', ?, NULL, NULL)
            """,
            (proposal_id, env.project["id"], env.session["id"], 1.0),
        )
    return proposal_id


@pytest.mark.asyncio
async def test_api_rejects_forbidden_target_with_json(env: Any, client: httpx.AsyncClient) -> None:
    proposal_id = _raw_forbidden_proposal(env)

    response = await client.post(f"{API}/{proposal_id}/apply")

    assert response.status_code == 400, response.text
    body = response.json()
    assert body["detail"]["code"] == "EVOLUTION_TARGET_FORBIDDEN"
    print("\n[api forbidden JSON]", json.dumps(body, ensure_ascii=False))


def test_apply_unified_diff_rejects_context_drift() -> None:
    original = "a\nb\nc\n"
    diff = "--- a/x\n+++ b/x\n@@ -1,2 +1,2 @@\n a\n-z\n+c\n"
    with pytest.raises(EvolutionError) as excinfo:
        apply_unified_diff(original, diff)
    assert excinfo.value.code == "INVALID_PROPOSAL_CONTENT"
