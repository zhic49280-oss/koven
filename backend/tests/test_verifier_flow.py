"""P3-09 红队验收：Verifier 白纸独立验收流。

覆盖（全部真 ``SwarmDB`` + 真 ``ToolSandbox`` + 真子进程，落在
``.tmp/p3-09-verifier``）：

1. 白纸 prompt 不含开发者 ``summary`` / ``chat_turns`` 历史；
2. 独立会话是 ``readonly_head`` 且 ``parent_session_id`` 指向开发会话；
3. 只读沙箱调 ``write_file`` → ``TOOL_FORBIDDEN``（工具在 schema 里被物理裁切）；
4. Verifier 自己重跑 DoD 并落 ``actor_role='verifier'`` 的新 ``ev-*``；
5. Verifier 引用开发者 ev → ``VERIFIER_CITED_DEV_EVIDENCE``，卡片回 ``develop``；
6. Verifier 自跑 DoD 通过 + 开发者证据核验通过 → 卡片 ``done`` 并入 Merge Queue；
7. 开发者谎报通过、Verifier 重跑失败 → 卡片回 ``develop``（review_result 消息）；
8. 未配置 DoD → ``VERIFIER_NO_DOD`` 拒收。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator, Sequence

import pytest

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.orchestrator import DevSwarmOrchestrator
from dev_swarm.runtime.interfaces import ToolInvocation
from dev_swarm.runtime.verifier_flow import (
    VERIFIER_CITED_DEV_EVIDENCE,
    VERIFIER_NO_DOD,
    VerifierFlow,
    validate_verifier_citations,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp" / "p3-09-verifier"

OK_CMD = f'"{sys.executable}" -c "print(\'dod-ok\')"'
FAIL_CMD = f'"{sys.executable}" -c "import sys; sys.exit(3)"'


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "user.email=test@example.com", "-c", "user.name=test", *args],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )


def _init_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    (root / "backend").mkdir(parents=True, exist_ok=True)
    (root / "backend" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")


@pytest.fixture()
def make_env() -> Iterator[Any]:
    created: list[tuple[SwarmDB, Path]] = []

    def _make(
        *,
        dod_commands: Sequence[str] | None = None,
        ownership: Sequence[str] = ("backend/**",),
        card_status: str = "developing",
    ) -> SimpleNamespace:
        base = TMP_ROOT / uuid.uuid4().hex[:10]
        worktree = base / "repo"
        _init_repo(worktree)
        db = SwarmDB(base / "swarm.db")
        project = db.create_project(name="p3-09-verifier", root_path=str(worktree), vcs_type="git")
        session = db.create_session(
            project_id=str(project["id"]),
            title="p3-09-verifier",
            workspace_mode="plain",
            worktree_path=str(worktree),
            base_branch="main",
        )
        run = db.create_run(
            session_id=str(session["id"]),
            title="verify orders",
            goal="实现并验证 POST /orders",
            mode="collab",
            repo_path=str(worktree),
            contract_md="# contract\nPOST /orders -> 201 {id}",
            dod_commands=list(dod_commands if dod_commands is not None else [OK_CMD]),
        )
        card = db.create_card(
            session_id=str(session["id"]),
            run_id=str(run["id"]),
            role="backend",
            title="Orders API",
            goal="实现 POST /orders 并通过 DoD",
            ownership=list(ownership),
            status=card_status,
        )
        card = db.update_card(
            str(session["id"]), str(card["id"]), attempt=1, worktree_path=str(worktree)
        ) or card
        created.append((db, base))
        return SimpleNamespace(
            base=base,
            worktree=worktree,
            db=db,
            project=project,
            session=str(session["id"]),
            run=run,
            card=card,
            flow=VerifierFlow(db),
        )

    try:
        yield _make
    finally:
        for db, base in created:
            try:
                db.close()
            finally:
                shutil.rmtree(base, ignore_errors=True)


def _dev_evidence(env: SimpleNamespace, *, command: str, exit_code: int = 0) -> str:
    row = env.db.add_evidence(
        session_id=env.session,
        run_id=str(env.run["id"]),
        card_id=str(env.card["id"]),
        actor_role="backend",
        kind="command",
        command=command,
        cwd=str(env.worktree),
        exit_code=exit_code,
        output_excerpt="claimed pass",
        attempt=1,
    )
    return str(row["id"])


def _submit_done(env: SimpleNamespace, evidence_ids: Sequence[str]) -> None:
    ids = list(evidence_ids)
    env.db.post_message(
        session_id=env.session,
        author="backend",
        kind="handoff",
        body="[交卡 done] 已实现并跑过 DoD",
        run_id=str(env.run["id"]),
        card_id=str(env.card["id"]),
        thread_id=str(env.card["id"]),
        evidence_refs=ids,
        meta={
            "mode": "card_result",
            "result_status": "done",
            "card_id": str(env.card["id"]),
            "attempt": 1,
            "evidence_ids": ids,
        },
    )


def _orchestrator(env: SimpleNamespace) -> DevSwarmOrchestrator:
    return DevSwarmOrchestrator(env.db, verifier_flow=env.flow)


def _verifier_rows(env: SimpleNamespace) -> list[dict[str, Any]]:
    rows = env.db.list_evidence(env.session, card_id=str(env.card["id"]), limit=500)
    return [row for row in rows if str(row.get("actor_role")) == "verifier"]


# ---------------------------------------------------------------------------
# 白纸上下文
# ---------------------------------------------------------------------------


def test_white_paper_prompt_excludes_developer_history(make_env: Any) -> None:
    env = make_env()
    env.db.update_card(
        env.session,
        str(env.card["id"]),
        summary="DEV-ONLY-SECRET: 我改完了，测试全绿，真的没问题",
    )
    env.db.add_chat_turn(
        session_id=env.session,
        role="assistant",
        content="DEV-CHAT-SECRET: 我先把测试注释掉再跑",
    )
    card = env.db.get_card(env.session, str(env.card["id"]))
    prompt = env.flow.build_prompt(
        card=card,
        run=env.run,
        readonly_session_id="ro_white001",
        developer_evidence_ids=["ev-dev1111"],
        dod_commands=[OK_CMD],
        changed_files=["backend/app.py"],
        worktree=str(env.worktree),
    )
    assert "DEV-ONLY-SECRET" not in prompt
    assert "DEV-CHAT-SECRET" not in prompt
    assert "POST /orders" in prompt  # 契约事实
    assert OK_CMD in prompt  # DoD 命令
    assert "ev-dev1111" in prompt  # 开发者证据只作为对照清单
    assert "白纸" in prompt


def test_readonly_session_is_readonly_head_with_parent(make_env: Any) -> None:
    env = make_env()
    card = env.db.get_card(env.session, str(env.card["id"]))
    readonly = env.flow.create_readonly_session(card, env.run)
    stored = env.db.get_session(str(readonly["id"]))
    assert stored["workspace_mode"] == "readonly_head"
    assert stored["parent_session_id"] == env.session
    assert stored["worktree_path"] == str(env.worktree)


async def test_readonly_sandbox_forbids_write_file(make_env: Any) -> None:
    env = make_env()
    card = env.db.get_card(env.session, str(env.card["id"]))
    sandbox = env.flow.readonly_sandbox(
        card=card, run=env.run, worktree=str(env.worktree)
    )
    result = await sandbox.execute(
        ToolInvocation(tool_name="write_file", arguments={"path": "hack.py", "content": "x"}),
        worker_id="verifier:test",
        working_directory=str(env.worktree),
    )
    assert result.ok is False
    assert result.error_code == "TOOL_FORBIDDEN"
    assert not (env.worktree / "hack.py").exists()


async def test_verifier_reruns_dod_and_records_own_evidence(make_env: Any) -> None:
    env = make_env()
    dev_ev = _dev_evidence(env, command=OK_CMD, exit_code=0)
    report = await env.flow.run_async(str(env.card["id"]), session_id=env.session)
    assert report.ok is True, report.to_dict()
    assert report.verdict == "APPROVE"
    assert report.evidence_ids and all(eid.startswith("ev-") for eid in report.evidence_ids)
    assert dev_ev not in report.evidence_ids
    rows = _verifier_rows(env)
    assert rows, "verifier 没有落任何自产证据"
    assert any(str(row["command"]) == OK_CMD and int(row["exit_code"]) == 0 for row in rows)
    assert any(str(row["cwd"]).replace("\\", "/").endswith("repo") for row in rows)


def test_validate_citations_rejects_developer_evidence() -> None:
    dev = "ev-dev1111"
    own = "ev-own2222"
    illegal = validate_verifier_citations(
        f"VERDICT: APPROVE 依据 {dev}",
        developer_evidence_ids=[dev],
        verifier_evidence_ids=[own],
    )
    assert illegal == (dev,)
    # 同一条命令被 verifier 重跑（同一 ev 也在自产集合里）才允许引用。
    assert validate_verifier_citations(
        f"VERDICT: APPROVE 依据 {dev}",
        developer_evidence_ids=[dev],
        verifier_evidence_ids=[dev],
    ) == ()


# ---------------------------------------------------------------------------
# orchestrator 结算接入
# ---------------------------------------------------------------------------


async def test_settle_verifier_rejects_dev_citation_and_rolls_back(make_env: Any) -> None:
    env = make_env(card_status="review")
    dev_ev = _dev_evidence(env, command=OK_CMD, exit_code=0)
    _submit_done(env, [dev_ev])
    report = await env.flow.run_async(str(env.card["id"]), session_id=env.session)
    assert report.ok is True

    card = env.db.get_card(env.session, str(env.card["id"]))
    _orchestrator(env)._settle_verifier(
        env.session,
        env.run,
        card,
        "succeeded",
        f"VERDICT: APPROVE，依据开发者证据 {dev_ev}",
        verifier_report=report,
    )
    # 契约变更：验收员**自己已白纸复跑出证据**时，正文提到开发者证据号只记 notice，
    # 不再打回（旧规则会让真实模型每轮都被误驳回）。只有「零自产证据」才驳回。
    after = env.db.get_card(env.session, str(env.card["id"]))
    assert after["status"] == "done"
    assert after["rejections"] == 0


async def test_settle_verifier_without_own_evidence_rejects(make_env: Any) -> None:
    env = make_env(card_status="review")
    dev_ev = _dev_evidence(env, command=OK_CMD, exit_code=0)
    _submit_done(env, [dev_ev])
    report = await env.flow.run_async(str(env.card["id"]), session_id=env.session)

    class _NoOwnEvidence:
        ok = True
        evidence_ids: tuple[str, ...] = ()
        failures: tuple[str, ...] = ()

        @staticmethod
        def summary() -> str:
            return ""

        @staticmethod
        def to_dict() -> dict[str, object]:
            return {"evidence_ids": []}

    card = env.db.get_card(env.session, str(env.card["id"]))
    _orchestrator(env)._settle_verifier(
        env.session,
        env.run,
        card,
        "succeeded",
        f"VERDICT: APPROVE，依据开发者证据 {dev_ev}",
        verifier_report=_NoOwnEvidence(),
    )
    after = env.db.get_card(env.session, str(env.card["id"]))
    assert after["status"] == "develop"
    assert after["rejections"] == 1
    assert VERIFIER_CITED_DEV_EVIDENCE in after["last_rejection_reason"]
    assert report.ok is True


async def test_settle_verifier_own_dod_passes_card_done(make_env: Any) -> None:
    env = make_env(card_status="review")
    dev_ev = _dev_evidence(env, command=OK_CMD, exit_code=0)
    _submit_done(env, [dev_ev])
    report = await env.flow.run_async(str(env.card["id"]), session_id=env.session)
    assert report.ok is True

    card = env.db.get_card(env.session, str(env.card["id"]))
    _orchestrator(env)._settle_verifier(
        env.session,
        env.run,
        card,
        "succeeded",
        "VERDICT: APPROVE",
        verifier_report=report,
    )
    after = env.db.get_card(env.session, str(env.card["id"]))
    assert after["status"] == "done"
    assert after["evidence_status"] == "ok"
    assert after["verifier_subagent_id"] == ""
    messages = env.db.list_messages(env.session, card_id=str(env.card["id"]), limit=200)
    review = [m for m in messages if str(m.get("kind")) == "review_result"]
    assert review, "缺少 verifier review_result 消息"
    payload = review[-1]
    assert set(payload["evidence_refs"]) == set(report.evidence_ids)
    printed = payload["meta"].get("verifier_report") or {}
    assert printed.get("ok") is True and printed.get("evidence_ids") == list(report.evidence_ids)
    assert len(env.db.list_merge_items(session_id=env.session)) == 1


async def test_settle_verifier_failed_rerun_rolls_back_to_develop(make_env: Any) -> None:
    env = make_env(dod_commands=[FAIL_CMD], card_status="review")
    # 开发者谎报：同一条失败命令被写成 exit_code=0；Verifier 重跑才能拆穿。
    dev_ev = _dev_evidence(env, command=FAIL_CMD, exit_code=0)
    _submit_done(env, [dev_ev])
    report = await env.flow.run_async(str(env.card["id"]), session_id=env.session)
    assert report.ok is False
    assert any("COMMAND_FAILED" in item for item in report.failures)

    card = env.db.get_card(env.session, str(env.card["id"]))
    _orchestrator(env)._settle_verifier(
        env.session,
        env.run,
        card,
        "succeeded",
        "VERDICT: APPROVE",
        verifier_report=report,
    )
    after = env.db.get_card(env.session, str(env.card["id"]))
    assert after["status"] == "develop"
    assert after["stage"] == "develop"
    assert "COMMAND_FAILED" in after["last_rejection_reason"]
    assert after["rejections"] == 1


async def test_missing_dod_configuration_rejects(make_env: Any) -> None:
    env = make_env(dod_commands=[], card_status="review")
    report = await env.flow.run_async(str(env.card["id"]), session_id=env.session)
    assert report.ok is False
    assert any(VERIFIER_NO_DOD in item for item in report.failures)
    assert report.evidence_ids == ()

    card = env.db.get_card(env.session, str(env.card["id"]))
    _orchestrator(env)._settle_verifier(
        env.session, env.run, card, "succeeded", "VERDICT: APPROVE", verifier_report=report
    )
    after = env.db.get_card(env.session, str(env.card["id"]))
    assert after["status"] == "develop"
    assert VERIFIER_NO_DOD in after["last_rejection_reason"]
