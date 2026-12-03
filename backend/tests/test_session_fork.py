"""P2-07 验收：会话 Fork、显式跨会话只读引用与全量 Snapshot。

覆盖两条防敷衍红线：

1. Fork **绝不复制** ``chat_turns``，只继承检查点之前的三类结构化记忆；
   继承锚点按最新文件状态立即重算（fresh / stale / missing）。
2. 跨项目引用一律 **403 CROSS_PROJECT_REFERENCE_DENIED**；未声明引用就读
   他会话消息一律 **403 REFERENCE_NOT_DECLARED**，且授权后也只返回 ≤120 字摘要。

所有磁盘数据只落在仓库内 ``.tmp/f``（DEV_SWARM_HOME）与 ``.tmp/fr``（测试仓库），
teardown 全量删除；Worktree 由删除会话的固定顺序清理，不触碰主工作树。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from dev_swarm.api.app import create_app
from dev_swarm.core.db import SwarmDB
from dev_swarm.core.session_fork import (
    FORK_STALE_REASON_CHANGED,
    FORK_STALE_REASON_MISSING,
    FORK_STALE_REASON_NO_BASELINE,
)
from dev_swarm.runtime import handshake
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp"
FIXTURE_HOME = TMP_ROOT / "f"
FIXTURE_REPOS = TMP_ROOT / "fr"

TOKEN = "p207" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}

#: 固定时间水位，避免 ``time.time()`` 抖动导致检查点边界不确定。
BASE_TS = 1_760_000_000.0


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
    _git(path, "config", "user.email", "p207@example.com")
    _git(path, "config", "user.name", "P207 Fork Test")
    _git(path, "config", "commit.gpgsign", "false")
    (path / "src").mkdir()
    (path / "README.md").write_text("# p207 fixture\n", encoding="utf-8")
    (path / "src" / "keep.py").write_text("KEEP = 'original'\n", encoding="utf-8")
    (path / "src" / "changed.py").write_text("VALUE = 'before-fork'\n", encoding="utf-8")
    (path / "src" / "removed.py").write_text("GONE = True\n", encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "init")
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _commit_all(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _db() -> SwarmDB:
    return SwarmDB(AppPaths().db_path)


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


async def _create_session(
    http_client: httpx.AsyncClient, project_id: str, *, mode: str = "isolated_worktree", title: str = "s"
) -> dict:
    response = await http_client.post(
        f"/api/v1/projects/{project_id}/sessions",
        json={"title": title, "workspace_mode": mode},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _delete(http_client: httpx.AsyncClient, session_id: str) -> None:
    response = await http_client.delete(f"/api/v1/sessions/{session_id}")
    assert response.status_code == 200, response.text


def _add_turn(db: SwarmDB, session_id: str, *, role: str, content: str, created_at: float) -> dict:
    turn = db.add_chat_turn(session_id=session_id, role=role, content=content)
    with db.tx() as conn:
        conn.execute("UPDATE chat_turns SET created_at = ? WHERE id = ?", (created_at, turn["id"]))
    return db.get_turn(session_id, str(turn["id"])) or turn


def _add_memory(
    db: SwarmDB,
    session_id: str,
    *,
    category: str,
    title: str,
    content: str,
    created_at: float,
    source_turn_seq: int | None = None,
) -> dict:
    return db.add_memory_item(
        session_id=session_id,
        category=category,
        title=title,
        content=content,
        created_at=created_at,
        source_turn_seq=source_turn_seq,
    )


def _add_anchor(db: SwarmDB, session_id: str, worktree: Path, relative: str, *, status: str = "fresh") -> dict:
    path = worktree / relative
    stat = path.stat()
    return db.upsert_context_anchor(
        session_id=session_id,
        anchor_type="file",
        target_path=relative,
        content_sha256=_sha(path),
        file_mtime=stat.st_mtime,
        file_size=stat.st_size,
        status=status,
        stale_reason="pre-seeded" if status != "fresh" else "",
    )


# ---------------------------------------------------------------------------
# 1. Fork 只继承检查点前的 Pinned Facts，且 chat_turns 从 0 开始
# ---------------------------------------------------------------------------


async def test_fork_inherits_only_memory_before_checkpoint_and_no_chat_turns(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_git_repo(workdir / "repo")
    project = await _add_project(client, repo)
    source = await _create_session(client, project["id"], title="源会话")

    with _db() as db:
        facts = [
            _add_memory(
                db,
                source["id"],
                category="pinned_fact",
                title=f"事实 {index}",
                content=f"检查点之前的第 {index} 条事实",
                created_at=BASE_TS + index * 10,
            )
            for index in (1, 2, 3)
        ]
        decision = _add_memory(
            db,
            source["id"],
            category="decision",
            title="决策：用 SQLite WAL",
            content="保持单写者",
            created_at=BASE_TS + 20,
        )
        checkpoint = _add_turn(
            db,
            source["id"],
            role="user",
            content="这里是从此 Fork 的检查点",
            created_at=BASE_TS + 35,
        )
        late = [
            _add_memory(
                db,
                source["id"],
                category="pinned_fact",
                title=f"晚到事实 {index}",
                content="检查点之后才产生的污染事实",
                created_at=BASE_TS + 100 + index,
            )
            for index in (1, 2)
        ]
        _add_turn(
            db,
            source["id"],
            role="architect",
            content="检查点之后的走偏对话",
            created_at=BASE_TS + 200,
        )

    response = await client.post(
        f"/api/v1/sessions/{source['id']}/fork",
        json={"from_turn_id": checkpoint["id"], "title": "Fork 干净会话"},
    )
    print("\n[fork response]", json.dumps(response.json(), ensure_ascii=False)[:800])
    assert response.status_code == 201, response.text
    forked = response.json()
    assert forked["parent_session_id"] == source["id"]
    assert forked["forked_from_turn_id"] == checkpoint["id"]
    assert forked["title"] == "Fork 干净会话"
    assert forked["id"] != source["id"]

    with _db() as db:
        source_turns = db.list_turns(source["id"], limit=100)
        new_turns = db.list_turns(forked["id"], limit=100)
        inherited = db.list_memory(forked["id"], limit=100)
        source_memory = db.list_memory(source["id"], limit=100)

    assert len(source_turns) == 2, "源会话应保留自己的完整对话"
    assert new_turns == [], "Fork 绝不能复制 chat_turns（防敷衍红线）"
    titles = sorted(item["title"] for item in inherited)
    print(
        "\n[fork proof] source_chat_turns=%d new_chat_turns=%d inherited_memory=%s"
        % (len(source_turns), len(new_turns), titles)
    )
    assert titles == sorted(
        [*[item["title"] for item in facts], decision["title"]]
    ), "只继承检查点之前的 Pinned Facts / Decisions"
    assert all(item["title"] not in titles for item in late), "晚于检查点的记忆不得出现"
    assert late[0]["title"] in [item["title"] for item in source_memory]
    assert forked["fork"]["memory"] == {"pinned_fact": 3, "decision": 1, "open_question": 0}
    assert forked["fork"]["chat_turns"] == 0

    # 新 Worktree 基于源会话当前 HEAD，分支固定 swarm/<new_sess_8>。
    short = forked["id"].split("-", 1)[1][:8]
    assert forked["workspace_mode"] == "isolated_worktree"
    assert forked["session_branch"] == f"swarm/{short}"
    assert Path(forked["worktree_path"]).is_dir()
    assert forked["head_commit_sha"] == source["head_commit_sha"]
    worktree_list = _git(repo, "worktree", "list", "--porcelain").replace("\\", "/")
    assert forked["worktree_path"].replace("\\", "/") in worktree_list

    await _delete(client, forked["id"])
    await _delete(client, source["id"])


# ---------------------------------------------------------------------------
# 2. Fork 重锚：未变 fresh / 变更 stale / 删除 missing
# ---------------------------------------------------------------------------


async def test_fork_reanchors_changed_and_deleted_files(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_git_repo(workdir / "repo")
    project = await _add_project(client, repo)
    source = await _create_session(client, project["id"], title="锚点源会话")
    source_wt = Path(source["worktree_path"])

    with _db() as db:
        for relative in ("src/keep.py", "src/changed.py", "src/removed.py"):
            _add_anchor(db, source["id"], source_wt, relative)
        old_hashes = {
            relative: _sha(source_wt / relative)
            for relative in ("src/keep.py", "src/changed.py", "src/removed.py")
        }

    # 外部改动基线：在源会话 Worktree 提交（新 HEAD 会带上变更后的内容）。
    (source_wt / "src" / "changed.py").write_text("VALUE = 'after-checkpoint'\n", encoding="utf-8")
    _git(source_wt, "rm", "-q", "src/removed.py")
    new_head = _commit_all(source_wt, "external change before fork")

    response = await client.post(f"/api/v1/sessions/{source['id']}/fork", json={})
    print("\n[fork anchors]", json.dumps(response.json().get("fork"), ensure_ascii=False))
    assert response.status_code == 201, response.text
    forked = response.json()
    assert forked["head_commit_sha"] == new_head
    assert forked["fork"]["source_head_sha"] == new_head

    with _db() as db:
        anchors = {row["target_path"]: row for row in db.list_anchors(forked["id"])}
    print(
        "\n[anchor statuses]",
        {path: (row["status"], row["stale_reason"]) for path, row in anchors.items()},
    )
    assert set(anchors) == {"src/keep.py", "src/changed.py", "src/removed.py"}
    assert anchors["src/keep.py"]["status"] == "fresh"
    assert anchors["src/keep.py"]["stale_reason"] == ""
    assert anchors["src/keep.py"]["content_sha256"] == old_hashes["src/keep.py"]
    assert anchors["src/changed.py"]["status"] == "stale"
    assert anchors["src/changed.py"]["stale_reason"] == FORK_STALE_REASON_CHANGED
    assert anchors["src/changed.py"]["content_sha256"] != old_hashes["src/changed.py"]
    assert anchors["src/removed.py"]["status"] == "missing"
    assert anchors["src/removed.py"]["stale_reason"] == FORK_STALE_REASON_MISSING
    assert forked["fork"]["anchors"] == {
        "fresh": 1,
        "stale": 1,
        "missing": 1,
        "unknown": 0,
        "total": 3,
    }
    assert forked["stale_anchor_count"] == 1
    assert forked["grounding_status"] == "stale"

    await _delete(client, forked["id"])
    await _delete(client, source["id"])


# ---------------------------------------------------------------------------
# 3. Fork 检查点校验 + 无 Worktree 源会话降级为 readonly_head
# ---------------------------------------------------------------------------


async def test_fork_checkpoint_validation_and_readonly_source(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_git_repo(workdir / "repo")
    project = await _add_project(client, repo)
    source = await _create_session(client, project["id"], title="源会话")
    other = await _create_session(client, project["id"], title="另一个会话")

    with _db() as db:
        turn = _add_turn(db, source["id"], role="user", content="turn", created_at=BASE_TS)
        foreign_turn = _add_turn(
            db, other["id"], role="user", content="别人的 turn", created_at=BASE_TS
        )

    both = await client.post(
        f"/api/v1/sessions/{source['id']}/fork",
        json={"from_turn_id": turn["id"], "from_wave": 1},
    )
    assert both.status_code == 400, both.text
    assert both.json()["detail"]["code"] == "FORK_CHECKPOINT_CONFLICT"

    foreign = await client.post(
        f"/api/v1/sessions/{source['id']}/fork", json={"from_turn_id": foreign_turn["id"]}
    )
    assert foreign.status_code == 404, foreign.text
    assert foreign.json()["detail"]["code"] == "FORK_TURN_NOT_FOUND"

    missing_wave = await client.post(
        f"/api/v1/sessions/{source['id']}/fork", json={"from_wave": 7}
    )
    assert missing_wave.status_code == 404, missing_wave.text
    assert missing_wave.json()["detail"]["code"] == "FORK_WAVE_NOT_FOUND"

    # plain 项目的只读会话没有 Worktree：仍可 Fork，但降级为 readonly_head 且不建分支。
    plain = workdir / "plain"
    plain.mkdir()
    (plain / "notes.txt").write_text("plain\n", encoding="utf-8")
    plain_project = await _add_project(client, plain)
    readonly = await _create_session(
        client, plain_project["id"], mode="readonly_head", title="只读源会话"
    )
    forked = await client.post(f"/api/v1/sessions/{readonly['id']}/fork", json={})
    assert forked.status_code == 201, forked.text
    body = forked.json()
    assert body["workspace_mode"] == "readonly_head"
    assert body["session_branch"] == ""
    assert Path(body["worktree_path"]) == plain

    for session_id in (body["id"], readonly["id"], other["id"], source["id"]):
        await _delete(client, session_id)


# ---------------------------------------------------------------------------
# 4. 同项目引用成功；跨项目 403；未声明读取 403；改文件后 stale
# ---------------------------------------------------------------------------


async def test_cross_session_reference_authorization_and_staleness(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_git_repo(workdir / "repo")
    project = await _add_project(client, repo)
    consumer = await _create_session(client, project["id"], title="引用方")
    origin = await _create_session(client, project["id"], title="被引用方")

    origin_wt = Path(origin["worktree_path"])
    (origin_wt / "docs").mkdir(exist_ok=True)
    reference_file = origin_wt / "docs" / "contract.md"
    reference_file.write_text(
        "\n".join(f"line {index}" for index in range(1, 61)) + "\n", encoding="utf-8"
    )
    original_sha = _sha(reference_file)

    with _db() as db:
        _add_turn(
            db,
            origin["id"],
            role="architect",
            content="LONG-" + "走偏细节" * 120,
            created_at=BASE_TS,
        )

    # 未声明引用 → 403，不允许隐式读取。
    denied_read = await client.get(
        f"/api/v1/sessions/{consumer['id']}/references/{origin['id']}/turns"
    )
    print("\n[undeclared read]", denied_read.status_code, json.dumps(denied_read.json(), ensure_ascii=False))
    assert denied_read.status_code == 403, denied_read.text
    assert denied_read.json()["detail"]["code"] == "REFERENCE_NOT_DECLARED"

    created = await client.post(
        f"/api/v1/sessions/{consumer['id']}/references",
        json={"target_session_id": origin["id"], "paths": ["docs/contract.md"]},
    )
    print("\n[reference created]", created.status_code, json.dumps(created.json(), ensure_ascii=False)[:600])
    assert created.status_code == 201, created.text
    reference = created.json()
    assert reference["status"] == "valid"
    assert reference["target_session_id"] == origin["id"]
    assert reference["source_session_id"] == consumer["id"]
    assert reference["paths"][0]["path"] == "docs/contract.md"
    assert reference["paths"][0]["sha256"] == original_sha
    assert "line 40" in reference["paths"][0]["excerpt"]
    assert "line 41" not in reference["paths"][0]["excerpt"], "只冻结前 40 行片段"
    assert reference["paths"][0]["generated_at"] > 0

    # 授权后读取：只有 seq/角色/≤120 字摘要，没有正文。
    allowed_read = await client.get(
        f"/api/v1/sessions/{consumer['id']}/references/{origin['id']}/turns"
    )
    assert allowed_read.status_code == 200, allowed_read.text
    turns = allowed_read.json()["turns"]
    assert len(turns) == 1
    assert turns[0]["seq"] == 1
    assert len(turns[0]["excerpt"]) <= 120
    assert "走偏细节" * 31 not in allowed_read.text, "只给 ≤120 字摘要，绝不返回正文"

    # 同一项目引用列表：valid。
    listed = await client.get(f"/api/v1/sessions/{consumer['id']}/references")
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["status"] == "valid"

    # 源文件被外部修改 → GET references 惰性校验为 stale。
    reference_file.write_text("彻底改写\n", encoding="utf-8")
    stale_list = await client.get(f"/api/v1/sessions/{consumer['id']}/references")
    print("\n[reference after edit]", json.dumps(stale_list.json(), ensure_ascii=False)[:600])
    assert stale_list.status_code == 200, stale_list.text
    stale = stale_list.json()[0]
    assert stale["status"] == "stale"
    assert stale["paths"][0]["status"] == "stale"
    assert "changed" in stale["paths"][0]["stale_reason"]

    # 跨项目引用 → 403 CROSS_PROJECT_REFERENCE_DENIED。
    other_repo = _make_git_repo(workdir / "other-repo")
    other_project = await _add_project(client, other_repo)
    foreign = await _create_session(client, other_project["id"], title="别的项目会话")
    cross = await client.post(
        f"/api/v1/sessions/{consumer['id']}/references",
        json={"target_session_id": foreign["id"], "paths": ["README.md"]},
    )
    print("\n[cross-project 403]", cross.status_code, json.dumps(cross.json(), ensure_ascii=False))
    assert cross.status_code == 403, cross.text
    detail = cross.json()["detail"]
    assert detail["code"] == "CROSS_PROJECT_REFERENCE_DENIED"
    assert detail["consumer_project_id"] == project["id"]
    assert detail["target_project_id"] == other_project["id"]

    for session_id in (foreign["id"], origin["id"], consumer["id"]):
        await _delete(client, session_id)


# ---------------------------------------------------------------------------
# 5. Wave 检查点同样只继承结算前的记忆
# ---------------------------------------------------------------------------


async def test_fork_from_wave_checkpoint_filters_memory_by_settlement_time(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_git_repo(workdir / "repo")
    project = await _add_project(client, repo)
    source = await _create_session(client, project["id"], title="Wave 源会话")

    with _db() as db:
        run = db.create_run(
            session_id=source["id"],
            title="Run 1",
            goal="Wave 检查点",
            repo_path=source["worktree_path"],
        )
        db.ensure_wave(source["id"], run["id"], 1, status="done")
        with db.tx() as conn:
            conn.execute(
                "UPDATE waves SET created_at = ?, updated_at = ? WHERE run_id = ? AND wave = 1",
                (BASE_TS + 50, BASE_TS + 50, run["id"]),
            )
        kept = [
            _add_memory(
                db,
                source["id"],
                category="decision",
                title=f"结算前决策 {index}",
                content="保留",
                created_at=BASE_TS + index,
            )
            for index in (1, 2)
        ]
        dropped = [
            _add_memory(
                db,
                source["id"],
                category="decision",
                title=f"结算后决策 {index}",
                content="丢弃",
                created_at=BASE_TS + 100 + index,
            )
            for index in (1, 2)
        ]

    response = await client.post(
        f"/api/v1/sessions/{source['id']}/fork", json={"from_wave": 1}
    )
    assert response.status_code == 201, response.text
    forked = response.json()
    assert forked["forked_from_wave"] == 1
    assert forked["forked_from_turn_id"] == ""
    assert forked["fork"]["memory"] == {"pinned_fact": 0, "decision": 2, "open_question": 0}

    with _db() as db:
        titles = [item["title"] for item in db.list_memory(forked["id"], limit=100)]
    assert sorted(titles) == sorted(item["title"] for item in kept)
    assert all(item["title"] not in titles for item in dropped)

    await _delete(client, forked["id"])
    await _delete(client, source["id"])


# ---------------------------------------------------------------------------
# 6. Snapshot：树 + 最近 50 turn 摘要 + 锚点统计 + 记忆四分区，无正文
# ---------------------------------------------------------------------------


async def test_snapshot_returns_summaries_without_full_turn_bodies(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_git_repo(workdir / "repo")
    project = await _add_project(client, repo)
    session = await _create_session(client, project["id"], title="快照会话")

    with _db() as db:
        run = db.create_run(
            session_id=session["id"],
            title="Run 1",
            goal="验证完整快照",
            repo_path=session["worktree_path"],
        )
        db.ensure_wave(session["id"], run["id"], 1, status="done")
        card = db.create_card(
            session_id=session["id"],
            run_id=run["id"],
            role="backend",
            title="卡片 1",
            goal="实现接口",
            wave=1,
        )
        for index in range(1, 61):
            _add_turn(
                db,
                session["id"],
                role="user" if index % 2 else "architect",
                content=f"T{index:02d}-" + "超长正文" * 60,
                created_at=BASE_TS + index,
            )
        worktree = Path(session["worktree_path"])
        _add_anchor(db, session["id"], worktree, "src/keep.py", status="fresh")
        _add_anchor(db, session["id"], worktree, "src/changed.py", status="stale")
        _add_anchor(db, session["id"], worktree, "src/removed.py", status="missing")
        _add_memory(
            db, session["id"], category="pinned_fact", title="事实", content="内容", created_at=BASE_TS
        )
        _add_memory(
            db, session["id"], category="decision", title="决策", content="内容", created_at=BASE_TS
        )
        _add_memory(
            db, session["id"], category="open_question", title="疑问", content="内容", created_at=BASE_TS
        )
        _add_memory(
            db, session["id"], category="evidence_ledger", title="证据", content="内容", created_at=BASE_TS
        )

    response = await client.get(f"/api/v1/sessions/{session['id']}/snapshot")
    assert response.status_code == 200, response.text
    payload = response.json()

    assert payload["project"]["id"] == project["id"]
    assert payload["session"]["id"] == session["id"]
    assert payload["runs"][0]["waves"][0]["cards"][0]["id"] == card["id"]

    turns = payload["turns"]
    assert len(turns) == 50, "只保留最近 50 轮"
    assert [turn["seq"] for turn in turns] == list(range(11, 61))
    assert all(len(turn["excerpt"]) <= 120 for turn in turns)
    assert all(set(turn) == {"seq", "role", "excerpt", "truncated"} for turn in turns)
    assert turns[-1]["truncated"] is True
    # `turns` 是摘要（≤120 字），但 `messages` 按设计就是 chat_turns 全文（对话流渲染用），
    # 所以「不得出现完整正文」只能约束摘要，不能对整个响应体断言。
    assert all("超长正文" * 60 not in turn["excerpt"] for turn in turns)
    messages = payload.get("messages") or []
    assert messages, "messages 应是 chat_turns 全文"
    assert any("超长正文" in str(item.get("content") or "") for item in messages)

    anchors = payload["anchors"]
    assert (anchors["fresh"], anchors["stale"], anchors["missing"], anchors["total"]) == (1, 1, 1, 3)
    assert {item["target_path"] for item in anchors["items"]} == {
        "src/keep.py",
        "src/changed.py",
        "src/removed.py",
    }

    memory = payload["memory"]
    assert set(memory) == {"pinned_fact", "decision", "open_question", "evidence_ledger"}
    assert all(len(memory[key]) == 1 for key in memory)

    await _delete(client, session["id"])


# ---------------------------------------------------------------------------
# 7. 回归：同一时钟 tick（Windows 15.6ms）内「检查点之后」的记忆不得继承
# ---------------------------------------------------------------------------


async def test_memory_added_after_checkpoint_in_same_clock_tick_is_not_inherited(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    """``created_at`` 与检查点 turn **完全相等**，但 ``source_turn_seq`` 更大。"""
    repo = _make_git_repo(workdir / "repo")
    project = await _add_project(client, repo)
    source = await _create_session(client, project["id"], title="同刻污染源会话")

    with _db() as db:
        checkpoint = _add_turn(
            db, source["id"], role="user", content="检查点", created_at=BASE_TS + 10
        )
        # 检查点之后的 turn：Windows 上 time.time() 粒度约 15.6ms，两者时间戳相同。
        late_turn = _add_turn(
            db,
            source["id"],
            role="architect",
            content="检查点之后几毫秒",
            created_at=float(checkpoint["created_at"]),
        )
        assert late_turn["created_at"] == checkpoint["created_at"], "前置条件：同一时钟 tick"
        assert int(late_turn["seq"]) > int(checkpoint["seq"])

        late = _add_memory(
            db,
            source["id"],
            category="pinned_fact",
            title="事实 2（晚到）",
            content="检查点之后才产生，时间戳与检查点完全相同",
            created_at=float(checkpoint["created_at"]),
            source_turn_seq=int(late_turn["seq"]),
        )
        # 默认写入路径必须自动取当前 MAX(chat_turns.seq)，不依赖调用方传参。
        auto = _add_memory(
            db,
            source["id"],
            category="pinned_fact",
            title="事实 3（自动 seq）",
            content="未显式传 source_turn_seq",
            created_at=float(checkpoint["created_at"]),
        )
        assert int(auto["source_turn_seq"]) == int(late_turn["seq"])

    response = await client.post(
        f"/api/v1/sessions/{source['id']}/fork",
        json={"from_turn_id": checkpoint["id"], "title": "同刻 fork"},
    )
    assert response.status_code == 201, response.text
    forked = response.json()

    with _db() as db:
        inherited = db.list_memory(forked["id"], limit=100)
        source_rows = db.list_memory(source["id"], limit=100)

    titles = [item["title"] for item in inherited]
    print(
        "\n[memory tick table]\n"
        "| title | created_at | source_turn_seq | checkpoint_seq | inherited |\n"
        "|---|---|---|---|---|\n"
        + "\n".join(
            f"| {item['title']} | {item['created_at']!r} | {item['source_turn_seq']} | "
            f"{checkpoint['seq']} | {item['title'] in titles} |"
            for item in source_rows
        )
    )
    assert late["title"] not in titles, "同一时间戳但晚于检查点的记忆绝不能继承"
    assert auto["title"] not in titles
    assert forked["fork"]["memory"] == {"pinned_fact": 0, "decision": 0, "open_question": 0}
    assert titles == []
    assert forked["fork"]["chat_turns"] == 0

    await _delete(client, forked["id"])
    await _delete(client, source["id"])


# ---------------------------------------------------------------------------
# 8. 回归：同一时刻但序号 ≤ 检查点 → 必须继承（不许修成反向漏继承）
# ---------------------------------------------------------------------------


async def test_memory_before_checkpoint_with_equal_timestamp_is_inherited(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_git_repo(workdir / "repo")
    project = await _add_project(client, repo)
    source = await _create_session(client, project["id"], title="同刻正常源会话")

    with _db() as db:
        checkpoint = _add_turn(
            db, source["id"], role="user", content="检查点", created_at=BASE_TS + 10
        )
        on_time = _add_memory(
            db,
            source["id"],
            category="pinned_fact",
            title="事实 1（准点）",
            content="由检查点 turn 自身产出的记忆",
            created_at=float(checkpoint["created_at"]),
            source_turn_seq=int(checkpoint["seq"]),
        )
        assert on_time["created_at"] == checkpoint["created_at"]
        assert int(on_time["source_turn_seq"]) == int(checkpoint["seq"])

    response = await client.post(
        f"/api/v1/sessions/{source['id']}/fork",
        json={"from_turn_id": checkpoint["id"], "title": "准点 fork"},
    )
    assert response.status_code == 201, response.text
    forked = response.json()

    with _db() as db:
        inherited = db.list_memory(forked["id"], limit=100)
        source_rows = db.list_memory(source["id"], limit=100)

    titles = [item["title"] for item in inherited]
    print(
        "\n[memory equal-ts table]\n"
        "| title | created_at | source_turn_seq | checkpoint_seq | inherited |\n"
        "|---|---|---|---|---|\n"
        + "\n".join(
            f"| {item['title']} | {item['created_at']!r} | {item['source_turn_seq']} | "
            f"{checkpoint['seq']} | {item['title'] in titles} |"
            for item in source_rows
        )
    )
    assert titles == [on_time["title"]], "同刻但序号 ≤ 检查点必须在检查点之前"
    assert forked["fork"]["memory"] == {"pinned_fact": 1, "decision": 0, "open_question": 0}

    await _delete(client, forked["id"])
    await _delete(client, source["id"])


# ---------------------------------------------------------------------------
# 9. 回归：空基线哈希的锚点必须是 unknown，且拖累 grounding（不许谎报 healthy）
# ---------------------------------------------------------------------------


async def test_anchor_without_baseline_hash_becomes_unknown_and_degrades_grounding(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_git_repo(workdir / "repo")
    project = await _add_project(client, repo)
    source = await _create_session(client, project["id"], title="空基线锚点源会话")
    source_wt = Path(source["worktree_path"])

    with _db() as db:
        anchor = db.upsert_context_anchor(
            session_id=source["id"],
            anchor_type="file",
            target_path="src/changed.py",
            content_sha256="",  # 没有基线哈希
            file_mtime=(source_wt / "src" / "changed.py").stat().st_mtime,
            file_size=(source_wt / "src" / "changed.py").stat().st_size,
            status="fresh",
        )
        assert anchor["content_sha256"] == ""

    # 文件真的变了：若用空基线与重算值比较，会被误判成 fresh。
    (source_wt / "src" / "changed.py").write_text("CH = 2\n", encoding="utf-8")

    response = await client.post(f"/api/v1/sessions/{source['id']}/fork", json={})
    assert response.status_code == 201, response.text
    forked = response.json()

    with _db() as db:
        anchors = db.list_anchors(forked["id"], limit=100)
        counts = db.refresh_session_grounding(forked["id"])
        refreshed = db.get_session(forked["id"]) or {}

    print(
        "\n[anchor no baseline]",
        {
            "status": [(row["target_path"], row["status"], row["stale_reason"]) for row in anchors],
            "fork_anchors": forked["fork"]["anchors"],
            "grounding_status": forked["grounding_status"],
            "refresh_counts": counts,
            "grounding_after_refresh": refreshed.get("grounding_status"),
        },
    )
    assert len(anchors) == 1
    assert anchors[0]["status"] == "unknown"
    assert anchors[0]["stale_reason"] == FORK_STALE_REASON_NO_BASELINE
    assert anchors[0]["content_sha256"] == "", "没有基线就不许把本次重算写成已验证哈希"
    assert forked["fork"]["anchors"] == {
        "fresh": 0,
        "stale": 0,
        "missing": 0,
        "unknown": 1,
        "total": 1,
    }
    assert forked["grounding_status"] == "degraded"
    assert forked["stale_anchor_count"] == 0
    assert counts["unknown"] == 1
    assert refreshed.get("grounding_status") == "degraded", "unknown 绝不能算 healthy"

    await _delete(client, forked["id"])
    await _delete(client, source["id"])
