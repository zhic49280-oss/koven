"""P2-06 验收：两级串行 Merge Queue、强制重跑 DoD、冲突不阻塞与陈旧传播。

全部使用**真实 git**（不 mock），数据只落在仓库内 ``.tmp``：

- ``.tmp/q``  → ``DEV_SWARM_HOME``（短路径，保证 ``wt/<proj8>/<sess8>`` < 90）；
- ``.tmp/qr`` → 测试仓库（每次用例独立 uuid 子目录）；
- ``.tmp/qc`` → 一级合并测试用的卡片子 Worktree（用例结束清理）。

覆盖 05 P2-06 硬验收与两条防敷衍红线：

A. 会话 A 合入改 ``a.py`` 后，会话 B 的 ``a.py`` 锚点必须变 ``stale``，
   且真实收到 ``context.stale.detected``（含 path 列表与 B 的 session_id）；
B. base 已前进时，合入 B 必须在 rebase 后的 staging 树上**真实执行** DoD
   （用「命令把 cwd 写进标记文件」证明它跑在 ``_merge_staging`` 里）；
C. 同文件同行冲突 → ``conflict`` + ``notify-architect`` 返回冲突文件/片段/board seq，
   且合并锁必须释放、第三个会话可继续合入；
D. 主目录在 ``main`` 且有未提交改动 → 拒绝合并（``MAIN_WORKTREE_DIRTY``）；
E. 一级 ``card_to_session`` 同会话 FIFO，两条卡片分支依次合入会话分支。

每个用例结束都断言 ``git worktree list`` 中没有 ``_merge_staging`` 残留。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from dev_swarm.api.app import create_app
from dev_swarm.core.db import SwarmDB
from dev_swarm.core.merge_queue import MergeQueue
from dev_swarm.runtime import handshake
from dev_swarm.runtime.event_bus import EVENT_BUS
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp"
#: 数据根必须是短路径：``E:\...\subagent-xxx\.tmp\q`` = 68 字符，
#: 加 ``\wt\<proj8>\<sess8>`` = 89 < 90（WorktreeManager 的硬上限）。
FIXTURE_HOME = TMP_ROOT / "q"
FIXTURE_REPOS = TMP_ROOT / "qr"
FIXTURE_CARDS = TMP_ROOT / "qc"

TOKEN = "p206" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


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


def _git(cwd: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.longpaths=true", *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, f"git {' '.join(args)} 失败：{completed.stderr}"
    return completed.stdout.strip()


def _git_allow_fail(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.longpaths=true", *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )


def _make_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=False)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "p206@example.com")
    _git(path, "config", "user.name", "P206 Merge Test")
    _git(path, "config", "commit.gpgsign", "false")
    (path / "README.md").write_text("# p206 fixture\n", encoding="utf-8")
    (path / "a.py").write_text("A = 1\n", encoding="utf-8")
    (path / "c.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", "init")
    return path


def _commit(worktree: Path, files: dict[str, str], message: str) -> str:
    for name, content in files.items():
        target = worktree / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    _git(worktree, "add", "-A")
    _git(worktree, "commit", "-q", "-m", message)
    return _git(worktree, "rev-parse", "HEAD")


def _db() -> SwarmDB:
    return SwarmDB(AppPaths().db_path)


def _worktree_list(repo: Path) -> str:
    return _git(repo, "worktree", "list", "--porcelain")


def _staging_residuals(repo: Path) -> list[str]:
    return [
        line[len("worktree ") :]
        for line in _worktree_list(repo).splitlines()
        if line.startswith("worktree ") and "_merge_staging" in line
    ]


def _active_merge_locks(project_id: str) -> list[dict]:
    with _db() as db:
        return [
            row
            for row in db.list_active_locks(project_id)
            if row["lock_scope"] == "merge_queue"
        ]


def _merge_lock_sql(project_id: str) -> list[dict]:
    """原始 SQL：合并锁行（含 released_at），用于贴「锁已释放」的真实证据。"""
    with _db() as db:
        rows = db.connection.execute(
            "SELECT id, session_id, lock_scope, acquired_at, released_at "
            "FROM workspace_locks WHERE project_id = ? AND lock_scope = 'merge_queue' "
            "ORDER BY acquired_at",
            (project_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def _anchor_status(session_id: str, path: str) -> dict:
    with _db() as db:
        rows = db.list_anchors(session_id, target_path=path)
    assert rows, f"会话 {session_id} 没有 {path} 的锚点"
    return rows[0]


def _anchor_sql(session_id: str, path: str) -> list[dict]:
    """原始 SQL 查询（验收要求贴「SQL 查询真实结果」，不经过 DAL 水合）。"""
    with _db() as db:
        rows = db.connection.execute(
            "SELECT session_id, target_path, status, stale_reason "
            "FROM context_anchors WHERE session_id = ? AND target_path = ?",
            (session_id, path),
        ).fetchall()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def fixture_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    _rmtree(FIXTURE_HOME)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    _rmtree(FIXTURE_HOME)


@pytest.fixture()
def workdir() -> Iterator[Path]:
    root = FIXTURE_REPOS / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=False)
    yield root
    _rmtree(root)


@pytest.fixture()
async def client(fixture_home: Path):
    handshake.set_handshake_token(TOKEN)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://sidecar.test",
        headers=AUTH,
        timeout=120.0,
    ) as http_client:
        yield http_client
    handshake.clear_handshake_token()


async def _add_project(http_client: httpx.AsyncClient, root: Path) -> dict:
    response = await http_client.post("/api/v1/projects", json={"root_path": str(root)})
    assert response.status_code == 201, response.text
    return response.json()


async def _create_session(
    http_client: httpx.AsyncClient, project_id: str, title: str
) -> dict:
    response = await http_client.post(
        f"/api/v1/projects/{project_id}/sessions",
        json={"title": title, "workspace_mode": "isolated_worktree"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_run(session: dict, project: dict) -> dict:
    with _db() as db:
        return db.create_run(
            session_id=session["id"],
            title=f"run {session['title']}",
            goal="p2-06 merge fixture",
            repo_path=project["root_path"],
            base_branch=session["base_branch"],
            base_commit_sha=session["base_commit_sha"],
        )


async def _merge(
    http_client: httpx.AsyncClient,
    session_id: str,
    run_id: str,
    *,
    dod_commands: list[str] | None = None,
    merge_level: str = "session_to_base",
    card_id: str = "",
) -> httpx.Response:
    payload: dict[str, object] = {"run_id": run_id, "merge_level": merge_level}
    if dod_commands is not None:
        payload["dod_commands"] = dod_commands
    if card_id:
        payload["card_id"] = card_id
    return await http_client.post(f"/api/v1/sessions/{session_id}/merges", json=payload)


async def _delete_sessions(http_client: httpx.AsyncClient, ids: list[str]) -> None:
    for session_id in ids:
        response = await http_client.delete(f"/api/v1/sessions/{session_id}")
        assert response.status_code == 200, response.text


async def _collect_events(
    start_seq: int, event_type: str, *, timeout: float = 3.0
) -> list:
    """从 EventBus 环形缓冲取 ``seq > start_seq`` 且类型匹配的事件。"""
    collected: list = []
    generator = EVENT_BUS.subscribe(start_seq)
    try:
        while True:
            try:
                item = await asyncio.wait_for(generator.__anext__(), timeout=timeout)
            except (asyncio.TimeoutError, StopAsyncIteration):
                break
            if isinstance(item, dict):
                continue
            if item.type.value == event_type:
                collected.append(item)
    finally:
        await generator.aclose()
    return collected


# ---------------------------------------------------------------------------
# A. 陈旧传播：A 合入 a.py → B 的 a.py 锚点 stale + 事件
# ---------------------------------------------------------------------------


async def test_stale_propagation_after_session_merge(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_repo(workdir / "repo")
    project = await _add_project(client, repo)
    session_a = await _create_session(client, project["id"], "会话 A")
    session_b = await _create_session(client, project["id"], "会话 B")
    run_a = _create_run(session_a, project)
    run_b = _create_run(session_b, project)

    # B 已读过 a.py（fresh 锚点），随后 A 在自己的 Worktree 改并提交。
    with _db() as db:
        db.upsert_context_anchor(
            session_id=session_b["id"],
            anchor_type="file",
            target_path="a.py",
            repo_commit_sha=session_b["base_commit_sha"],
            content_sha256="0" * 64,
            file_size=6,
            status="fresh",
        )
    assert _anchor_status(session_b["id"], "a.py")["status"] == "fresh"
    print("\n[A anchor before]", json.dumps(_anchor_sql(session_b["id"], "a.py"), ensure_ascii=False))
    print("[A worktrees before]", _worktree_list(repo).replace("\n", " | "))

    _commit(Path(session_a["worktree_path"]), {"a.py": "A = 2  # session A\n"}, "A: bump a.py")
    start_seq = EVENT_BUS.last_seq
    response = await _merge(client, session_a["id"], run_a["id"])
    body = response.json()
    print("\n[A merge]", json.dumps(body, ensure_ascii=False))
    assert response.status_code == 200, body
    assert body["status"] == "merged", body
    assert body["changed_files"] == ["a.py"], body
    assert body["dod_rerun"] is False  # base 没前进，无需重跑

    anchor = _anchor_status(session_b["id"], "a.py")
    print("[A anchor]", json.dumps(anchor, ensure_ascii=False))
    print("[A anchor SQL after]", json.dumps(_anchor_sql(session_b["id"], "a.py"), ensure_ascii=False))
    assert anchor["status"] == "stale"
    assert "merge #" in anchor["stale_reason"]

    events = await _collect_events(start_seq, "context.stale.detected")
    payloads = [
        {"seq": event.seq, "session_id": event.session_id, "type": event.type.value, "payload": event.payload}
        for event in events
    ]
    print("[A events]", json.dumps(payloads, ensure_ascii=False))
    assert any(
        event.session_id == session_b["id"]
        and "a.py" in event.payload["paths"]
        and event.payload["source_session_id"] == session_a["id"]
        for event in events
    ), payloads

    # 主目录被安全快进（root 在 main 且干净）：文件真的更新了。
    assert _git(repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert "session A" in (repo / "a.py").read_text(encoding="utf-8")
    assert _staging_residuals(repo) == []
    print("[A worktrees after]", _worktree_list(repo).replace("\n", " | "))
    await _delete_sessions(client, [session_a["id"], session_b["id"]])


# ---------------------------------------------------------------------------
# B. base 前进后强制重跑 DoD（标记文件证明跑在 rebase 后的 staging 树里）
# ---------------------------------------------------------------------------


async def test_forced_dod_rerun_after_base_advance(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_repo(workdir / "repo")
    project = await _add_project(client, repo)
    session_a = await _create_session(client, project["id"], "会话 A")
    session_b = await _create_session(client, project["id"], "会话 B")
    run_a = _create_run(session_a, project)
    run_b = _create_run(session_b, project)

    _commit(Path(session_a["worktree_path"]), {"a.py": "A = 2\n"}, "A: advance base")
    first = (await _merge(client, session_a["id"], run_a["id"])).json()
    assert first["status"] == "merged", first

    _commit(Path(session_b["worktree_path"]), {"b.py": "B = 1\n"}, "B: add b.py")

    marker = workdir / "dod_marker.txt"
    code = (
        "import pathlib;"
        "assert pathlib.Path('b.py').exists();"
        f"pathlib.Path(r'{marker}').write_text(str(pathlib.Path.cwd()), encoding='utf-8')"
    )
    command = f'"{sys.executable}" -c "{code}"'
    response = await _merge(client, session_b["id"], run_b["id"], dod_commands=[command])
    body = response.json()
    print("\n[B merge]", json.dumps(body, ensure_ascii=False))
    assert response.status_code == 200, body
    assert body["status"] == "merged", body
    assert body["dod_rerun"] is True
    assert body["dod_commands"] == [command]

    # 标记文件由 DoD 命令真实写出，且 cwd 就是一次性 _merge_staging 树。
    assert marker.exists(), "DoD 命令没有真实执行"
    recorded_cwd = marker.read_text(encoding="utf-8")
    print("[B dod cwd]", recorded_cwd)
    assert "_merge_staging" in recorded_cwd
    assert body["merged_commit_sha"] == _git(repo, "rev-parse", "main")
    assert (repo / "b.py").read_text(encoding="utf-8") == "B = 1\n"
    assert _staging_residuals(repo) == []
    await _delete_sessions(client, [session_a["id"], session_b["id"]])


# ---------------------------------------------------------------------------
# C. 冲突：conflict + notify-architect 结构化回执 + 锁释放 + 第三会话继续
# ---------------------------------------------------------------------------


async def test_conflict_releases_lock_and_notify_architect(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_repo(workdir / "repo")
    project = await _add_project(client, repo)
    session_a = await _create_session(client, project["id"], "会话 A")
    session_b = await _create_session(client, project["id"], "会话 B")
    run_a = _create_run(session_a, project)
    run_b = _create_run(session_b, project)

    _commit(Path(session_a["worktree_path"]), {"c.py": "VALUE = 2\n"}, "A: c=2")
    first = (await _merge(client, session_a["id"], run_a["id"])).json()
    assert first["status"] == "merged", first

    _commit(Path(session_b["worktree_path"]), {"c.py": "VALUE = 3\n"}, "B: c=3")
    conflict_response = await _merge(client, session_b["id"], run_b["id"])
    conflict = conflict_response.json()
    print("\n[C conflict]", json.dumps(conflict, ensure_ascii=False))
    assert conflict_response.status_code == 200, conflict
    assert conflict["status"] == "conflict", conflict
    assert conflict["conflict_files"] == ["c.py"], conflict
    snippet = conflict["conflict_snippets"]["c.py"]
    assert 0 < len(snippet) <= 20, snippet
    assert any(line.startswith("<<<<<<<") for line in snippet), snippet

    # 冲突后 merge 锁必须已释放（否则第三个会话会被 MERGE_QUEUE_BUSY 卡住）。
    assert _active_merge_locks(project["id"]) == []
    lock_rows = _merge_lock_sql(project["id"])
    print("[C lock rows]", json.dumps(lock_rows, ensure_ascii=False))
    assert lock_rows and all(row["released_at"] is not None for row in lock_rows)
    assert _staging_residuals(repo) == []

    notify_response = await client.post(
        f"/api/v1/merges/{conflict['id']}/notify-architect"
    )
    notify = notify_response.json()
    print("\n[C notify]", json.dumps(notify, ensure_ascii=False))
    assert notify_response.status_code == 200, notify
    assert notify["session_id"] == session_b["id"]
    assert notify["conflict_files"] == ["c.py"]
    assert notify["board_message_seq"] > 0
    assert notify["repair_card_id"].startswith("card-")
    assert 0 < len(notify["conflict_snippets"]["c.py"]) <= 20
    assert "POST /api/v1/sessions/" in notify["reentry"]

    # 回执确实落库：再 GET 队列能看到 notify_seq / 冲突清单；board 消息真实存在。
    listed = (await client.get(f"/api/v1/projects/{project['id']}/merges")).json()
    stored = [row for row in listed if row["id"] == conflict["id"]][0]
    print("[C stored]", json.dumps(stored, ensure_ascii=False))
    assert stored["notify_seq"] == notify["board_message_seq"]
    assert stored["conflict_files"] == ["c.py"]
    assert stored["notify"]["board_message_seq"] == notify["board_message_seq"]
    with _db() as db:
        messages = db.list_messages(session_b["id"])
        delivered = [row for row in messages if row["seq"] == notify["board_message_seq"]]
        assert delivered, "board_message 未落库"
        assert delivered[0]["meta"]["conflict_files"] == ["c.py"]
        assert delivered[0]["to_roles"] == ["architect"]

    # 幂等：重复 notify 不再新建消息。
    again = (await client.post(f"/api/v1/merges/{conflict['id']}/notify-architect")).json()
    assert again["reused"] is True
    assert again["board_message_seq"] == notify["board_message_seq"]

    # 第三个会话继续排队合并（证明 conflict 没阻塞项目队列）。
    session_c = await _create_session(client, project["id"], "会话 C")
    run_c = _create_run(session_c, project)
    _commit(Path(session_c["worktree_path"]), {"d.py": "D = 1\n"}, "C: add d.py")
    third = await _merge(client, session_c["id"], run_c["id"])
    third_body = third.json()
    print("[C third]", json.dumps(third_body, ensure_ascii=False))
    assert third.status_code == 200, third_body
    assert third_body["status"] == "merged", third_body
    assert (repo / "d.py").exists()
    assert _git(repo, "rev-parse", "main") == third_body["merged_commit_sha"]
    assert _staging_residuals(repo) == []
    final_locks = _merge_lock_sql(project["id"])
    print("[C lock rows after third]", json.dumps(final_locks, ensure_ascii=False))
    assert len(final_locks) >= 2 and all(row["released_at"] is not None for row in final_locks)

    await _delete_sessions(
        client, [session_a["id"], session_b["id"], session_c["id"]]
    )


# ---------------------------------------------------------------------------
# D. 主目录脏保护：必须 409 MAIN_WORKTREE_DIRTY，且不改 base
# ---------------------------------------------------------------------------


async def test_dirty_main_worktree_rejects_merge(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_repo(workdir / "repo")
    project = await _add_project(client, repo)
    session = await _create_session(client, project["id"], "会话 A")
    run = _create_run(session, project)

    _commit(Path(session["worktree_path"]), {"a.py": "A = 2\n"}, "A: a=2")
    main_before = _git(repo, "rev-parse", "main")
    (repo / "README.md").write_text("# 用户未提交草稿\n", encoding="utf-8")
    assert _git(repo, "status", "--porcelain").strip() != ""

    response = await _merge(client, session["id"], run["id"])
    body = response.json()
    print("\n[D dirty]", json.dumps(body, ensure_ascii=False))
    assert response.status_code == 409, body
    assert body["detail"]["code"] == "MAIN_WORKTREE_DIRTY"
    assert "未提交" in body["detail"]["hint"]
    assert body["detail"]["dirty_files"] == ["README.md"]
    assert _git(repo, "rev-parse", "main") == main_before
    with _db() as db:
        assert db.list_merge_items(project["id"]) == []  # 入队阶段就被拒绝

    # 清理草稿后同一合并可以成功（证明拒绝只针对脏状态）。
    _git(repo, "checkout", "--", "README.md")
    ok = (await _merge(client, session["id"], run["id"])).json()
    assert ok["status"] == "merged", ok
    assert _staging_residuals(repo) == []
    await _delete_sessions(client, [session["id"]])


# ---------------------------------------------------------------------------
# E. 一级 card_to_session：同会话 FIFO
# ---------------------------------------------------------------------------


async def test_level1_card_to_session_fifo(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_repo(workdir / "repo")
    project = await _add_project(client, repo)
    session = await _create_session(client, project["id"], "会话 A")
    run = _create_run(session, project)
    session_wt = Path(session["worktree_path"])
    session_branch = session["session_branch"]

    card_root = FIXTURE_CARDS / uuid.uuid4().hex
    card_root.mkdir(parents=True, exist_ok=True)
    card_specs = [
        ("card-aaa111", "swarm/card-aaa111", {"x.py": "X = 1\n"}),
        ("card-bbb222", "swarm/card-bbb222", {"y.py": "Y = 1\n"}),
    ]
    try:
        for card_id, branch, files in card_specs:
            wt = card_root / card_id
            _git(repo, "worktree", "add", "-b", branch, str(wt), session_branch)
            _commit(wt, files, f"{card_id}: add file")
            with _db() as db:
                db.create_card(
                    session_id=session["id"],
                    run_id=run["id"],
                    role="backend",
                    title=card_id,
                    goal="p2-06 level1 fifo",
                    card_id=card_id,
                )
                db.update_card(
                    session["id"],
                    card_id,
                    worktree_branch=branch,
                    worktree_path=str(wt),
                )

        with MergeQueue() as queue:
            first = queue.enqueue_card_to_session(session["id"], "card-aaa111")
            second = queue.enqueue_card_to_session(session["id"], "card-bbb222")
            queued_ids = [first["id"], second["id"]]
            assert queued_ids == sorted(queued_ids)

            results = queue.process_project(project["id"])
            print("\n[E level1]", json.dumps(results, ensure_ascii=False))
            assert [row["status"] for row in results] == ["merged", "merged"], results
            assert [row["id"] for row in results] == queued_ids  # FIFO：入队顺序 = 处理顺序
            assert all(row["merge_level"] == "card_to_session" for row in results)

            branch_files = set(
                _git(session_wt, "ls-tree", "--name-only", session_branch).splitlines()
            )
            assert {"x.py", "y.py"} <= branch_files
            # 一级合并不触碰主分支。
            main_files = set(_git(repo, "ls-tree", "--name-only", "main").splitlines())
            assert "x.py" not in main_files and "y.py" not in main_files
            assert _staging_residuals(repo) == []

            listed = (await client.get(f"/api/v1/projects/{project['id']}/merges")).json()
            assert [row["id"] for row in listed] == queued_ids
            assert all(row["status"] == "merged" for row in listed)
    finally:
        for _card_id, branch, _files in card_specs:
            _git_allow_fail(repo, "worktree", "remove", "--force", str(card_root / _card_id))
            _git_allow_fail(repo, "branch", "-D", branch)
        _rmtree(card_root)
        await _delete_sessions(client, [session["id"]])


# ---------------------------------------------------------------------------
# F. DoD 失败：回退到 pre-merge sha + failed；retry 用新命令可恢复
# ---------------------------------------------------------------------------


async def test_dod_failure_rolls_back_and_retry_succeeds(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_repo(workdir / "repo")
    project = await _add_project(client, repo)
    session_a = await _create_session(client, project["id"], "会话 A")
    session_b = await _create_session(client, project["id"], "会话 B")
    run_a = _create_run(session_a, project)
    run_b = _create_run(session_b, project)

    _commit(Path(session_a["worktree_path"]), {"a.py": "A = 2\n"}, "A: advance base")
    assert (await _merge(client, session_a["id"], run_a["id"])).json()["status"] == "merged"
    pre_merge = _git(repo, "rev-parse", "main")

    _commit(Path(session_b["worktree_path"]), {"b.py": "B = 1\n"}, "B: add b.py")
    failing = f'"{sys.executable}" -c "import sys; sys.exit(3)"'
    response = await _merge(client, session_b["id"], run_b["id"], dod_commands=[failing])
    body = response.json()
    print("\n[F failed]", json.dumps(body, ensure_ascii=False))
    assert response.status_code == 200, body
    assert body["status"] == "failed", body
    assert body["dod_rerun"] is True
    assert body["pre_merge_sha"] == pre_merge
    assert body["merged_commit_sha"] == ""
    # 回退证据：base 引用完全没动，b.py 没进主目录，staging 与锁都不残留。
    assert _git(repo, "rev-parse", "main") == pre_merge
    assert not (repo / "b.py").exists()
    assert _staging_residuals(repo) == []
    assert _active_merge_locks(project["id"]) == []

    marker = workdir / "retry_dod.txt"
    good_code = (
        "import pathlib;"
        "assert pathlib.Path('b.py').exists();"
        f"pathlib.Path(r'{marker}').write_text('retry-ok', encoding='utf-8')"
    )
    good = f'"{sys.executable}" -c "{good_code}"'
    retry = await client.post(
        f"/api/v1/merges/{body['id']}/retry", json={"dod_commands": [good]}
    )
    retried = retry.json()
    print("[F retry]", json.dumps(retried, ensure_ascii=False))
    assert retry.status_code == 200, retried
    assert retried["status"] == "merged", retried
    assert retried["retry_count"] == 1
    assert retried["dod_rerun"] is True
    assert marker.read_text(encoding="utf-8") == "retry-ok"
    assert (repo / "b.py").read_text(encoding="utf-8") == "B = 1\n"
    assert _git(repo, "rev-parse", "main") == retried["merged_commit_sha"]
    assert _staging_residuals(repo) == []
    await _delete_sessions(client, [session_a["id"], session_b["id"]])
