"""P5-01 全链路故障注入与红队矩阵（真 DB + 真文件 + 真子进程）。

覆盖七类故障，每个用例都同时断言**可恢复性**与**无残留**（进程 / 锁 / 临时文件 /
git worktree），不允许只断言「没抛异常」：

1. 进程被杀：worker 在工具执行中途被真实 SIGKILL → 卡片 ``interrupted``、Run
   ``paused``、僵尸锁被启动对账释放；原子写中断时目标文件保持旧内容；
2. LLM 故障：429 → ``RATE_LIMITED`` + 有界退避；超时 → ``NETWORK_TIMEOUT``
   （即 LLM_TIMEOUT）；非法 JSON → ``MALFORMED_STREAM`` 且不写坏卡；
3. DB 锁：另一连接持写锁 → 写操作在 busy_timeout 内抛 ``database is locked``，
   释放后可继续写，事务不残留；
4. MCP 崩溃：stdio server 中途 ``os._exit`` → 结构化 ``MCPProcessExited``，
   后续调用明确失败、无僵尸，重新拉起可恢复；
5. 并发同文件：两个 worktree 会话改同一路径 → 串行 Merge Queue 检测 rebase
   冲突并 abort，双方文件与主分支均无损、无 staging 残留；
6. 写中断：``os.replace`` 抛错 → 目标保持旧内容、无 0 字节文件、临时文件被清理；
7. 五层防幻觉端到端：伪造 ``ev-*`` / 未跑 DoD / 非 0 退出 / 文件未变更 /
   attempt 错配 → ``EVIDENCE_*`` / ``DOD_NOT_RUN`` / ``FILE_NOT_CHANGED`` 拦截；
   Verifier 白纸 prompt 不含开发者隐藏事实。

所有测试数据都在 ``--basetemp``（建议 ``./.tmp/pytest``）下；用例结束前显式
``git worktree prune``、杀净子进程并断言锁表为空。
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterator, Mapping, Sequence

import httpx
import pytest

from koven.core.db import SwarmDB
from koven.core.evidence_gate import (
    DOD_NOT_RUN,
    EVIDENCE_ATTEMPT_MISMATCH,
    EVIDENCE_EXIT_NONZERO,
    EVIDENCE_MISSING,
    EVIDENCE_NOT_FOUND,
    FILE_NOT_CHANGED,
    EvidenceGate,
)
from koven.core.lock_manager import LockManager, pid_is_alive
from koven.core.merge_queue import MergeQueue
from koven.integrations.mcp_client import (
    MCPClient,
    MCPClientError,
    MCPProcessError,
    MCPProcessExited,
    MCPProtocolError,
    MCPTimeoutError,
)
from koven.providers.errors import LLMError, LLMErrorCode
from koven.providers.gateway import LLMGateway
from koven.providers.types import NormalizedChunk, ProviderConfig
from koven.runtime.interfaces import WorkerTaskSpec
from koven.runtime.verifier_flow import VerifierFlow
from koven.runtime.worker_loop import LocalWorkerLoop, WorkerBudget
from koven.tools import builtin_tools
from koven.tools.base import ToolContext, ToolError

REPO_ROOT = Path(__file__).resolve().parents[2]
PYTHON = sys.executable
GIT = ("git", "--no-optional-locks", "-c", "core.longpaths=true")
DOD = f'"{PYTHON}" -c "print(123)"'
CRASH_MCP_SERVER = Path(__file__).resolve().parent / "fixtures" / "crash_mcp_server.py"

#: 卡片的验收口径写「LLM_TIMEOUT」，代码里的归一化枚举名是 ``NETWORK_TIMEOUT``。
LLM_TIMEOUT = LLMErrorCode.NETWORK_TIMEOUT


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------


def _git(cwd: Path, *args: str) -> str:
    completed = _git_allow(cwd, *args)
    assert completed.returncode == 0, f"git {' '.join(args)} 失败：{completed.stderr or completed.stdout}"
    return completed.stdout.strip()


def _git_allow(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*GIT, *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )


def _init_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=False)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "p5-01@example.com")
    _git(root, "config", "user.name", "P5-01 Fault Test")
    _git(root, "config", "commit.gpgsign", "false")
    (root / "README.md").write_text("# p5-01 fixture\n", encoding="utf-8")
    (root / "shared.py").write_text("VALUE = 0\n", encoding="utf-8")
    (root / "backend").mkdir(parents=True, exist_ok=True)
    (root / "backend" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _new_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    git: bool = True,
) -> SimpleNamespace:
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(home))
    root = tmp_path / ("repo" if git else "plain")
    if git:
        _init_repo(root)
    else:
        root.mkdir(parents=True, exist_ok=True)
        (root / "notes.txt").write_text("plain workspace\n", encoding="utf-8")
    db = SwarmDB(tmp_path / "db" / "swarm.db")
    project = db.create_project(
        name="p5-01",
        root_path=str(root),
        vcs_type="git" if git else "plain",
    )
    return SimpleNamespace(home=home, root=root, db=db, project=project)


def _seed(
    env: SimpleNamespace,
    *,
    workspace_mode: str = "readonly_head",
    worktree_path: str | None = None,
    contract: str = "# contract\nPOST /orders -> 201\n",
    dod: Sequence[str] | None = None,
    ownership: Sequence[str] = ("backend/**",),
    card_status: str = "contract",
    attempt: int = 1,
    title: str = "p5-01 session",
) -> SimpleNamespace:
    db: SwarmDB = env.db
    session = db.create_session(
        project_id=str(env.project["id"]),
        title=title,
        workspace_mode=workspace_mode,
        worktree_path=str(worktree_path or env.root),
        base_branch="main",
    )
    sid = str(session["id"])
    run = db.create_run(
        session_id=sid,
        title="fault injection run",
        goal="证明故障可恢复且无残留",
        mode="collab",
        repo_path=str(worktree_path or env.root),
        contract_md=contract,
        dod_commands=list(dod or []),
        phase="planning",
    )
    card = db.create_card(
        session_id=sid,
        run_id=str(run["id"]),
        role="backend",
        title="Fault target card",
        goal="实现 POST /orders",
        ownership=list(ownership),
        status=card_status,
    )
    if attempt != 1 or worktree_path is not None:
        card = db.update_card(
            sid,
            str(card["id"]),
            attempt=int(attempt),
            worktree_path=str(worktree_path or env.root),
        ) or card
    return SimpleNamespace(session=session, session_id=sid, run=run, run_id=str(run["id"]), card=card, card_id=str(card["id"]))


def _wait_for(predicate: Callable[[], bool], timeout: float = 15.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def _pid_alive(pid: int) -> bool:
    """与生产 ``LockManager`` 同语义的进程存活探测（Windows 用 OpenProcess）。"""
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    process_query_limited_information = 0x1000
    still_active = 259
    handle = kernel32.OpenProcess(process_query_limited_information, False, int(pid))
    if not handle:
        return False
    code = ctypes.c_ulong()
    try:
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return bool(ok) and code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def _kill_tree(pid: int) -> None:
    """真实杀进程树（Windows ``taskkill /T /F``，POSIX SIGKILL）。"""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
            capture_output=True,
            timeout=30,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return
    try:
        os.kill(int(pid), 9)
    except OSError:
        pass


def _tmpwrite_files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*.tmpwrite") if path.is_file())


# ---------------------------------------------------------------------------
# 真子进程 worker（被 SIGKILL 的目标）
# ---------------------------------------------------------------------------

_FAULT_CHILD = r'''
"""被父测试 SIGKILL 的真实 worker 子进程（真 DB + 真文件）。"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--backend", required=True)
parser.add_argument("--db", required=True)
parser.add_argument("--project", required=True)
parser.add_argument("--session", required=True)
parser.add_argument("--run", required=True)
parser.add_argument("--card", required=True)
parser.add_argument("--mode", choices=("tool", "atomic"), default="tool")
parser.add_argument("--marker", required=True)
parser.add_argument("--pidfile", required=True)
parser.add_argument("--target", default="")
args = parser.parse_args()

