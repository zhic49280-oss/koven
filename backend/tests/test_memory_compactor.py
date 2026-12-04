"""P3-08 硬验收 2：``core.memory_compactor`` 零 LLM 确定性四分区折叠。

全部使用**真** ``SwarmDB`` + 真 ``chat_turns`` / ``working_memory_items`` /
``context_anchors``，落在仓库 ``.tmp/memory-compactor/<uuid>``。唯一被替身化的
对象是可选 ``handoff`` 可调用体（它代表模型调用），用于计数与捕获输入。
"""

from __future__ import annotations

import re
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dev_swarm.api.sessions import SessionSnapshotOut
from dev_swarm.core.db import SwarmDB
from dev_swarm.core.fs_watcher import sha256_file
from dev_swarm.core.memory_compactor import (
    HANDOFF_SECTIONS,
    PARTITION_NAMES,
    MemoryCompactor,
)
from dev_swarm.core.session_manager import SessionManager
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp" / "memory-compactor"
HINT_RE = re.compile(r"\[compacted: (\d+) turns folded, (\d+) anchors stale, re-read required\]")
SENTINEL = "SECRET_OLD_TURN_BODY_9f3a"


class Recorder:
    """handoff 替身：记录被调用次数与完整输入，可返回固定文本。"""

    def __init__(self, reply: str = "handoff-output") -> None:
        self.calls: list[str] = []
        self.reply = reply

    def __call__(self, prompt: str) -> str:
        self.calls.append(prompt)
        return self.reply


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    base = TMP_ROOT / uuid.uuid4().hex[:10]
    home = base / "home"
    home.mkdir(parents=True)
    workspace = base / "ws"
    workspace.mkdir(parents=True)
    db = SwarmDB(AppPaths(str(home)).db_path)
    project = db.create_project(name="p3-08-fold", root_path=str(workspace))
    session = db.create_session(
        project_id=str(project["id"]),
        title="compactor",
        workspace_mode="plain",
        worktree_path=str(workspace),
        base_branch="main",
    )
    try:
        yield SimpleNamespace(
            base=base,
            db=db,
            workspace=workspace,
            project=project,
            session=str(session["id"]),
        )
    finally:
        db.close()
        shutil.rmtree(base, ignore_errors=True)


def seed_turns(env: SimpleNamespace, count: int, *, sentinel: str = SENTINEL) -> list[dict[str, Any]]:
    turns = []
    for index in range(count):
        body = f"turn-{index:02d} " + ("payload " * 12) + sentinel
        turns.append(
            env.db.add_chat_turn(
                session_id=env.session,
                role="user" if index % 2 == 0 else "assistant",
                content=body,
            )
        )
    return turns


def add_anchor(
    env: SimpleNamespace, rel: str, *, status: str = "fresh"
) -> dict[str, Any]:
    path = env.workspace / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"content of {rel}\n", encoding="utf-8")
    stat = path.stat()
    return env.db.upsert_context_anchor(
        session_id=env.session,
        anchor_type="file",
        target_path=rel,
        workspace_key="session",
        project_id=str(env.project["id"]),
        content_sha256=sha256_file(path),
        file_mtime=stat.st_mtime,
        file_size=stat.st_size,
        status=status,
        stale_reason="test fixture stale" if status == "stale" else "",
    )


def add_memory(
    env: SimpleNamespace,
    category: str,
    content: str,
    *,
    title: str = "",
    anchor_id: str = "",
    evidence_id: str = "",
) -> dict[str, Any]:
    return env.db.add_memory_item(
        session_id=env.session,
        category=category,
        title=title or category,
        content=content,
        anchor_id=anchor_id,
        evidence_id=evidence_id,
    )


def compaction_rows(env: SimpleNamespace) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in env.db.connection.execute(
            "SELECT * FROM compaction_runs WHERE session_id = ? ORDER BY id", (env.session,)
        ).fetchall()
    ]


def turn_rows(env: SimpleNamespace) -> list[dict[str, Any]]:
    return env.db.list_turns(env.session, limit=1_000)


# ---------------------------------------------------------------------------
# 1. 40 轮折叠：LLM 调用 = 0，Active Decisions 逐字保留，四分区齐全
# ---------------------------------------------------------------------------


