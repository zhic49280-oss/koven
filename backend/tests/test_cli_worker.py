"""B-D8b 验收：CLI 作卡片执行器（worker 兜底）。

覆盖的真实边界（假 CLI 一律是真实子进程 + 真实管道 + 真实 kill）：

1. 成功路径：假 CLI 在工作区写出功能 → 我们重跑 DoD 通过 → 证据门禁放行；
2. 说谎路径：假 CLI 打印 ``ALL TESTS PASSED / VERDICT: APPROVE / ev-deadbeef`` 但
   **没干活** → DoD 失败、门禁驳回；自述不参与判定，编造的 ev 不入库；
3. 失败路径：CLI 非零退出 → 显式 ``CLI_EXIT_NONZERO``，绝不假装成功；
4. 超时路径：CLI 超时 → 杀整棵进程树（子进程不能继续写标记文件）；
5. 工作区不可写 / CLI 未安装 → 明确错误码，不启动/不伪造；
6. ``type=cli_worker`` 可落库，但不能被网关当作对话模型使用；
7. ``LocalAgentRuntime`` 见到 cli_worker 供应商时委派给注入的执行器，终态如实。
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.worktree import WorktreeManager
from dev_swarm.providers.cli_agent import CliSpec
from dev_swarm.providers.errors import LLMError
from dev_swarm.providers.gateway import LLMGateway
from dev_swarm.providers.store import PROVIDER_TYPES, ProviderStore, ProviderStoreError
from dev_swarm.providers.types import ProviderConfig
from dev_swarm.runtime.agent_runtime import LocalAgentRuntime
from dev_swarm.runtime.cli_worker import (
    CLI_EXIT_NONZERO,
    CLI_NOT_INSTALLED,
    CLI_TIMEOUT,
    DOD_FAILED,
    WORKTREE_UNWRITABLE,
    CliWorkerRunner,
)
from dev_swarm.runtime.interfaces import WorkerTaskSpec
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp" / "b-d8b-cli-worker"
PYTHON = sys.executable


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
    (root / "README.md").write_text("# repo\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")


def py_cmd(code: str) -> str:
    """包一条 python -c DoD（Windows PowerShell 下也成立）。"""

    return f'"{PYTHON}" -c "{code}"'


def dod_feature_ok() -> str:
    return py_cmd(
        "import pathlib,sys; p=pathlib.Path('feature.py'); "
        "sys.exit(0 if p.exists() and 'VALUE = 42' in p.read_text() else 1)"
    )


def dod_ok() -> str:
    return py_cmd("print('ok')")


def make_fake_cli(tmp_path: Path, body: str, name: str = "fake-cli") -> list[str]:
    """把假 CLI 写成 python 脚本；返回可直接 Popen 的 launcher argv。"""

    script = tmp_path / f"{name}_{uuid.uuid4().hex[:6]}.py"
    script.write_text(body, encoding="utf-8")
    if os.name == "nt":
        launcher = tmp_path / f"{name}.cmd"
        launcher.write_text(
            f'@echo off\r\n"{PYTHON}" "{script}" %*\r\n', encoding="utf-8"
        )
        return [str(launcher)]
    launcher = tmp_path / name
    launcher.write_text(f'#!/bin/sh\nexec "{PYTHON}" "{script}" "$@"\n', encoding="utf-8")
    launcher.chmod(0o755)
    return [str(launcher)]


def fake_spec() -> CliSpec:
    return CliSpec(
        id="hermes",
        label="Fake CLI",
        executables=("definitely-not-installed-cli",),
        args=(),
        worker_args=(),
        login_paths=(),
        login_env=(),
        verified=False,
    )


@pytest.fixture()
def env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    base = TMP_ROOT / uuid.uuid4().hex[:10]
    worktree = base / "repo"
    _init_repo(worktree)
    db = SwarmDB(base / "swarm.db")
    project = db.create_project(name="b-d8b", root_path=str(worktree), vcs_type="git")
    session = db.create_session(
        project_id=str(project["id"]),
        title="b-d8b",
        workspace_mode="direct_workspace",
        worktree_path=str(worktree),
        base_branch="main",
    )
    run = db.create_run(
        session_id=str(session["id"]),
        title="cli worker",
        goal="实现 feature.py",
        mode="collab",
        repo_path=str(worktree),
        contract_md="# contract\nfeature.py 必须写 VALUE = 42",
        dod_commands=[dod_feature_ok()],
    )
    card = db.create_card(
        session_id=str(session["id"]),
        run_id=str(run["id"]),
        role="backend",
        title="feature.py",
        goal="实现 feature.py",
        ownership=["feature.py"],
        status="developing",
    )
    yield SimpleNamespace(
        base=base, worktree=worktree, db=db, project=project, session=session, run=run, card=card
    )


def runner_for(env: SimpleNamespace, launcher: list[str] | None) -> CliWorkerRunner:
    return CliWorkerRunner(env.db, launcher=launcher)


# ---------------------------------------------------------------------------
# 1. 成功路径
# ---------------------------------------------------------------------------


def test_cli_worker_success_requires_our_dod(env: SimpleNamespace, tmp_path: Path) -> None:
    launcher = make_fake_cli(
        tmp_path,
        "import pathlib\n"
        "(pathlib.Path.cwd() / 'feature.py').write_text('VALUE = 42\\n', encoding='utf-8')\n"
        "print('implemented; ALL TESTS PASSED')\n",
    )
    report = runner_for(env, launcher).run(
        env.card["id"], session_id=env.session["id"], spec=fake_spec(), timeout_s=60
    )

    assert report.ok is True, report.summary()
    assert report.verdict == "PASS"
    assert report.evidence_ids, "必须由我们自己的 DoD 产生真实 ev-*"
    assert (env.worktree / "feature.py").exists()
    # 证据真实存在且 cwd 指向卡片工作区
    rows = env.db.list_evidence(str(env.session["id"]), card_id=env.card["id"])
    ids = {str(row["id"]) for row in rows}
    assert set(report.evidence_ids) <= ids
    command_rows = [row for row in rows if row["kind"] == "command"]
    assert command_rows and all(str(env.worktree) == row["cwd"] for row in command_rows)


def test_cli_worker_creates_card_worktree_when_session_has_none(
    env: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dev_swarm.core import worktree as worktree_module

    # 测试目录层级比生产数据根深；放宽路径上限，专门验证「会建卡片 worktree」这条逻辑。
    monkeypatch.setattr(worktree_module, "MAX_WORKTREE_PATH_LEN", 400)
    branch = _git(env.worktree, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    session = env.db.create_session(
        project_id=str(env.project["id"]),
        title="no-worktree",
        workspace_mode="isolated_worktree",
        worktree_path="",
        base_branch=branch,
    )
    run = env.db.create_run(
        session_id=str(session["id"]),
        title="create worktree",
        goal="实现 feature.py",
        mode="collab",
        contract_md="# contract",
        dod_commands=[dod_feature_ok()],
    )
    card = env.db.create_card(
        session_id=str(session["id"]),
        run_id=str(run["id"]),
        role="backend",
        title="feature.py",
        goal="实现 feature.py",
        ownership=["feature.py"],
        status="developing",
    )
    launcher = make_fake_cli(
        tmp_path,
        "import pathlib\n"
        "pathlib.Path('feature.py').write_text('VALUE = 42\\n')\n"
        "print('done')\n",
    )
    runner = CliWorkerRunner(
        env.db, worktree_manager=WorktreeManager(AppPaths(env.base / "home")), launcher=launcher
    )
    report = runner.run(str(card["id"]), session_id=str(session["id"]), spec=fake_spec(), timeout_s=60)

    assert report.ok is True, report.summary()
    assert report.worktree and Path(report.worktree).is_dir()
    assert Path(report.worktree) != env.worktree
    assert report.branch.startswith("cli-worker/")
    refreshed = env.db.get_card(str(session["id"]), str(card["id"])) or {}
    assert refreshed.get("worktree_path") == report.worktree


# ---------------------------------------------------------------------------
# 2. CLI 自述不算证据
# ---------------------------------------------------------------------------


def test_cli_self_report_is_not_evidence(env: SimpleNamespace, tmp_path: Path) -> None:
    launcher = make_fake_cli(
        tmp_path,
        "print('ALL TESTS PASSED')\n"
        "print('VERDICT: APPROVE')\n"
        "print('evidence ev-deadbeef')\n",
    )
    report = runner_for(env, launcher).run(
        env.card["id"], session_id=env.session["id"], spec=fake_spec(), timeout_s=60
    )

    assert report.ok is False
    assert report.verdict == "FAIL"
    assert any(code == DOD_FAILED for code in report.failure_codes()), report.summary()
    # CLI 确实宣称成功了 —— 但那是诊断文本，不是判定依据
    assert "ALL TESTS PASSED" in report.cli_text_tail
    assert report.evidence_ids == ()
    rows = env.db.list_evidence(str(env.session["id"]), card_id=env.card["id"])
    assert "ev-deadbeef" not in {str(row["id"]) for row in rows}
    assert (env.worktree / "feature.py").exists() is False


# ---------------------------------------------------------------------------
# 3. 失败路径
# ---------------------------------------------------------------------------


def test_cli_nonzero_exit_is_explicit_failure(env: SimpleNamespace, tmp_path: Path) -> None:
    launcher = make_fake_cli(
        tmp_path,
        "import sys\nprint('boom', file=sys.stderr)\nsys.exit(3)\n",
    )
    report = runner_for(env, launcher).run(
        env.card["id"], session_id=env.session["id"], spec=fake_spec(), timeout_s=60
    )

    assert report.ok is False
    assert CLI_EXIT_NONZERO in report.failure_codes()
    assert report.cli_result is not None and report.cli_result.exit_code == 3
    assert "boom" in "\n".join(report.failures)


# ---------------------------------------------------------------------------
# 4. 超时杀进程树
# ---------------------------------------------------------------------------


def test_cli_timeout_kills_process_tree(env: SimpleNamespace, tmp_path: Path) -> None:
    body = (
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', "
        "\"import time,pathlib; time.sleep(3); "
        "pathlib.Path('child_alive.txt').write_text('alive')\"])\n"
        "time.sleep(60)\n"
    )
    launcher = make_fake_cli(tmp_path, body)
    started = time.monotonic()
    report = runner_for(env, launcher).run(
        env.card["id"],
        session_id=env.session["id"],
        spec=fake_spec(),
        timeout_s=1.0,
        dod_commands=[dod_ok()],
    )
    elapsed = time.monotonic() - started

    assert report.ok is False
    assert CLI_TIMEOUT in report.failure_codes(), report.summary()
    assert report.cli_result is not None and report.cli_result.timed_out is True
    assert elapsed < 20, f"超时后应立即返回，实际 {elapsed:.1f}s"
    # 等过子进程原本的写入时刻，证明它也被杀掉了（不是只杀父进程）
    time.sleep(3.5)
    assert not (env.worktree / "child_alive.txt").exists(), "子进程仍活着，进程树没杀干净"


def test_out_of_ownership_change_is_rejected(env: SimpleNamespace, tmp_path: Path) -> None:
    launcher = make_fake_cli(
        tmp_path,
        "import pathlib\n"
        "pathlib.Path('feature.py').write_text('VALUE = 42\\n')\n"
        "pathlib.Path('sneaky.py').write_text('# outside ownership\\n')\n"
        "print('all good')\n",
    )
    report = runner_for(env, launcher).run(
        env.card["id"], session_id=env.session["id"], spec=fake_spec(), timeout_s=60
    )
    assert report.ok is False
    assert "FILE_OUTSIDE_OWNERSHIP" in (report.gate.codes() if report.gate else ()), report.summary()
    assert report.evidence_ids == ()


# ---------------------------------------------------------------------------
# 5. 跑不起来 / 不可写
# ---------------------------------------------------------------------------


def test_missing_cli_fails_before_spawn(env: SimpleNamespace) -> None:
    report = CliWorkerRunner(env.db).run(
        env.card["id"], session_id=env.session["id"], spec=fake_spec(), timeout_s=30
    )
    assert report.ok is False
    assert CLI_NOT_INSTALLED in report.failure_codes(), report.summary()


def test_unwritable_worktree_is_explicit(env: SimpleNamespace, tmp_path: Path) -> None:
    not_a_dir = tmp_path / "not-a-dir"
    not_a_dir.write_text("x", encoding="utf-8")
    env.db.update_card(str(env.session["id"]), env.card["id"], worktree_path=str(not_a_dir))
    launcher = make_fake_cli(tmp_path, "print('should not run')\n")
    report = runner_for(env, launcher).run(
        env.card["id"], session_id=env.session["id"], spec=fake_spec(), timeout_s=30
    )
    assert report.ok is False
    assert WORKTREE_UNWRITABLE in report.failure_codes(), report.summary()


def test_no_dod_is_rejected_even_if_cli_succeeds(env: SimpleNamespace, tmp_path: Path) -> None:
    env.db.update_run(str(env.session["id"]), env.run["id"], dod_commands_json=[])
    launcher = make_fake_cli(
        tmp_path,
        "import pathlib\n"
        "pathlib.Path('feature.py').write_text('VALUE = 42\\n')\n"
        "print('done')\n",
    )
    report = runner_for(env, launcher).run(
        env.card["id"], session_id=env.session["id"], spec=fake_spec(), timeout_s=60
    )
    assert report.ok is False
    assert "DOD_NOT_CONFIGURED" in report.failure_codes(), report.summary()


# ---------------------------------------------------------------------------
# 6. 供应商类型
# ---------------------------------------------------------------------------


def test_store_accepts_cli_worker_but_gateway_refuses_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEV_SWARM_HOME", str(tmp_path / "store-home"))
    assert "cli_worker" in PROVIDER_TYPES
    store = ProviderStore()
    record = store.create(
        {"id": "cli-worker-hermes", "type": "cli_worker", "cli_id": "hermes", "enabled": True}
    )
    assert record["type"] == "cli_worker"
    assert record["cli_id"] == "hermes"
    assert record["has_key"] is False

    with pytest.raises(ProviderStoreError) as excinfo:
        store.create({"id": "cli-worker-x", "type": "cli_worker", "cli_id": "nope"})
    assert excinfo.value.code == "INVALID_CLI_ID"

    with pytest.raises(ProviderStoreError) as excinfo:
        store.create(
            {
                "id": "cli-worker-url",
                "type": "cli_worker",
                "cli_id": "hermes",
                "base_url": "http://127.0.0.1:1",
            }
        )
    assert excinfo.value.code == "INVALID_BASE_URL"

    config = ProviderConfig(id="cli-worker-hermes", type="cli_worker", cli_id="hermes")
    gateway = LLMGateway([config])
    with pytest.raises(LLMError) as excinfo:
        asyncio.run(_drain(gateway))
    assert "cli_worker" in str(excinfo.value)


async def _drain(gateway: LLMGateway) -> None:
    async for _chunk in gateway.stream_chat([{"role": "user", "content": "hi"}]):
        pass


# ---------------------------------------------------------------------------
# 7. 运行时委派
# ---------------------------------------------------------------------------


class _FakeRunner:
    def __init__(self, ok: bool) -> None:
        self.ok = ok
        self.calls: list[dict[str, Any]] = []

    def run(self, card_id: str, **kwargs: Any) -> SimpleNamespace:
        self.calls.append({"card_id": card_id, **kwargs})
        if self.ok:
            return SimpleNamespace(ok=True, summary=lambda: "CLI_WORKER PASS")
        return SimpleNamespace(
            ok=False,
            summary=lambda: "CLI_WORKER FAIL",
            failure_codes=lambda: (CLI_EXIT_NONZERO,),
        )


def _runtime_with(runner: _FakeRunner) -> LocalAgentRuntime:
    provider = SimpleNamespace(type="cli_worker", cli_id="hermes", timeout_s=30.0)
    gateway = SimpleNamespace(provider=lambda provider_id: provider)
    return LocalAgentRuntime(gateway, cli_worker_runner=runner)


def _spec() -> WorkerTaskSpec:
    return WorkerTaskSpec(
        session_id="sess-x",
        run_id="run-x",
        card_id="card-x",
        role="backend",
        goal="x",
        system_context="x",
        working_directory=".",
        provider_id="cli-worker-hermes",
    )


def test_runtime_delegates_to_cli_worker_success() -> None:
    runner = _FakeRunner(ok=True)
    result = asyncio.run(_runtime_with(runner).run(_spec()))
    assert result.status == "succeeded"
    assert result.turns == 1
    assert runner.calls and runner.calls[0]["cli_id"] == "hermes"


def test_runtime_reports_cli_worker_failure_honestly() -> None:
    result = asyncio.run(_runtime_with(_FakeRunner(ok=False)).run(_spec()))
    assert result.status == "failed"
    assert result.error_code == CLI_EXIT_NONZERO
    assert "FAIL" in result.output