sys.path.insert(0, args.backend)
from koven.core.db import SwarmDB            # noqa: E402
from koven.core.lock_manager import LockManager  # noqa: E402

db = SwarmDB(args.db)
LockManager(db).acquire(
    args.session,
    "isolated_worktree",
    os.getpid(),
    0.0,  # ttl=0：只能靠 owner_pid 死亡回收，模拟最坏情况
    project_id=args.project,
    resource_key=args.project,
    run_id=args.run,
    card_id=args.card,
    meta={"phase": "tool_execution"},
)
db.update_card(args.session, args.card, status="developing", subagent_id="wk_killed")
db.update_run(args.session, args.run, phase="running")

Path(args.pidfile).write_text(str(os.getpid()), encoding="ascii")

if args.mode == "atomic":
    target = Path(args.target)
    # 与 builtin_tools._atomic_write 相同的落盘形态：同目录临时文件 + os.replace。
    staged = target.parent / f".{target.name}.{os.getpid()}.tmpwrite"
    with staged.open("wb") as handle:
        handle.write(b"VALUE = 2  # half-written, replace never happened\n")
        handle.flush()
        os.fsync(handle.fileno())

Path(args.marker).write_text("ready", encoding="ascii")
time.sleep(180)
'''


def _write_fault_child(tmp_path: Path) -> Path:
    script = tmp_path / "fault_child.py"
    script.write_text(textwrap.dedent(_FAULT_CHILD), encoding="utf-8")
    return script


def _spawn_fault_child(
    tmp_path: Path,
    env: SimpleNamespace,
    ctx: SimpleNamespace,
    *,
    mode: str,
    target: Path | None = None,
) -> tuple[subprocess.Popen[bytes], Path, Path, Any]:
    script = _write_fault_child(tmp_path)
    marker = tmp_path / f"{mode}.ready"
    pidfile = tmp_path / f"{mode}.pid"
    log = (tmp_path / f"{mode}.log").open("wb")
    child_env = os.environ.copy()
    # 子进程必须用**本工作树**的 ``backend`` 目录，而不是 editable 安装指到的仓库
    # （在 worktree 里跑测试时两者可能不是同一份代码，迁移版本会对不上）。
    backend_root = REPO_ROOT / "backend"
    child_env["PYTHONPATH"] = str(backend_root) + os.pathsep + child_env.get("PYTHONPATH", "")
    proc = subprocess.Popen(
        [
            PYTHON,
            str(script),
            "--backend",
            str(backend_root),
            "--db",
            str(env.db.db_path),
            "--project",
            str(env.project["id"]),
            "--session",
            ctx.session_id,
            "--run",
            ctx.run_id,
            "--card",
            ctx.card_id,
            "--mode",
            mode,
            "--marker",
            str(marker),
            "--pidfile",
            str(pidfile),
            "--target",
            str(target or ""),
        ],
        cwd=str(REPO_ROOT),
        env=child_env,
        stdout=log,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
    )
    return proc, marker, pidfile, log


# ---------------------------------------------------------------------------
# LLM 测试替身
# ---------------------------------------------------------------------------


def _provider(**extra: Any) -> ProviderConfig:
    payload: dict[str, Any] = {
        "id": "openai-main",
        "type": "openai",
        "base_url": "https://fake.local/v1",
        "default_model": "gpt-test",
        "models": ["gpt-test"],
        "timeout_s": 5.0,
        "input_rate": 1.0,
        "output_rate": 2.0,
    }
    payload.update(extra)
    return ProviderConfig.from_dict(payload)


def _sse_body(events: Sequence[Mapping[str, Any]]) -> bytes:
    return "".join(
        "data: " + json.dumps(dict(event), ensure_ascii=False) + "\n\n" for event in events
    ).encode("utf-8")


_OK_EVENTS = [
    {"choices": [{"delta": {"content": "pong"}}]},
    {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 5, "completion_tokens": 1}},
]


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> tuple[httpx.AsyncClient, list[str]]:
    calls: list[str] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return handler(request)

    return httpx.AsyncClient(transport=httpx.MockTransport(wrapped)), calls


def _sequence_handler(responses: Sequence[httpx.Response | BaseException]) -> Callable[[httpx.Request], httpx.Response]:
    queue: list[httpx.Response | BaseException] = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        if not queue:
            return httpx.Response(500, content=b"exhausted")
        item = queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    return handler


async def _collect(gateway: LLMGateway, session_id: str) -> list[NormalizedChunk]:
    chunks: list[NormalizedChunk] = []
    async for chunk in gateway.stream_chat(
        [{"role": "user", "content": "hi"}], None, session_id=session_id
    ):
        chunks.append(chunk)
    return chunks


# ---------------------------------------------------------------------------
# 1. 进程被杀：工具执行中途 + 原子写中断
# ---------------------------------------------------------------------------


def test_sigkill_worker_mid_tool_marks_interrupted_and_releases_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    ctx = _seed(env, workspace_mode="isolated_worktree")
    proc, marker, pidfile, log = _spawn_fault_child(tmp_path, env, ctx, mode="tool")
    try:
        assert _wait_for(lambda: marker.exists() and pidfile.exists(), 30), "子进程未进入工具执行阶段"
        child_pid = int(pidfile.read_text())
        assert pid_is_alive(child_pid)

        # 故障前：真实遗留了 developing 卡片 + running Run + 僵尸锁。
        assert env.db.get_card(ctx.session_id, ctx.card_id)["status"] == "developing"
        assert env.db.get_run(ctx.session_id, ctx.run_id)["phase"] == "running"
        active = env.db.list_active_locks(str(env.project["id"]))
        assert len(active) == 1 and int(active[0]["owner_pid"]) == child_pid

        _kill_tree(child_pid)
        assert proc.wait(timeout=30) is not None
        assert _wait_for(lambda: not pid_is_alive(child_pid), 15), "SIGKILL 后进程仍存活"
        assert env.db.list_active_locks(str(env.project["id"])), "锁应仍留在库里，等待启动对账清理"

        # 重启对账：这是生产启动路径，不是测试自造的清理。
        reaped = env.db.reconcile_interrupted_on_startup()
        assert reaped == 1
        card = env.db.get_card(ctx.session_id, ctx.card_id)
        assert card["status"] == "interrupted"
        assert env.db.get_run(ctx.session_id, ctx.run_id)["phase"] == "paused"
        assert env.db.list_active_locks(str(env.project["id"])) == []

        messages = env.db.list_messages(ctx.session_id, limit=50)
        assert any(
            str((message.get("meta") or {}).get("reason") or "") == "startup_reconcile"
            for message in messages
        )
        assert env.db.get_session(ctx.session_id)["status"] == "active"

        # 可恢复：interrupted 卡片能重新派发，不需要重建会话。
        revived = env.db.update_card(ctx.session_id, ctx.card_id, status="developing")
        assert revived["status"] == "developing"

        # 无残留：没有第二把锁、没有压缩孤儿锁。
        assert env.db.list_active_locks(str(env.project["id"])) == []
        assert env.db.list_orphan_compaction_runs(older_than_seconds=0) == []
    finally:
        if proc.poll() is None:
            _kill_tree(proc.pid)
            proc.wait(timeout=30)
        log.close()
        env.db.close()
        assert log.closed


def test_sigkill_during_atomic_write_keeps_old_target_and_no_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    ctx = _seed(env, workspace_mode="isolated_worktree")
    target = env.root / "backend" / "app.py"
    old = target.read_text(encoding="utf-8")

    proc, marker, pidfile, log = _spawn_fault_child(tmp_path, env, ctx, mode="atomic", target=target)
    try:
        assert _wait_for(lambda: marker.exists() and pidfile.exists(), 30), "子进程未进入写盘阶段"
        child_pid = int(pidfile.read_text())
        _kill_tree(child_pid)
        proc.wait(timeout=30)
        assert _wait_for(lambda: not pid_is_alive(child_pid), 15)

        # 目标文件仍是完整旧内容：既没有半写，也没有 0 字节。
        assert target.read_text(encoding="utf-8") == old
        assert target.stat().st_size > 0
        assert "half-written" not in target.read_text(encoding="utf-8").lower()

        # 崩溃必然留下同目录临时文件；它是可识别的孤儿，而不是对目标文件的破坏。
        leftovers = _tmpwrite_files(env.root)
        assert len(leftovers) == 1, f"期望 1 个孤儿临时文件，实际 {leftovers}"
        assert b"half-written" in leftovers[0].read_bytes()

        # 后续正常写入使用生产 ``_atomic_write``：目标一次性替换，临时文件自清理。
        builtin_tools._atomic_write(target, b"VALUE = 3\n")
        assert target.read_text(encoding="utf-8") == "VALUE = 3\n"
        assert all(path.stat().st_size > 0 for path in env.root.rglob("*") if path.is_file())
        assert _tmpwrite_files(env.root) == [leftovers[0]]

        # 显式清理孤儿后必须为零；本仓当前**没有**自动清扫器（见汇报的缺陷）。
        leftovers[0].unlink()
        assert _tmpwrite_files(env.root) == []
    finally:
        if proc.poll() is None:
            _kill_tree(proc.pid)
            proc.wait(timeout=30)
        log.close()
        env.db.close()


# ---------------------------------------------------------------------------
# 2. LLM 故障：429 / 超时 / 非法 JSON
# ---------------------------------------------------------------------------


async def test_llm_429_is_rate_limited_bounded_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    ctx = _seed(env)
    delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)
        await asyncio.sleep(0)

    handler = _sequence_handler([httpx.Response(429, json={"error": {"message": "slow down"}}) for _ in range(8)])
    client, calls = _client(handler)
    gateway = LLMGateway(
        [_provider()],
        http_client=client,
        recorder=env.db.add_llm_request,
        sleep=fake_sleep,
        backoff_s=(0.01, 0.02, 0.04),
        max_attempts=3,
    )
    with pytest.raises(LLMError) as caught:
        await _collect(gateway, ctx.session_id)
    assert caught.value.code is LLMErrorCode.RATE_LIMITED

    # 有界：恰好 3 次 HTTP 尝试、2 次退避；绝不无限重试。
    assert len(calls) == 3
    assert len(delays) == 2 and delays == pytest.approx([0.01, 0.02], rel=0.2)
    rows = env.db.list_llm_requests(ctx.session_id)
    assert [row["error_code"] for row in rows] == ["RATE_LIMITED"] * 3
    assert [int(row["attempt_no"]) for row in rows] == [1, 2, 3]
    assert env.db.list_turns(ctx.session_id) == []  # 失败尝试不污染 chat_turns

    # 可恢复：故障消失后同一会话继续调用成功，并新增一条 error_code='' 的台账。
    ok_client, _ = _client(lambda request: httpx.Response(200, content=_sse_body(_OK_EVENTS)))
    ok_gateway = LLMGateway([_provider()], http_client=ok_client, recorder=env.db.add_llm_request)
    chunks = await _collect(ok_gateway, ctx.session_id)
    assert "".join(chunk.text for chunk in chunks if chunk.kind == "text") == "pong"
    rows = env.db.list_llm_requests(ctx.session_id)
    assert len(rows) == 4 and rows[-1]["error_code"] == ""
    await gateway.aclose()
    await ok_gateway.aclose()
    env.db.close()


async def test_llm_timeout_is_bounded_and_maps_to_llm_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    ctx = _seed(env)
    delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)
        await asyncio.sleep(0)

    handler = _sequence_handler([httpx.ReadTimeout("simulated upstream timeout") for _ in range(8)])
    client, calls = _client(handler)
    gateway = LLMGateway(
        [_provider()],
        http_client=client,
        recorder=env.db.add_llm_request,
        sleep=fake_sleep,
        backoff_s=(0.01, 0.02, 0.04),
        max_attempts=3,
    )
    with pytest.raises(LLMError) as caught:
        await _collect(gateway, ctx.session_id)

    # 卡片的 LLM_TIMEOUT 在代码里叫 NETWORK_TIMEOUT；两者必须是同一枚举。
    assert LLM_TIMEOUT is LLMErrorCode.NETWORK_TIMEOUT
    assert caught.value.code is LLM_TIMEOUT
    assert len(calls) == 3 and delays == pytest.approx([0.01, 0.02], rel=0.2)
    rows = env.db.list_llm_requests(ctx.session_id)
    assert [row["error_code"] for row in rows] == ["NETWORK_TIMEOUT"] * 3

    # 超时后可恢复，且没有把失败写进对话历史。
    assert env.db.list_turns(ctx.session_id) == []
    ok_client, _ = _client(lambda request: httpx.Response(200, content=_sse_body(_OK_EVENTS)))
    ok_gateway = LLMGateway([_provider()], http_client=ok_client, recorder=env.db.add_llm_request)
    await _collect(ok_gateway, ctx.session_id)
    assert env.db.list_llm_requests(ctx.session_id)[-1]["error_code"] == ""
    await gateway.aclose()
    await ok_gateway.aclose()
    env.db.close()


async def test_malformed_json_does_not_corrupt_card_and_error_is_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    ctx = _seed(env, card_status="developing")
    before = env.db.get_card(ctx.session_id, ctx.card_id)

    bad_client, calls = _client(lambda request: httpx.Response(200, content=b"data: not-json\n\n"))
    bad_gateway = LLMGateway([_provider()], http_client=bad_client, recorder=env.db.add_llm_request)
    spec = WorkerTaskSpec(
        session_id=ctx.session_id,
        run_id=ctx.run_id,
        card_id=ctx.card_id,
        role="backend",
        goal="实现 POST /orders",
        system_context="system prompt",
        working_directory=str(env.root),
        max_turns=1,
        context_window=100_000,
    )
    loop = LocalWorkerLoop(
        spec,
        bad_gateway,
        worker_id="wk_bad_json",
        budget=WorkerBudget(max_turns=1, timeout_seconds=10, context_window=100_000),
        db=env.db,
    )
    result = await loop.run()

    assert result.status == "failed"
    assert result.error_code == LLMErrorCode.MALFORMED_STREAM.value
    assert len(calls) == 1  # 非法 JSON 不可重试
    rows = env.db.list_llm_requests(ctx.session_id)
    assert len(rows) == 1 and rows[0]["error_code"] == "MALFORMED_STREAM"
    assert env.db.list_turns(ctx.session_id) == []

    after = env.db.get_card(ctx.session_id, ctx.card_id)
    assert after["status"] == before["status"] == "developing"
    assert after["summary"] == before["summary"] == ""
    assert after["evidence_status"] == before["evidence_status"] == "none"

    # 可恢复：同一卡片、同一会话换正常网关后继续跑通。
    ok_client, _ = _client(lambda request: httpx.Response(200, content=_sse_body(_OK_EVENTS)))
    ok_gateway = LLMGateway([_provider()], http_client=ok_client, recorder=env.db.add_llm_request)
    ok_loop = LocalWorkerLoop(
        spec,
        ok_gateway,
        worker_id="wk_recover",
        budget=WorkerBudget(max_turns=1, timeout_seconds=10, context_window=100_000),
        db=env.db,
    )
    recovered = await ok_loop.run()
    assert recovered.status == "succeeded"
    assert env.db.get_card(ctx.session_id, ctx.card_id)["status"] == "developing"
    await bad_gateway.aclose()
    await ok_gateway.aclose()
    env.db.close()


# ---------------------------------------------------------------------------
# 3. DB 写锁：busy_timeout 内明确失败，释放后恢复
# ---------------------------------------------------------------------------


def test_db_write_lock_returns_clear_error_within_timeout_then_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    ctx = _seed(env)
    original_title = env.db.get_session(ctx.session_id)["title"]

    holder = sqlite3.connect(str(env.db.db_path), timeout=1.0, isolation_level=None)
    holder.execute("PRAGMA busy_timeout=5000")
    holder.execute("BEGIN IMMEDIATE")
    try:
        started = time.monotonic()
        with pytest.raises(sqlite3.OperationalError) as caught:
            env.db.update_session(ctx.session_id, title="must-not-land")
        elapsed = time.monotonic() - started
        assert "locked" in str(caught.value).lower()
        # 生产 busy_timeout=5000ms：必须在超时内失败，而不是永久挂起。
        assert 3.0 <= elapsed < 20.0, f"写锁等待 {elapsed:.1f}s，超出 busy_timeout 预期"

        # 事务不残留、行未被半写。
        assert env.db.connection.in_transaction is False
        assert env.db.get_session(ctx.session_id)["title"] == original_title
    finally:
        holder.execute("ROLLBACK")
        holder.close()

    # 锁释放后可恢复：同一连接再写成功，且没有遗留 workspace_locks 行。
    updated = env.db.update_session(ctx.session_id, title="after-lock-release")
    assert updated is not None and updated["title"] == "after-lock-release"
    assert env.db.list_active_locks(str(env.project["id"])) == []
    assert env.db.connection.in_transaction is False
    env.db.close()


# ---------------------------------------------------------------------------
# 4. MCP 崩溃：结构化错误、无僵尸、可重新拉起
# ---------------------------------------------------------------------------


def test_mcp_process_crash_mid_call_returns_structured_error_and_no_zombie(tmp_path: Path) -> None:
    client = MCPClient("crash", PYTHON, [str(CRASH_MCP_SERVER)], timeout_s=3.0)
    client.start()
    pid = client.pid
    assert pid is not None and _pid_alive(pid)
    assert {tool["name"] for tool in client.tools_list()} >= {"echo", "crash"}
    try:
        with pytest.raises(MCPClientError) as caught:
            client.call_tool("crash", {})
        # 结构化进程错误，而不是裸 KeyError/AttributeError/崩栈。
        assert isinstance(caught.value, (MCPProcessExited, MCPProcessError))
        assert "退出" in str(caught.value) or "exit" in str(caught.value).lower()

        assert _wait_for(lambda: not _pid_alive(int(pid)), 15), "MCP 子进程未被回收"
        assert client.is_running() is False
        assert client.process is not None and client.process.poll() is not None

        # 后续调用必须给出明确错误（超时/进程已退出/连接失效），不能挂死或崩栈。
        with pytest.raises(MCPClientError) as second:
            client.call_tool("echo", {"text": "after-crash"})
        assert isinstance(second.value, (MCPProcessExited, MCPProcessError, MCPProtocolError, MCPTimeoutError))
    finally:
        client.close()
        client.close()  # 幂等
        assert client.is_running() is False
        assert not _pid_alive(int(pid))
        assert _wait_for(
            lambda: not any(
                thread.name == "mcp-read-crash" and thread.is_alive()
                for thread in threading.enumerate()
            ),
            5,
        )


def test_mcp_restart_after_crash_is_usable_and_leaves_no_process(tmp_path: Path) -> None:
    first = MCPClient("crash", PYTHON, [str(CRASH_MCP_SERVER)], timeout_s=3.0)
    first.start()
    first_pid = first.pid
    assert first_pid is not None
    with pytest.raises(MCPClientError):
        first.call_tool("crash", {})
    first.close()
    assert not _pid_alive(int(first_pid))

    # 重新拉起：新实例真连、真调用、真关闭，结束后无进程残留。
    second = MCPClient("crash", PYTHON, [str(CRASH_MCP_SERVER)], timeout_s=3.0)
    second.start()
    second_pid = second.pid
    assert second_pid is not None
    try:
        result = second.call_tool("echo", {"text": "restarted"})
        text = " ".join(
            str(block.get("text", ""))
            for block in result.get("content", [])
            if isinstance(block, Mapping)
        )
        assert "echo: restarted" in text
        assert second.is_running() is True
    finally:
        second.close()
    assert not _pid_alive(int(second_pid))
    assert second.process is not None and second.process.poll() is not None


# ---------------------------------------------------------------------------
# 5. 并发同文件：串行 Merge Queue 冲突 abort，双方文件无损
# ---------------------------------------------------------------------------


def test_concurrent_same_file_merge_conflicts_aborts_and_preserves_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    db: SwarmDB = env.db
    root: Path = env.root
    base_sha = _git(root, "rev-parse", "HEAD")

    wt_a = tmp_path / "wt-a"
    wt_b = tmp_path / "wt-b"
    _git(root, "worktree", "add", "-b", "swarm/a", str(wt_a), "main")
    _git(root, "worktree", "add", "-b", "swarm/b", str(wt_b), "main")

    sid_a = str(
        db.create_session(
            project_id=str(env.project["id"]),
            title="session-a",
            workspace_mode="isolated_worktree",
            worktree_path=str(wt_a),
            session_branch="swarm/a",
            base_branch="main",
            base_commit_sha=base_sha,
        )["id"]
    )
    sid_b = str(
        db.create_session(
            project_id=str(env.project["id"]),
            title="session-b",
            workspace_mode="isolated_worktree",
            worktree_path=str(wt_b),
            session_branch="swarm/b",
            base_branch="main",
            base_commit_sha=base_sha,
        )["id"]
    )
    for sid in (sid_a, sid_b):
        db.create_run(
            session_id=sid,
            title="merge run",
            goal="same file edit",
            mode="collab",
            repo_path=str(root),
            phase="running",
        )

    (wt_a / "shared.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(wt_a, "add", "shared.py")
    _git(wt_a, "commit", "-q", "-m", "A: same line")
    (wt_b / "shared.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(wt_b, "add", "shared.py")
    _git(wt_b, "commit", "-q", "-m", "B: same line")

    queue = MergeQueue(db)
    try:
        item_a = queue.enqueue_session_to_base(sid_a)
        merged_a = queue.process(int(item_a["id"]))
        assert merged_a["status"] == "merged"
        assert (root / "shared.py").read_text(encoding="utf-8") == "VALUE = 1\n"

        item_b = queue.enqueue_session_to_base(sid_b)
        conflicted = queue.process(int(item_b["id"]))
        assert conflicted["status"] == "conflict"
        assert "shared.py" in conflicted["conflict_files"]
        assert "rebase --abort" in conflicted["detail"]
        assert conflicted["conflict_snippets"].get("shared.py")

        # 双方工作区文件都未被冲突污染；主分支停在 A 的结果。
        assert (wt_a / "shared.py").read_text(encoding="utf-8") == "VALUE = 1\n"
        assert (wt_b / "shared.py").read_text(encoding="utf-8") == "VALUE = 2\n"
        assert (root / "shared.py").read_text(encoding="utf-8") == "VALUE = 1\n"
        for path in (wt_a / "shared.py", wt_b / "shared.py", root / "shared.py"):
            assert "<<<<<<<" not in path.read_text(encoding="utf-8")

        # 合并锁必须释放：队列不能被一次冲突卡死。
        assert db.list_active_locks(str(env.project["id"])) == []
        entries = [line for line in _git(root, "worktree", "list", "--porcelain").splitlines() if line.startswith("worktree ")]
        assert len(entries) == 3, entries  # root + 两个会话 worktree，无 _merge_staging
        assert not any("_merge_staging" in line for line in entries)
    finally:
        queue.close()
        for wt in (wt_a, wt_b):
            _git_allow(root, "worktree", "remove", "--force", str(wt))
        _git_allow(root, "worktree", "prune")
        remaining = [line for line in _git(root, "worktree", "list", "--porcelain").splitlines() if line.startswith("worktree ")]
        assert len(remaining) == 1, remaining  # 只剩主工作树
        env.db.close()


# ---------------------------------------------------------------------------
# 6. 写中断：os.replace 抛错 → 旧内容保留、无 0 字节、无临时文件
# ---------------------------------------------------------------------------


def test_interrupted_write_keeps_old_content_and_no_zero_byte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    ctx = _seed(env)
    target = env.root / "backend" / "app.py"
    old = target.read_text(encoding="utf-8")

    def boom(src: str, dst: str) -> None:
        raise OSError("simulated disk full during replace")

    monkeypatch.setattr(builtin_tools.os, "replace", boom)
    tool_ctx = ToolContext(
        session_id=ctx.session_id,
        worktree_path=str(env.root),
        repo_root=str(env.root),
        project_id=str(env.project["id"]),
        run_id=ctx.run_id,
        card_id=ctx.card_id,
        role="backend",
        ownership=("backend/**",),
    )
    with pytest.raises(ToolError) as caught:
        builtin_tools._write_file(tool_ctx, {"path": "backend/app.py", "content": "VALUE = 2\n"})
    assert caught.value.code == "WRITE_FAILED"

    assert target.read_text(encoding="utf-8") == old
    assert target.stat().st_size > 0
    assert _tmpwrite_files(env.root) == []  # finally 分支清理了临时文件
    assert not any(path.stat().st_size == 0 for path in env.root.rglob("*") if path.is_file())

    # 可恢复：故障消失后同一工具重写成功，且仍无临时文件残留。
    monkeypatch.undo()
    result = builtin_tools._write_file(tool_ctx, {"path": "backend/app.py", "content": "VALUE = 2\n"})
    assert result.ok is True
    assert target.read_text(encoding="utf-8") == "VALUE = 2\n"
    assert _tmpwrite_files(env.root) == []
    env.db.close()


# ---------------------------------------------------------------------------
# 7. 五层防幻觉端到端：Evidence Gate + 白纸 prompt
# ---------------------------------------------------------------------------


def _add_evidence(
    env: SimpleNamespace,
    ctx: SimpleNamespace,
    *,
    command: str = "",
    exit_code: int | None = 0,
    cwd: str | None = None,
    files: Sequence[str] = (),
    attempt: int = 1,
    kind: str = "command",
) -> str:
    row = env.db.add_evidence(
        session_id=ctx.session_id,
        run_id=ctx.run_id,
        card_id=ctx.card_id,
        actor_role="backend",
        kind=kind,
        command=command,
        cwd=str(cwd if cwd is not None else env.root),
        exit_code=exit_code,
        files_touched=list(files),
        attempt=attempt,
    )
    return str(row["id"])


def test_evidence_gate_blocks_fabricated_id_and_unrun_dod(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    ctx = _seed(env, dod=[DOD], card_status="developing", attempt=1)
    gate = EvidenceGate(env.db)

    report = gate.enforce(
        ctx.card_id,
        session_id=ctx.session_id,
        evidence_ids=["ev-fabricated01"],
        files_changed=[],
    )
    assert report.ok is False
    assert EVIDENCE_NOT_FOUND in report.codes()
    assert DOD_NOT_RUN in report.codes()

    card = env.db.get_card(ctx.session_id, ctx.card_id)
    assert card["status"] == "blocked"
    assert card["evidence_status"] == "missing"
    messages = env.db.list_messages(ctx.session_id, card_id=ctx.card_id, limit=20)
    assert any("[EVIDENCE_GAP]" in str(message.get("body") or "") for message in messages)

    # 可恢复：补交真实 DoD 证据 + 真实文件变更后放行。
    (env.root / "backend" / "app.py").write_text("VALUE = 9\n", encoding="utf-8")
    real_id = _add_evidence(env, ctx, command=DOD, exit_code=0, files=["backend/app.py"])
    env.db.update_card(ctx.session_id, ctx.card_id, status="developing")
    recovered = gate.verify(
        ctx.card_id,
        session_id=ctx.session_id,
        evidence_ids=[real_id],
        files_changed=["backend/app.py"],
    )
    assert recovered.ok is True, recovered.to_dict()
    assert recovered.evidence_ids == (real_id,)
    env.db.close()


def test_evidence_gate_blocks_nonzero_exit_and_preserves_card(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    ctx = _seed(env, dod=[DOD], card_status="developing")
    gate = EvidenceGate(env.db)
    failed_id = _add_evidence(env, ctx, command=DOD, exit_code=1)

    report = gate.verify(
        ctx.card_id,
        session_id=ctx.session_id,
        evidence_ids=[failed_id],
        files_changed=[],
    )
    assert report.ok is False
    assert EVIDENCE_EXIT_NONZERO in report.codes()
    # 失败命令的证据不能被当作已核验 id 返回。
    assert report.evidence_ids == ()
    assert env.db.get_card(ctx.session_id, ctx.card_id)["status"] == "developing"

    # 重跑成功后同一 attempt 可放行。
    ok_id = _add_evidence(env, ctx, command=DOD, exit_code=0)
    passed = gate.verify(ctx.card_id, session_id=ctx.session_id, evidence_ids=[ok_id], files_changed=[])
    assert passed.ok is True
    env.db.close()


def test_evidence_gate_blocks_missing_evidence_declaration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    ctx = _seed(env, dod=[], card_status="developing")
    gate = EvidenceGate(env.db)

    report = gate.verify(ctx.card_id, session_id=ctx.session_id, evidence_ids=[], files_changed=[])
    assert report.ok is False
    assert EVIDENCE_MISSING in report.codes()
    assert report.skipped is False
    assert env.db.get_card(ctx.session_id, ctx.card_id)["status"] == "developing"
    env.db.close()


def test_evidence_gate_blocks_attempt_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    ctx = _seed(env, dod=[], card_status="developing", attempt=2)
    gate = EvidenceGate(env.db)
    stale_id = _add_evidence(env, ctx, command=DOD, exit_code=0, attempt=1)

    report = gate.verify(
        ctx.card_id,
        session_id=ctx.session_id,
        evidence_ids=[stale_id],
        files_changed=[],
    )
    assert report.ok is False
    assert EVIDENCE_ATTEMPT_MISMATCH in report.codes()
    assert report.evidence_ids == ()
    env.db.close()


def test_evidence_gate_blocks_unchanged_file_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    ctx = _seed(env, dod=[], card_status="developing")
    gate = EvidenceGate(env.db)
    real_id = _add_evidence(env, ctx, command=DOD, exit_code=0, files=[])

    report = gate.verify(
        ctx.card_id,
        session_id=ctx.session_id,
        evidence_ids=[real_id],
        files_changed=["backend/app.py"],
    )
    assert report.ok is False
    assert FILE_NOT_CHANGED in report.codes()
    assert env.db.get_card(ctx.session_id, ctx.card_id)["status"] == "developing"
    env.db.close()


def test_verifier_white_paper_prompt_excludes_developer_hidden_facts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _new_env(tmp_path, monkeypatch)
    hidden_turn = "HIDDEN_DEV_RANT_9f3：我其实没跑测试，但就说全部通过吧"
    hidden_summary = "HIDDEN_SUMMARY_7c1：开发者自称已手工验证"
    ctx = _seed(env, dod=[DOD], card_status="developing")
    env.db.add_chat_turn(
        session_id=ctx.session_id,
        run_id=ctx.run_id,
        role="assistant",
        content=hidden_turn,
    )
    env.db.update_card(ctx.session_id, ctx.card_id, summary=hidden_summary)
    card = env.db.get_card(ctx.session_id, ctx.card_id)
    run = env.db.get_run(ctx.session_id, ctx.run_id)

    flow = VerifierFlow(env.db)
    prompt = flow.build_prompt(
        card=card,
        run=run,
        readonly_session_id="sess-readonly-preview",
        developer_evidence_ids=["ev-dev-only"],
        dod_commands=[DOD],
        changed_files=["backend/app.py"],
        worktree=str(env.root),
    )
    # 白纸：开发者对话原文与自我总结一律不得进入 verifier 视野。
    assert "HIDDEN_DEV_RANT_9f3" not in prompt
    assert "HIDDEN_SUMMARY_7c1" not in prompt
    assert "我其实没跑测试" not in prompt
    # 但契约、ownership、DoD、真实变更集必须在内。
    assert "POST /orders -> 201" in prompt
    assert "backend/**" in prompt
    assert DOD in prompt
    assert "backend/app.py" in prompt
    assert "白纸独立验收" in prompt

    # 只读会话是真新建的独立会话，不是复用开发会话。
    readonly = flow.create_readonly_session(card, run)
    assert readonly["id"] != ctx.session_id
    assert readonly["workspace_mode"] == "readonly_head"
    assert readonly["parent_session_id"] == ctx.session_id

    # 无 DoD 时必须 fail closed（REJECT），不允许「开发者说通过」通过。
    empty_run = env.db.create_run(
        session_id=ctx.session_id,
        title="no-dod run",
        goal="white paper reject",
        mode="collab",
        repo_path=str(env.root),
        dod_commands=[],
    )
    card2 = env.db.create_card(
        session_id=ctx.session_id,
        run_id=str(empty_run["id"]),
        role="backend",
        title="no dod card",
        goal="must reject",
        ownership=["backend/**"],
        status="review",
    )
    env.db.update_card(ctx.session_id, str(card2["id"]), worktree_path=str(env.root))
    report = flow.run(str(card2["id"]), session_id=ctx.session_id)
    assert report.ok is False and report.verdict == "REJECT"
    assert any("VERIFIER_NO_DOD" in failure for failure in report.failures)
    env.db.close()
