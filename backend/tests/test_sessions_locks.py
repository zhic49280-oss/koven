"""P2-05 验收：多会话隔离、三类并发锁、死锁回收、非 Git 增量快照。

覆盖 05 P2-05 的两条防敷衍红线：

1. 非 Git 同项目**第 2 个** ``direct_workspace`` 写会话必须被 **409 Conflict** 拦截，
   错误体带「请以只读模式加入，或等待当前写会话结束」；
2. 删除会话必须做到「锁表零残留 + Worktree 目录消失 + DB 行消失」，不得遗留锁或
   Worktree。

额外覆盖：readonly 10 路并行、isolated_worktree 双会话不同路径、死锁抢占审计
（owner_pid 不存在 / 心跳超 TTL）、跨会话 ownership 软告警、snapshot 增量链与
逐字节还原（含删除新增文件）、200MB 体积红线、Snapshot 聚合树。

所有磁盘数据只落在仓库内 ``.tmp/l``（DEV_SWARM_HOME）与 ``.tmp/lr``（测试仓库），
teardown 全量删除；不触碰主工作树或用户目录。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from dev_swarm.api.app import create_app
from dev_swarm.core.db import SwarmDB
from dev_swarm.core.lock_manager import LockConflict, LockManager
from dev_swarm.core.snapshot_backup import SnapshotBackup, SnapshotError
from dev_swarm.runtime import handshake
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp"
#: 数据根必须短：``<home>/wt/<proj8>/<sess8>`` 要保持在 90 字符以内。
FIXTURE_HOME = TMP_ROOT / "l"
FIXTURE_REPOS = TMP_ROOT / "lr"

TOKEN = "p205" * 16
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


def _make_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=False)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "p205@example.com")
    _git(path, "config", "user.name", "P205 Session Test")
    _git(path, "config", "commit.gpgsign", "false")
    (path / "README.md").write_text("# p205 fixture\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-q", "-m", "init")
    return path


def _make_plain_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=False)
    (path / "notes.txt").write_text("non-git workspace\n", encoding="utf-8")
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _db() -> SwarmDB:
    return SwarmDB(AppPaths().db_path)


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
        timeout=90.0,
    ) as http_client:
        yield http_client
    handshake.clear_handshake_token()


async def _add_project(http_client: httpx.AsyncClient, root: Path) -> dict:
    response = await http_client.post("/api/v1/projects", json={"root_path": str(root)})
    assert response.status_code == 201, response.text
    return response.json()


async def _create(
    http_client: httpx.AsyncClient,
    project_id: str,
    *,
    mode: str,
    title: str = "s",
    **extra: object,
) -> httpx.Response:
    payload = {"title": title, "workspace_mode": mode, **extra}
    return await http_client.post(f"/api/v1/projects/{project_id}/sessions", json=payload)


async def _delete(http_client: httpx.AsyncClient, session_id: str) -> httpx.Response:
    return await http_client.delete(f"/api/v1/sessions/{session_id}")


# ---------------------------------------------------------------------------
# 1. 非 Git 第二写会话 → 409（防敷衍红线）
# ---------------------------------------------------------------------------


async def test_second_direct_workspace_session_is_409_conflict(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    plain = _make_plain_dir(workdir / "plain")
    project = await _add_project(client, plain)

    first = await _create(client, project["id"], mode="direct_workspace", title="写会话 A")
    assert first.status_code == 201, first.text
    first_session = first.json()
    assert first_session["workspace_mode"] == "direct_workspace"

    second = await _create(client, project["id"], mode="direct_workspace", title="写会话 B")
    body = second.json()
    print("\n[409 body]", json.dumps(body, ensure_ascii=False))
    assert second.status_code == 409, body
    detail = body["detail"]
    assert detail["code"] == "WORKSPACE_LOCK_CONFLICT"
    assert "请以只读模式加入，或等待当前写会话结束" in detail["hint"]
    assert detail["active_lock"]["session_id"] == first_session["id"]

    # 冲突请求不得留下第二条会话记录。
    listed = await client.get(f"/api/v1/projects/{project['id']}/sessions")
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [first_session["id"]]

    deleted = await _delete(client, first_session["id"])
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["locks_released"] >= 1


# ---------------------------------------------------------------------------
# 2. readonly 10 路并行不受限
# ---------------------------------------------------------------------------


async def test_readonly_head_allows_ten_parallel_sessions(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    plain = _make_plain_dir(workdir / "readonly")
    project = await _add_project(client, plain)

    responses = await asyncio.gather(
        *[
            _create(client, project["id"], mode="readonly_head", title=f"只读 {index}")
            for index in range(10)
        ]
    )
    assert all(response.status_code == 201 for response in responses), [
        response.text for response in responses
    ]
    ids = {response.json()["id"] for response in responses}
    assert len(ids) == 10

    with _db() as db:
        active = LockManager(db).list(project_id=project["id"])
        assert active == []  # readonly 无需锁

    for session_id in ids:
        deleted = await _delete(client, session_id)
        assert deleted.status_code == 200, deleted.text


# ---------------------------------------------------------------------------
# 3. isolated_worktree 双会话：都成功且路径不同
# ---------------------------------------------------------------------------


async def test_isolated_worktree_two_sessions_use_distinct_paths(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_git_repo(workdir / "repo")
    project = await _add_project(client, repo)

    first = await _create(client, project["id"], mode="isolated_worktree", title="会话 A")
    second = await _create(client, project["id"], mode="isolated_worktree", title="会话 B")
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    a, b = first.json(), second.json()
    assert a["worktree_path"] != b["worktree_path"]
    assert Path(a["worktree_path"]).is_dir() and Path(b["worktree_path"]).is_dir()
    assert Path(a["worktree_path"]).parent == Path(b["worktree_path"]).parent

    branches = _git(repo, "worktree", "list", "--porcelain").replace("\\", "/")
    assert a["worktree_path"].replace("\\", "/") in branches
    assert b["worktree_path"].replace("\\", "/") in branches

    for session_id in (a["id"], b["id"]):
        deleted = await _delete(client, session_id)
        assert deleted.status_code == 200, deleted.text
    assert not Path(a["worktree_path"]).exists()
    assert not Path(b["worktree_path"]).exists()


# ---------------------------------------------------------------------------
# 4. 死锁回收：owner_pid 不存在 → 抢占且写审计
# ---------------------------------------------------------------------------


async def test_dead_owner_lock_is_reclaimed_with_audit(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    plain = _make_plain_dir(workdir / "deadlock")
    project = await _add_project(client, plain)

    with _db() as db:
        ghost = db.create_session(
            project_id=project["id"],
            title="僵尸写会话",
            workspace_mode="direct_workspace",
            worktree_path=str(plain),
        )
        old_lock = db.acquire_lock(
            project_id=project["id"],
            session_id=ghost["id"],
            lock_scope="project_exclusive_write",
            resource_key=project["id"],
            owner_pid=999999,
            ttl_seconds=300.0,
        )
        ghosts = {"session_id": ghost["id"], "lock_id": old_lock["id"]}

    created = await _create(client, project["id"], mode="direct_workspace", title="新写会话")
    print("\n[reclaim]", created.text)
    assert created.status_code == 201, created.text
    session = created.json()

    with _db() as db:
        old_row = dict(
            db.connection.execute(
                "SELECT * FROM workspace_locks WHERE id = ?", (ghosts["lock_id"],)
            ).fetchone()
        )
        assert old_row["released_at"] is not None
        meta = json.loads(old_row["meta_json"])
        assert meta["reclaimed"]["reason"] == "owner_pid_dead"
        assert meta["reclaimed"]["by_session_id"] == session["id"]

        audit = [
            message
            for message in db.list_messages(ghosts["session_id"])
            if message["kind"] == "unblock"
        ]
        assert audit, "抢占必须写 board_messages(kind=unblock) 审计"
        assert "安全抢占" in audit[0]["body"]

        active = db.list_active_locks(project["id"])
        assert [row["session_id"] for row in active] == [session["id"]]

    assert (await _delete(client, session["id"])).status_code == 200
    with _db() as db:
        db.delete_session(ghosts["session_id"])


# ---------------------------------------------------------------------------
# 5. 死锁回收：进程存活但心跳超 TTL
# ---------------------------------------------------------------------------


async def test_stale_heartbeat_lock_is_reclaimed(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    plain = _make_plain_dir(workdir / "heartbeat")
    project = await _add_project(client, plain)
    with _db() as db:
        ghost = db.create_session(
            project_id=project["id"], title="停摆写会话", workspace_mode="direct_workspace"
        )
        lock = db.acquire_lock(
            project_id=project["id"],
            session_id=ghost["id"],
            lock_scope="project_exclusive_write",
            resource_key=project["id"],
            owner_pid=os.getpid(),
            ttl_seconds=1.0,
        )
        db.connection.execute(
            "UPDATE workspace_locks SET heartbeat_at = ? WHERE id = ?",
            (time.time() - 60.0, lock["id"]),
        )
        db.connection.commit()
        ghost_id = ghost["id"]
        lock_id = lock["id"]

    created = await _create(client, project["id"], mode="direct_workspace", title="接管写会话")
    assert created.status_code == 201, created.text
    with _db() as db:
        row = dict(
            db.connection.execute(
                "SELECT * FROM workspace_locks WHERE id = ?", (lock_id,)
            ).fetchone()
        )
        assert json.loads(row["meta_json"])["reclaimed"]["reason"] == "heartbeat_expired"
    assert (await _delete(client, created.json()["id"])).status_code == 200
    with _db() as db:
        db.delete_session(ghost_id)


# ---------------------------------------------------------------------------
# 6. 跨会话 ownership 重叠：软告警不阻断
# ---------------------------------------------------------------------------


async def test_ownership_overlap_returns_warning_without_blocking(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_git_repo(workdir / "ownership")
    project = await _add_project(client, repo)

    first = await _create(
        client,
        project["id"],
        mode="isolated_worktree",
        title="会话 A",
        ownership=["src/auth.py"],
    )
    assert first.status_code == 201, first.text
    assert first.json()["warnings"] == []

    second = await _create(
        client,
        project["id"],
        mode="isolated_worktree",
        title="会话 B",
        ownership=["src/auth.py", "src/api.py"],
    )
    assert second.status_code == 201, second.text
    warnings = second.json()["warnings"]
    assert warnings and warnings[0]["code"] == "OWNERSHIP_OVERLAP"
    assert warnings[0]["overlapping"] == ["src/auth.py"]

    for session_id in (first.json()["id"], second.json()["id"]):
        assert (await _delete(client, session_id)).status_code == 200


# ---------------------------------------------------------------------------
# 7. snapshot：增量链 + 逐字节还原 + 删除新增文件
# ---------------------------------------------------------------------------


def test_incremental_snapshot_restores_bytes_and_deletes_new_files(
    fixture_home: Path, workdir: Path
) -> None:
    project = _make_plain_dir(workdir / "snap")
    src = project / "src"
    src.mkdir()
    snapshot_bytes = {
        "src/a.txt": b"alpha-v1\n",
        "src/b.txt": b"bravo-v1\n",
        "src/c.txt": b"charlie-v1\n",
    }
    for relative, payload in snapshot_bytes.items():
        (project / relative).write_bytes(payload)
    snapshot_sha = {path: hashlib.sha256(payload).hexdigest() for path, payload in snapshot_bytes.items()}

    backup = SnapshotBackup()
    wave1 = backup.backup(
        project, "sess-1a2b3c4d", 1, [src], project_id="proj-1a2b3c4d"
    )
    assert wave1["copied_count"] == 3
    print("\n[wave1]", json.dumps({k: wave1[k] for k in ("wave", "file_count", "copied_count")}, ensure_ascii=False))

    # 再改：a 与新增 d 变化，b/c 不变 → 只复制两个文件（增量）。
    (project / "src/a.txt").write_bytes(b"alpha-v2\n")
    (project / "src/d.txt").write_bytes(b"delta-v2\n")
    wave2 = backup.backup(
        project, "sess-1a2b3c4d", 2, [src], project_id="proj-1a2b3c4d"
    )
    manifest2 = json.loads(Path(wave2["manifest"]).read_text(encoding="utf-8"))
    copied = set(manifest2["copied"])
    by_path = {entry["path"]: entry for entry in manifest2["files"]}
    print("\n[wave2 copied]", sorted(copied))
    assert copied == {"src/a.txt", "src/d.txt"}
    assert by_path["src/b.txt"]["stored_wave"] == 1
    assert by_path["src/c.txt"]["stored_wave"] == 1

    # 继续改 b/c/d，然后回滚到 Wave 1：必须逐字节还原，且 d 被删除。
    (project / "src/b.txt").write_bytes(b"bravo-v3\n")
    (project / "src/c.txt").write_bytes(b"charlie-v3\n")
    (project / "src/d.txt").write_bytes(b"delta-v3\n")
    before = {path: _sha(project / path) for path in snapshot_bytes}
    result = backup.restore(
        "sess-1a2b3c4d", 1, project_id="proj-1a2b3c4d"
    )
    after = {path: _sha(project / path) for path in snapshot_bytes}
    print("\n[restore before]", json.dumps(before, ensure_ascii=False))
    print("[restore after ]", json.dumps(after, ensure_ascii=False))
    print("[restore deleted]", result["deleted"], "pre_restore_wave", result["pre_restore_wave"])

    assert after == snapshot_sha
    assert (project / "src/a.txt").read_bytes() == snapshot_bytes["src/a.txt"]
    assert (project / "src/b.txt").read_bytes() == snapshot_bytes["src/b.txt"]
    assert (project / "src/c.txt").read_bytes() == snapshot_bytes["src/c.txt"]
    assert not (project / "src/d.txt").exists()
    assert "src/d.txt" in result["deleted"]
    assert result["pre_restore_wave"] == 3


def test_snapshot_total_size_limit_is_enforced(fixture_home: Path, workdir: Path) -> None:
    project = _make_plain_dir(workdir / "oversize")
    (project / "big.bin").write_bytes(b"x" * 4096)
    backup = SnapshotBackup()
    backup.MAX_TOTAL_BYTES = 1024

    with pytest.raises(SnapshotError) as excinfo:
        backup.backup(project, "sess-99999999", 1, [project], project_id="proj-99999999")
    assert excinfo.value.code == "SNAPSHOT_TOO_LARGE"
    assert "超过上限" in excinfo.value.message
    assert not (fixture_home / "snapshots" / "99999999" / "99999999" / "wave_1").exists()


# ---------------------------------------------------------------------------
# 8. 隔离写锁：同 card 双写冲突，不同 card 并行
# ---------------------------------------------------------------------------


def test_isolated_worktree_same_card_cannot_double_write(fixture_home: Path) -> None:
    with _db() as db:
        project = db.create_project(name="lock-matrix", root_path=str(fixture_home / "repo"))
        first = db.create_session(project_id=project["id"], title="A", workspace_mode="isolated_worktree")
        second = db.create_session(project_id=project["id"], title="B", workspace_mode="isolated_worktree")
        locks = LockManager(db)
        lock_a = locks.acquire(
            first["id"], "isolated_worktree", os.getpid(), card_id="card-same"
        )
        assert lock_a["card_id"] == "card-same"

        with pytest.raises(LockConflict) as excinfo:
            locks.acquire(second["id"], "isolated_worktree", os.getpid(), card_id="card-same")
        assert excinfo.value.status_code == 409
        assert excinfo.value.active["session_id"] == first["id"]

        lock_b = locks.acquire(
            second["id"], "isolated_worktree", os.getpid(), card_id="card-other"
        )
        assert lock_b["id"] != lock_a["id"]
        assert locks.release_all(second["id"]) == 1
        assert locks.release_all(first["id"]) == 1


# ---------------------------------------------------------------------------
# 9. 删除会话：锁表零残留 + Worktree 消失 + DB 行消失
# ---------------------------------------------------------------------------


async def test_delete_session_cleans_locks_worktree_and_row(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_git_repo(workdir / "delete")
    project = await _add_project(client, repo)
    created = await _create(client, project["id"], mode="isolated_worktree", title="待删除")
    assert created.status_code == 201, created.text
    session = created.json()
    worktree = Path(session["worktree_path"])
    assert worktree.is_dir()

    response = await _delete(client, session["id"])
    print("\n[delete response]", response.text)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["deleted"] is True
    assert result["locks_released"] >= 1
    assert result["worktree_removed"] is True
    assert not worktree.exists()

    with _db() as db:
        assert db.get_session(session["id"]) is None
        remaining = db.connection.execute(
            "SELECT COUNT(*) FROM workspace_locks WHERE session_id = ? AND released_at IS NULL",
            (session["id"],),
        ).fetchone()[0]
        assert remaining == 0

    listed = _git(repo, "worktree", "list", "--porcelain")
    assert session["worktree_path"] not in listed


# ---------------------------------------------------------------------------
# 9. GET /snapshot：Project→Session→Run→Wave→Card 聚合树
# ---------------------------------------------------------------------------


async def test_session_snapshot_returns_full_tree(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_git_repo(workdir / "tree")
    project = await _add_project(client, repo)
    created = await _create(client, project["id"], mode="isolated_worktree", title="树会话")
    assert created.status_code == 201, created.text
    session = created.json()

    with _db() as db:
        run = db.create_run(
            session_id=session["id"],
            title="Run 1",
            goal="验证快照树",
            repo_path=session["worktree_path"],
            run_id="run-p2050001",
        )
        db.ensure_wave(session["id"], run["id"], 1, status="running")
        card = db.create_card(
            session_id=session["id"],
            run_id=run["id"],
            role="backend",
            title="卡片 1",
            goal="实现接口",
            wave=1,
            card_id="card-p20501",
        )
        db.post_message(
            session_id=session["id"],
            author="architect",
            kind="progress",
            body="Wave 1 开始",
            run_id=run["id"],
        )
        # 对话流来自 chat_turns（不是 board_messages），契约字段 id/role/content/created_at。
        db.add_chat_turn(
            session_id=session["id"],
            role="user",
            content="请开始 Wave 1",
            run_id=run["id"],
            tool_calls=[{"name": "read_file", "status": "ok"}],
            segments=[{"kind": "text", "text": "请开始 Wave 1"}],
        )
        expected_seq = db.max_board_seq(session["id"])

    tree = await client.get(f"/api/v1/sessions/{session['id']}/snapshot")
    assert tree.status_code == 200, tree.text
    payload = tree.json()
    assert payload["project"]["id"] == project["id"]
    assert payload["session"]["id"] == session["id"]
    assert payload["snapshot_seq"] == expected_seq
    assert len(payload["runs"]) == 1
    waves = payload["runs"][0]["waves"]
    assert waves[0]["wave"] == 1
    assert waves[0]["cards"][0]["id"] == card["id"]

    # messages = chat_turns 全文契约：id/role/content/created_at 必备，无 board 的
    # author/body 形状（B-B3：兼容层已上移到后端，前端不再改名）。
    messages = payload["messages"]
    assert len(messages) == 1
    message = messages[0]
    for field in ("id", "role", "content", "created_at"):
        assert field in message, f"snapshot.messages 缺契约字段 {field}: {message}"
        assert message[field] is not None
    assert message["role"] == "user"
    assert message["content"] == "请开始 Wave 1"
    assert isinstance(message["created_at"], float)
    assert message["tool_calls_json"] == [{"name": "read_file", "status": "ok"}]
    assert message["segments_json"] == [{"kind": "text", "text": "请开始 Wave 1"}]
    assert "author" not in message and "body" not in message
    # board 仍是 board_messages 形状（author/body），与 messages 分开取。
    assert payload["board"][0]["author"] == "architect"
    assert payload["board"][0]["body"] == "Wave 1 开始"

    filtered = await client.get(
        f"/api/v1/sessions/{session['id']}/snapshot", params={"since_seq": expected_seq}
    )
    assert filtered.status_code == 200, filtered.text
    # since_seq 只过滤 board 增量；对话历史每次全量返回。
    assert filtered.json()["board"] == []
    assert filtered.json()["messages"] == messages
    assert filtered.json()["since_seq"] == expected_seq

    assert (await _delete(client, session["id"])).status_code == 200
