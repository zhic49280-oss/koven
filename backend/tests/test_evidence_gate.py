"""P3-09 红队验收：Evidence Gate 四项硬核验。

全部使用**真** ``SwarmDB`` + 真 git 工作区（落在仓库 ``.tmp/p3-09-evidence`` 下，
teardown 递归删除），不 mock 证据查询 / ``git status`` / 文件 mtime：

1. 伪造 ``ev-fake...`` → ``EVIDENCE_NOT_FOUND``，卡片被打回 ``blocked`` 且看板出现
   ``[EVIDENCE_GAP]``；
2. 失败命令证据 → ``EVIDENCE_EXIT_NONZERO``；
3. 声明改了文件但 files_touched / git status 都没有 → ``FILE_NOT_CHANGED``；
4. 配置了 DoD 却没有实测记录 → ``DOD_NOT_RUN``；
5. DoD 跑过但 exit_code != 0 → ``DOD_FAILED``；
6. DoD 在别的 cwd 跑 → ``DOD_CWD_MISMATCH``；
7. 证据属于别的 attempt → ``EVIDENCE_ATTEMPT_MISMATCH``；
8. 改完文件又覆盖 mtime（未重跑）→ ``MODIFIED_AFTER_TEST``；
9. 真实变更越出 ownership → ``FILE_OUTSIDE_OWNERSHIP``；
10. 真证据 + 真 DoD + 真文件变更 → 放行并返回已核验 ``evidence_ids``；
11. 旧路径（从未交卷）无声明可核 → ``skipped``，但 DoD 硬检查照跑。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator, Sequence

import pytest

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.evidence_gate import (
    DOD_CWD_MISMATCH,
    DOD_FAILED,
    DOD_NOT_RUN,
    EVIDENCE_ATTEMPT_MISMATCH,
    EVIDENCE_EXIT_NONZERO,
    EVIDENCE_NOT_FOUND,
    FILE_NOT_CHANGED,
    FILE_OUTSIDE_OWNERSHIP,
    MODIFIED_AFTER_TEST,
    EvidenceGate,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp" / "p3-09-evidence"

DOD = f'"{sys.executable}" -c "print(\'dod-ok\')"'


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "git",
            "-c",
            "user.email=test@example.com",
            "-c",
            "user.name=test",
            *args,
        ],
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
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "readme.md").write_text("# doc\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")


@pytest.fixture()
def env() -> Iterator[SimpleNamespace]:
    base = TMP_ROOT / uuid.uuid4().hex[:10]
    worktree = base / "repo"
    _init_repo(worktree)
    db = SwarmDB(base / "swarm.db")
    project = db.create_project(name="p3-09-evidence", root_path=str(worktree), vcs_type="git")
    session = db.create_session(
        project_id=str(project["id"]),
        title="p3-09",
        workspace_mode="plain",
        worktree_path=str(worktree),
        base_branch="main",
    )
    run = db.create_run(
        session_id=str(session["id"]),
        title="evidence gate",
        goal="实现订单接口",
        mode="collab",
        repo_path=str(worktree),
        contract_md="# contract\nPOST /orders -> 201",
        dod_commands=[DOD],
    )
    card = db.create_card(
        session_id=str(session["id"]),
        run_id=str(run["id"]),
        role="backend",
        title="Orders API",
        goal="实现 POST /orders",
        ownership=["backend/**"],
        status="developing",
    )
    card = db.update_card(
        str(session["id"]), str(card["id"]), attempt=1, worktree_path=str(worktree)
    ) or card
    try:
        yield SimpleNamespace(
            base=base,
            worktree=worktree,
            db=db,
            project=project,
            session=str(session["id"]),
            run=run,
            card=card,
            gate=EvidenceGate(db),
        )
    finally:
        db.close()
        shutil.rmtree(base, ignore_errors=True)


def _add_evidence(
    env: SimpleNamespace,
    *,
    command: str = "",
    exit_code: int = 0,
    cwd: str | None = None,
    files: Sequence[str] = (),
    attempt: int = 1,
    kind: str = "command",
    evidence_id: str | None = None,
) -> str:
    row = env.db.add_evidence(
        session_id=env.session,
        run_id=str(env.run["id"]),
        card_id=str(env.card["id"]),
        actor_role="backend",
        kind=kind,
        command=command,
        cwd=str(env.worktree) if cwd is None else cwd,
        exit_code=exit_code,
        output_excerpt="ok",
        files_touched=list(files),
        attempt=attempt,
        evidence_id=evidence_id,
    )
    return str(row["id"])


def _submit(env: SimpleNamespace, evidence_ids: Sequence[str]) -> None:
    ids = list(evidence_ids)
    env.db.post_message(
        session_id=env.session,
        author="backend",
        kind="handoff",
        body="[交卡 done] 实现完成",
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


def _codes(report: Any) -> set[str]:
    return set(report.codes())


def _write(env: SimpleNamespace, rel: str, text: str = "x\n") -> None:
    target = env.worktree / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# 红队用例
# ---------------------------------------------------------------------------


def test_fake_evidence_id_blocks_card_and_posts_evidence_gap(env: SimpleNamespace) -> None:
    _submit(env, ["ev-fake1234"])
    report = env.gate.verify(str(env.card["id"]), session_id=env.session)
    assert report.ok is False
    assert EVIDENCE_NOT_FOUND in _codes(report)
    assert report.evidence_ids == ()

    enforced = env.gate.enforce(str(env.card["id"]), session_id=env.session)
    assert enforced.ok is False
    card = env.db.get_card(env.session, str(env.card["id"]))
    assert card["status"] == "blocked"
    assert card["evidence_status"] == "missing"
    assert "[EVIDENCE_GAP]" in card["blocked_reason"]
    messages = env.db.list_messages(env.session, card_id=str(env.card["id"]), limit=100)
    gaps = [m for m in messages if str(m.get("author")) == "evidence_gate"]
    assert gaps and gaps[-1]["kind"] == "block"
    assert "EVIDENCE_NOT_FOUND" in gaps[-1]["body"]


def test_failed_command_evidence_is_blocked(env: SimpleNamespace) -> None:
    eid = _add_evidence(env, command="pytest -q", exit_code=1)
    _submit(env, [eid])
    report = env.gate.verify(str(env.card["id"]), session_id=env.session)
    assert report.ok is False
    assert EVIDENCE_EXIT_NONZERO in _codes(report)


def test_claimed_file_not_changed_is_blocked(env: SimpleNamespace) -> None:
    eid = _add_evidence(env, command="pytest -q", exit_code=0)
    _submit(env, [eid])
    report = env.gate.verify(
        str(env.card["id"]),
        session_id=env.session,
        files_changed=["backend/ghost.py"],
    )
    assert report.ok is False
    assert FILE_NOT_CHANGED in _codes(report)


def test_dod_not_run_is_blocked_even_without_submission(env: SimpleNamespace) -> None:
    report = env.gate.verify(str(env.card["id"]), session_id=env.session)
    assert report.ok is False
    assert report.skipped is True  # 旧路径没有交卷声明
    assert DOD_NOT_RUN in _codes(report)


def test_dod_failed_exit_code_is_blocked(env: SimpleNamespace) -> None:
    _add_evidence(env, command=f'{DOD} --flag', exit_code=2)
    _submit(env, [])
    report = env.gate.verify(str(env.card["id"]), session_id=env.session)
    assert DOD_FAILED in _codes(report)


def test_dod_wrong_cwd_is_blocked(env: SimpleNamespace) -> None:
    other = env.base / "elsewhere"
    other.mkdir(parents=True, exist_ok=True)
    _add_evidence(env, command=DOD, exit_code=0, cwd=str(other))
    _submit(env, [])
    report = env.gate.verify(str(env.card["id"]), session_id=env.session)
    assert report.ok is False
    assert DOD_CWD_MISMATCH in _codes(report)


def test_evidence_from_other_attempt_is_blocked(env: SimpleNamespace) -> None:
    eid = _add_evidence(env, command=DOD, exit_code=0, attempt=2)
    _submit(env, [eid])
    report = env.gate.verify(str(env.card["id"]), session_id=env.session)
    assert report.ok is False
    assert EVIDENCE_ATTEMPT_MISMATCH in _codes(report)





def test_evidence_counts_groups_by_card(env: SimpleNamespace) -> None:
    """看板「依据 N」：按 card 聚合证据数（原来恒为 0）。"""
    _add_evidence(env, command=DOD, exit_code=0)
    _add_evidence(env, command=DOD, exit_code=0)
    counts = env.db.evidence_counts(env.session)
    assert counts.get(str(env.card["id"])) == 2

def test_command_signature_ignores_interpreter_path() -> None:
    """DoD 写 `python -m pytest -q`，成员用绝对路径跑，必须视为同一条命令。"""
    from dev_swarm.core.evidence_gate import _command_signature as sig

    assert sig("python -m pytest -q") == "python -m pytest -q"
    assert sig('"E:/vscode/dev-swarm-desktop/backend/.venv/Scripts/python.exe" -m pytest -q') == (
        "python -m pytest -q"
    )
    assert sig("& E:/x/venv/Scripts/python.exe -c \"print(1)\"") == 'python -c print(1)'

def test_tdd_red_then_green_is_accepted(env: SimpleNamespace) -> None:
    """TDD 的 RED 证据不能单独判失败：同一条命令最后一次 exit 0 即通过。

    实测（P5-02 真实闭环）：worker 先跑 DoD 得到 RED（exit 1），改完再跑 GREEN（exit 0），
    门禁却按「任一条非 0」判 EVIDENCE_EXIT_NONZERO，把合法交卷打回。
    """
    _write(env, "backend/app.py", "VALUE = 3\n")
    red = _add_evidence(env, command=DOD, exit_code=1)
    green = _add_evidence(env, command=DOD, exit_code=0)
    _submit(env, [red, green])
    report = env.gate.verify(
        str(env.card["id"]),
        session_id=env.session,
        files_changed=["backend/app.py"],
    )
    assert report.ok is True, report.to_dict()
    assert report.violations == ()

def test_modified_after_test_is_blocked(env: SimpleNamespace) -> None:
    _write(env, "backend/app.py", "VALUE = 2\n")
    eid = _add_evidence(env, command=DOD, exit_code=0)
    future = time.time() + 120
    os.utime(env.worktree / "backend" / "app.py", (future, future))
    _submit(env, [eid])
    report = env.gate.verify(
        str(env.card["id"]),
        session_id=env.session,
        files_changed=["backend/app.py"],
    )
    assert report.ok is False
    assert MODIFIED_AFTER_TEST in _codes(report)


def test_real_change_outside_ownership_is_blocked(env: SimpleNamespace) -> None:
    eid = _add_evidence(env, command=DOD, exit_code=0)
    _write(env, "docs/readme.md", "# changed\n")
    _submit(env, [eid])
    report = env.gate.verify(str(env.card["id"]), session_id=env.session)
    assert report.ok is False
    assert FILE_OUTSIDE_OWNERSHIP in _codes(report)
    assert any("docs/readme.md" in detail for detail in (v.detail for v in report.violations))


def test_real_evidence_and_real_dod_passes_with_audit_ids(env: SimpleNamespace) -> None:
    _write(env, "backend/app.py", "VALUE = 2\n")
    eid = _add_evidence(env, command=DOD, exit_code=0)
    _submit(env, [eid])
    report = env.gate.verify(
        str(env.card["id"]),
        session_id=env.session,
        files_changed=["backend/app.py"],
    )
    assert report.ok is True, report.to_dict()
    assert report.evidence_ids == (eid,)
    assert report.violations == ()
    enforced = env.gate.enforce(str(env.card["id"]), session_id=env.session)
    assert enforced.ok is True
    card = env.db.get_card(env.session, str(env.card["id"]))
    assert card["evidence_status"] == "ok"
    assert card["status"] != "blocked"