def test_forty_turn_fold_makes_zero_llm_calls_and_keeps_decisions_verbatim(
    env: SimpleNamespace,
) -> None:
    seed_turns(env, 40)
    decisions = [
        "**决定 1**：所有写库必须经 core/db.py；禁止 api 直接 SQL。",
        "决定 2：\n- 保留 A-011 事件流\n- 禁止改写（原文含换行）",
    ]
    for content in decisions:
        add_memory(env, "decision", content, title="decision")
    add_memory(env, "open_question", "handoff 是否默认关闭？")
    add_memory(env, "evidence_ledger", "pytest -q → 434 passed", evidence_id="ev-434")
    add_anchor(env, "src/app.py", status="fresh")
    add_memory(
        env,
        "pinned_fact",
        "app.py 的入口在 main()",
        anchor_id=add_anchor(env, "src/main.py", status="fresh")["id"],
    )

    recorder = Recorder()
    compactor = MemoryCompactor(env.db, handoff=recorder, handoff_enabled=False)
    result = compactor.fold(env.session, context_window=4_000)

    assert result.folded is True
    assert result.folded_count == 30, f"期望折叠 40-2-8=30 轮，实际 {result.folded_count}"
    assert result.llm_calls == 0
    assert recorder.calls == [], "默认折叠路径不得产生任何模型调用"
    assert result.active_decisions == tuple(decisions), "Active Decisions 必须逐字保留"
    assert result.partitions["Active Decisions"] == "\n".join(decisions)
    for content in decisions:
        assert content in result.markdown

    for name in PARTITION_NAMES:
        assert f"## {name}" in result.markdown, f"缺少分区 {name}"
    match = HINT_RE.search(result.hint)
    assert match, f"提示语格式不符：{result.hint!r}"
    assert int(match.group(1)) == 30
    assert "re-read required" in result.output and result.hint in result.output

    rows = turn_rows(env)
    assert sum(int(row["is_compacted"] or 0) for row in rows) == 30
    assert {row["compacted_group_id"] for row in rows if int(row["is_compacted"])} == {result.group_id}

    runs = compaction_rows(env)
    assert len(runs) == 1
    assert runs[0]["stage"] == "committed"
    assert runs[0]["shadowed_from_seq"] == 3 and runs[0]["shadowed_to_seq"] == 32
    assert int(runs[0]["freed_tokens"]) > 0
    print(
        f"\n[P3-08] 40-turn fold: llm_calls={result.llm_calls}, "
        f"folded={result.folded_count}, freed_tokens={result.freed_tokens}, "
        f"decisions_verbatim={result.active_decisions == tuple(decisions)}"
    )


# ---------------------------------------------------------------------------
# 2. 未超预算不折叠、不写表
# ---------------------------------------------------------------------------


def test_below_budget_does_not_fold_or_write(env: SimpleNamespace) -> None:
    seed_turns(env, 5)
    compactor = MemoryCompactor(env.db)
    result = compactor.fold(env.session, context_window=1_000_000)

    assert result.folded is False
    assert result.reason == "below_budget"
    assert result.folded_count == 0
    assert compaction_rows(env) == []
    assert all(int(row["is_compacted"] or 0) == 0 for row in turn_rows(env))
    # 即便不折叠，也应能输出四分区（供 UI / 调试复用）
    for name in PARTITION_NAMES:
        assert f"## {name}" in result.markdown


# ---------------------------------------------------------------------------
# 3. 轮数触发线（无 context_window 也可）
# ---------------------------------------------------------------------------


def test_turn_count_trigger_folds_without_window_pressure(env: SimpleNamespace) -> None:
    seed_turns(env, 40)
    compactor = MemoryCompactor(env.db)
    result = compactor.fold(env.session, context_window=None, turn_trigger=40)

    assert result.folded is True
    assert result.folded_count == 30
    assert result.pressure_before is None
    assert result.llm_calls == 0


# ---------------------------------------------------------------------------
# 4. 四分区映射 + stale pinned fact + 提示列出 stale 路径
# ---------------------------------------------------------------------------


def test_partitions_mark_stale_pinned_facts_and_list_paths(env: SimpleNamespace) -> None:
    seed_turns(env, 12)
    fresh_anchor = add_anchor(env, "src/fresh.py", status="fresh")
    stale_anchor = add_anchor(env, "src/stale.py", status="stale")
    add_memory(env, "decision", "只允许确定性折叠", title="d1")
    add_memory(env, "pinned_fact", "fresh.py 导出 run()", anchor_id=fresh_anchor["id"])
    add_memory(env, "pinned_fact", "stale.py 的接口已可能变化", anchor_id=stale_anchor["id"])
    add_memory(env, "open_question", "是否需要 P3-09 证据门禁？")
    add_memory(env, "evidence_ledger", "check_import_layers PASS", evidence_id="ev-layers")

    compactor = MemoryCompactor(env.db)
    result = compactor.fold(env.session, force=True, keep_recent_turns=2)

    assert result.folded is True
    pinned = result.partitions["Fresh|Stale Pinned Facts"]
    assert "(fresh) fresh.py 导出 run()" in pinned
    assert "[anchor: src/fresh.py]" in pinned
    assert "(stale) stale.py 的接口已可能变化" in pinned
    assert result.partitions["Open Questions"] == "是否需要 P3-09 证据门禁？"
    assert "ev-layers: check_import_layers PASS" in result.partitions["Evidence Ledger"]
    assert result.stale_anchor_paths == ("src/stale.py",)
    assert "src/stale.py" in result.hint


