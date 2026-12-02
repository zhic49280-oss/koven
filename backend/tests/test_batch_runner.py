"""P3-04 / A-006 验收：``batch`` 执行器（无 worktree / 无 verifier / 无 merge / 无 UI）。

全部真 SQLite + ``FakeAgentRuntime``：
1. 不建 worktree（卡片 ``worktree_path`` 全空、session 为 plain）；
2. 不启动 verifier、不入 merge queue；
3. 结果写 ``runs`` / ``cards`` / ``evidence_records``；
4. 单卡失败不拖垮整批；
5. 策略表被改动（例如 batch 要求 verifier）时执行器硬拒；
6. CLI ``python -m dev_swarm.cli run --mode batch`` 真实可跑（``--dry-run`` 模式验证计划）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Iterator

import pytest

from dev_swarm.core.batch_runner import BatchItem, BatchPolicyError, BatchRunner
from dev_swarm.core.db import SwarmDB
from dev_swarm.core.mode_policy import policy_for
from dev_swarm.schemas import RunMode
from dev_swarm.storage.paths import AppPaths

from fakes import FakeAgentRuntime
from orchestrator_support import make_orchestrator, make_project_session, open_db

REPO_ROOT = Path(__file__).resolve().parents[2]
ITEMS = [
    BatchItem(title="Import page 1", goal="parse page 1", role="backend"),
    BatchItem(title="Import page 2", goal="parse page 2", role="backend"),
    BatchItem(title="Import page 3", goal="parse page 3", role="researcher"),
]


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    home = tmp_path / "home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(home))
    db = open_db(home)
    runtime = FakeAgentRuntime(project_id="proj-batch")
    root = tmp_path / "repo"
    root.mkdir()
    ctx = make_project_session(db, root, workspace_mode="plain")
    orch = make_orchestrator(db, runtime, home=home, repo_root=str(root))
    runner = BatchRunner(
        orch,
        db,
        session_id=str(ctx["session"]["id"]),
        title="nightly import",
        goal="import all pages",
        repo_root=str(root),
    )
    try:
        yield SimpleNamespace(
            db=db, runtime=runtime, orch=orch, runner=runner, session=str(ctx["session"]["id"]),
            project=ctx["project"], root=root, home=home,
        )
    finally:
        db.close()


async def test_batch_does_not_create_worktrees(env: SimpleNamespace) -> None:
    summary = await env.runner.run(ITEMS)

    assert summary["ok"] is True and summary["mode"] == "batch"
    assert summary["policy"] == {
        "isolated_worktree": False,
        "requires_verifier": False,
        "requires_merge": False,
        "requires_ui": False,
    }
    cards = env.db.list_cards(env.session, run_id=summary["run_id"])
    assert len(cards) == 3
    assert {str(card["worktree_path"]) for card in cards} == {""}
    assert summary["worktrees"] == ["", "", ""]
    assert (env.db.get_session(env.session) or {})["workspace_mode"] == "plain"
    # 所有子成员的 working_directory 都是项目根，不是 wt 目录
    assert {spec.working_directory for spec in env.runtime.run_specs} == {str(env.root)}


async def test_batch_never_launches_verifier_and_never_enqueues_merge(env: SimpleNamespace) -> None:
    summary = await env.runner.run(ITEMS)

    assert env.runtime.run_specs and all(spec.worker_role == "developer" for spec in env.runtime.run_specs)
    assert summary["merge_rows"] == 0
    assert env.db.list_merge_items(session_id=env.session) == []
    # 单卡串行：每个 wave 只派 1 张
    assert [item["wave"] for item in summary["items"]] == [1, 2, 3]


async def test_batch_persists_runs_cards_and_evidence(env: SimpleNamespace) -> None:
    summary = await env.runner.run(ITEMS)

    run = env.db.get_run(env.session, summary["run_id"])
    assert run is not None and run["mode"] == "batch" and run["phase"] == "completed"
    cards = env.db.list_cards(env.session, run_id=summary["run_id"])
    assert [str(card["status"]) for card in cards] == ["done", "done", "done"]
    evidence = env.db.list_evidence(env.session, limit=100)
    assert len(evidence) == 3
    assert {row["kind"] for row in evidence} == {"worker_result"}
    assert all(row["run_id"] == summary["run_id"] for row in evidence)
    assert summary["evidence_rows"] == 3 and summary["done"] == 3 and summary["failed"] == 0


async def test_single_card_failure_does_not_abort_batch(env: SimpleNamespace) -> None:
    planned = env.runner.plan(ITEMS)
    cards = planned["cards"]
    env.runtime.set_result(str(cards[1]["id"]), _failed_result())

    summary = await env.runner.run(ITEMS, planned=planned)

    assert summary["ok"] is False
    assert summary["done"] == 2 and summary["failed"] == 1
    statuses = [item["status"] for item in summary["items"]]
    assert statuses == ["done", "blocked", "done"]
    assert "boom" in summary["items"][1]["blocked_reason"]
    # 后续条目仍然真实执行
    assert len(env.runtime.run_specs) == 3
    assert env.db.get_run(env.session, summary["run_id"])["phase"] == "completed"


def _failed_result():
    from dev_swarm.runtime.interfaces import WorkerResult

    return WorkerResult(status="failed", turns=0, tokens=0, error_code="IMPORT_PARSE_ERROR", output="boom: page 2 unparsable")


def test_batch_guard_rejects_policy_drift() -> None:
    batch = policy_for(RunMode.batch)
    BatchRunner._assert_policy(batch)  # 当前策略合法
    with pytest.raises(BatchPolicyError):
        BatchRunner._assert_policy(policy_for(RunMode.goal))


def test_cli_batch_dry_run_builds_plan(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    items_path = tmp_path / "items.json"
    items_path.write_text(
        json.dumps([{"title": "page 1", "goal": "parse page 1", "role": "backend"}], ensure_ascii=False),
        encoding="utf-8",
    )
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "backend")}
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "dev_swarm.cli",
            "run",
            "--mode",
            "batch",
            "--project",
            str(project),
            "--items",
            str(items_path),
            "--home",
            str(tmp_path / "home"),
            "--dry-run",
            "--json",
        ],
        cwd=str(REPO_ROOT / "backend"),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["ok"] is True and payload["dry_run"] is True and payload["mode"] == "batch"
    assert payload["worktree_required"] is False
    assert [(row[0], row[1], row[2]) for row in payload["cards"]] == [(1, "backend", "page 1")]
    # 计划已真实落库
    db = SwarmDB(AppPaths(str(tmp_path / "home")).db_path)
    try:
        runs = db.list_all_runs()
        assert len(runs) == 1 and runs[0]["mode"] == "batch"
        assert db.list_cards(runs[0]["session_id"], run_id=runs[0]["id"])[0]["title"] == "page 1"
    finally:
        db.close()
