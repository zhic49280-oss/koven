"""v11 定向测试：``chat_turns.segments_json`` 的落库与旧调用兼容。

只覆盖本卡改动：

1. 迁移 v11 真的加列，且有序片段能原样往返（顺序保真）；
2. 空片段落 ``[]``，读回空列表；
3. 不传 ``segments`` 的旧调用继续可用，列值保持空串（旧格式），读回 ``[]``。
"""

from __future__ import annotations

from pathlib import Path

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.migrations import MIGRATIONS


def _db(tmp_path: Path) -> tuple[SwarmDB, str]:
    db = SwarmDB(tmp_path / "swarm.db")
    project = db.create_project(name="片段项目", root_path=str(tmp_path / "repo"))
    session = db.create_session(project_id=str(project["id"]), title="片段会话")
    return db, str(session["id"])


def test_v11_adds_segments_column_and_round_trips_order(tmp_path: Path) -> None:
    db, session_id = _db(tmp_path)
    try:
        assert db.schema_version == MIGRATIONS[-1][0]
        columns = {
            str(row["name"])
            for row in db.connection.execute("PRAGMA table_info(chat_turns)").fetchall()
        }
        assert "segments_json" in columns

        segments = [
            {"kind": "text", "text": "先读文件。"},
            {"kind": "tool", "name": "read_file", "call_id": "call_1"},
            {"kind": "text", "text": "再查日志。"},
            {"kind": "tool", "name": "read_file", "call_id": "call_2"},
        ]
        turn = db.add_chat_turn(
            session_id=session_id,
            role="architect",
            content="先读文件。再查日志。",
            segments=segments,
        )

        # 单条读回与列表读回都必须保持真实顺序，而不是按 kind 分组。
        assert turn["segments"] == segments
        assert db.list_turns(session_id) == [turn]
        assert [item["kind"] for item in turn["segments"]] == [
            "text",
            "tool",
            "text",
            "tool",
        ]
    finally:
        db.close()


def test_empty_segments_persist_as_empty_list(tmp_path: Path) -> None:
    db, session_id = _db(tmp_path)
    try:
        turn = db.add_chat_turn(
            session_id=session_id,
            role="architect",
            content="没有工具调用的一轮",
            segments=[],
        )
        assert turn["segments"] == []
        raw = db.connection.execute(
            "SELECT segments_json FROM chat_turns WHERE id = ?", (turn["id"],)
        ).fetchone()
        assert raw["segments_json"] == "[]"
    finally:
        db.close()


def test_legacy_call_without_segments_keeps_old_format(tmp_path: Path) -> None:
    db, session_id = _db(tmp_path)
    try:
        # 旧调用方不传 segments：行为与升级前完全一致，只是多读出一个空列表。
        turn = db.add_chat_turn(
            session_id=session_id,
            role="user",
            content="旧调用",
            attachments=[{"id": "att-1"}],
            tool_calls=[{"name": "read_file", "args": {}, "ok": True}],
        )
        assert turn["segments"] == []
        assert turn["attachments"] == [{"id": "att-1"}]
        assert turn["tool_calls"] == [{"name": "read_file", "args": {}, "ok": True}]
        raw = db.connection.execute(
            "SELECT segments_json FROM chat_turns WHERE id = ?", (turn["id"],)
        ).fetchone()
        assert raw["segments_json"] == ""
    finally:
        db.close()
