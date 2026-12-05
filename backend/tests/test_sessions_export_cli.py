"""``koven sessions export`` 测试（Hermes 对照判决 #5）。

旧配置键 ``sessions.export_jsonl`` 已删除，导出改为显式命令：

* ``koven sessions export <id>`` / ``--all``，``--format jsonl|md``，``--out DIR``；
* 打印落盘后的**真实路径**与真实条数；
* 没会话不生成空文件、不建数据库；
* 会话 id 与 ``--all`` 必须二选一（都给/都不给 → exit 2）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from koven.cli import main
from koven.core.db import SwarmDB
from koven.storage.paths import AppPaths


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "home"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(target))
    return target


def _seed_session(home: Path, *, title: str = "导出测试", turns: int = 2) -> str:
    db = SwarmDB(AppPaths(home).db_path)
    try:
        project = db.create_project(name="demo", root_path=str(home / "repo"))
        session = db.create_session(project_id=project["id"], title=title)
        for index in range(turns):
            db.add_chat_turn(
                session_id=session["id"],
                role="user" if index % 2 == 0 else "assistant",
                content=f"第 {index} 条消息",
            )
        return str(session["id"])
    finally:
        db.close()


def _paths_in(stdout: str) -> list[Path]:
    return [Path(chunk.strip()) for chunk in stdout.split("→ ")[1:]]


def test_missing_database_says_nothing_to_export(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["sessions", "export", "--all", "--home", str(home)])
    out = capsys.readouterr().out

    assert code == 0
    assert "没有会话" in out
    assert not (home / "exports").exists()
    assert not AppPaths(home).db_path.exists()  # 不建库


def test_empty_database_does_not_write_files(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = SwarmDB(AppPaths(home).db_path)  # 建库（有项目但没有会话）
    try:
        db.create_project(name="empty", root_path=str(home / "repo"))
    finally:
        db.close()

    code = main(["sessions", "export", "--all", "--home", str(home)])
    out = capsys.readouterr().out

    assert code == 0
    assert "没有会话" in out
    assert not (home / "exports").exists()


def test_export_all_jsonl_prints_real_paths_and_counts(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    session_id = _seed_session(home, title="jsonl 会话", turns=3)
    out_dir = tmp_path / "export-out"

    code = main(
        [
            "sessions",
            "export",
            "--all",
            "--home",
            str(home),
            "--out",
            str(out_dir),
        ]
    )
    out = capsys.readouterr().out

    assert code == 0
    assert "共导出 1 个会话（3 轮）" in out
    path = out_dir / f"{session_id}.jsonl"
    assert path.is_file()
    assert str(path) in out

    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 4  # 1 行会话头 + 3 轮
    header = json.loads(lines[0])
    assert header["type"] == "session"
    assert header["id"] == session_id
    assert header["title"] == "jsonl 会话"
    first_turn = json.loads(lines[1])
    assert first_turn["type"] == "turn"
    assert first_turn["role"] == "user"
    assert first_turn["content"] == "第 0 条消息"


def test_export_single_session_markdown(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    session_id = _seed_session(home, title="md 会话", turns=2)

    code = main(
        ["sessions", "export", session_id, "--home", str(home), "--format", "md"]
    )
    out = capsys.readouterr().out

    assert code == 0
    assert "共导出 1 个会话（2 轮）" in out
    session_line = next(line for line in out.splitlines() if session_id in line)
    printed = _paths_in(session_line)[0]
    assert printed.is_file()
    assert printed.parent.name.startswith("sessions-")
    assert printed.parent.parent.name == "exports"
    assert printed.name == f"{session_id}.md"

    text = printed.read_text(encoding="utf-8")
    assert "# md 会话" in text
    assert "## 1. user" in text
    assert "第 0 条消息" in text


def test_session_id_and_all_are_mutually_exclusive(home: Path) -> None:
    assert main(["sessions", "export", "--home", str(home)]) == 2
    assert main(["sessions", "export", "sess-x", "--all", "--home", str(home)]) == 2


def test_unknown_session_id_exits_nonzero(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _seed_session(home, title="existing", turns=1)

    code = main(["sessions", "export", "sess-missing", "--home", str(home)])
    err = capsys.readouterr().err

    assert code == 1
    assert "会话不存在" in err