# ---------------------------------------------------------------------------
# 5. handoff 默认关闭：即使折叠后仍超阈值也零调用
# ---------------------------------------------------------------------------


def test_handoff_disabled_never_calls_model(env: SimpleNamespace) -> None:
    seed_turns(env, 40)
    recorder = Recorder()
    compactor = MemoryCompactor(env.db, handoff=recorder, handoff_enabled=False)
    result = compactor.fold(env.session, context_window=500, keep_recent_turns=8)

    assert result.folded is True
    assert result.pressure_after is not None and result.pressure_after >= 0.8
    assert result.handoff_used is False
    assert result.llm_calls == 0
    assert recorder.calls == []


# ---------------------------------------------------------------------------
# 6. handoff 开启：输入只含折叠索引（无旧 turn 正文），提示含 stale 路径
# ---------------------------------------------------------------------------


def test_handoff_input_contains_only_folded_index(env: SimpleNamespace) -> None:
    seed_turns(env, 40)
    add_anchor(env, "src/fresh.py", status="fresh")
    stale_anchor = add_anchor(env, "src/stale.py", status="stale")
    add_memory(env, "decision", "决定：handoff 只喂索引", title="d-handoff")
    add_memory(env, "pinned_fact", "stale.py 需要重读", anchor_id=stale_anchor["id"])
    add_memory(env, "evidence_ledger", "pytest tests/test_fs_watcher.py -v → 8 passed", evidence_id="ev-watch")

    recorder = Recorder(reply="## Primary Request\nhandoff body")
    compactor = MemoryCompactor(env.db, handoff=recorder, handoff_enabled=True)
    result = compactor.fold(env.session, context_window=500, keep_recent_turns=8)

    assert result.handoff_used is True
    assert result.llm_calls == 1
    assert len(recorder.calls) == 1
    prompt = recorder.calls[0]
    assert SENTINEL not in prompt, "handoff 输入泄露了旧 turn 正文"
    assert "turn-00" not in prompt and "turn-03" not in prompt
    assert "决定：handoff 只喂索引" in prompt
    assert "ev-watch" in prompt
    assert "src/stale.py" in prompt
    for section in HANDOFF_SECTIONS:
        assert section in prompt
    assert "handoff body" in result.output
    assert result.hint in result.output
    match = HINT_RE.search(result.hint)
    assert match and match.group(2) == "1"
    assert "src/stale.py" in result.hint


# ---------------------------------------------------------------------------
# 7. 折叠失败：compaction_runs 落 failed 且 turn 未被半标记
# ---------------------------------------------------------------------------


def test_fold_failure_marks_run_failed_without_partial_turns(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_turns(env, 40)
    compactor = MemoryCompactor(env.db)

    def boom(**_kwargs: Any) -> int:
        raise RuntimeError("simulated crash during fold")

    monkeypatch.setattr(env.db, "mark_turns_compacted", boom)
    with pytest.raises(RuntimeError, match="simulated crash"):
        compactor.fold(env.session, context_window=None)

    assert all(int(row["is_compacted"] or 0) == 0 for row in turn_rows(env)), "失败后不得半折叠"
    runs = compaction_rows(env)
    assert len(runs) == 1
    assert runs[0]["stage"] == "failed"
    assert runs[0]["error_code"] == "COMPACTOR_ERROR"


# ---------------------------------------------------------------------------
# 8. 快照透传压缩标记：前端分隔行需要真实轮数 + 组 id
# ---------------------------------------------------------------------------


def test_snapshot_exposes_compacted_flags_for_divider(env: SimpleNamespace) -> None:
    seed_turns(env, 5)
    result = MemoryCompactor(env.db).fold(
        env.session, force=True, keep_recent_turns=0, protect_head_turns=0
    )
    assert result.folded is True
    assert result.folded_count == 5

    snapshot = SessionManager(env.db).snapshot_tree(env.session)
    compacted = [
        message for message in snapshot["messages"] if int(message["is_compacted"]) == 1
    ]
    assert len(compacted) == 5, "分隔行轮数必须来自快照里的真实 is_compacted 行"
    assert {message["compacted_group_id"] for message in compacted} == {result.group_id}
    # 确定性折叠把索引写进 compaction_runs.meta.summary；快照只在组首轮挂一次。
    with_summary = [message for message in compacted if message["compacted_summary"]]
    assert len(with_summary) == 1
    summary = with_summary[0]["compacted_summary"]
    assert "## Partition Index" in summary
    assert "## Folded Turn Index (no bodies)" in summary
    assert "SECRET_OLD_TURN_BODY" not in summary, "摘要不得重放旧 turn 正文"
    # API 契约（extra="forbid"）必须接受这三个透传字段。
    SessionSnapshotOut.model_validate(snapshot)
