"""P3-08 硬验收 1：``core.fs_watcher`` 只扫锚定文件 / 500ms 内 stale / A-011 事件流。

全部使用**真** ``SwarmDB`` + 真文件系统（落在仓库 ``.tmp/fs-watcher/<uuid>``），
不 mock ``stat`` / SHA / 锚点写库。每个用例独立 home 与 workspace，teardown 递归删除。
"""

from __future__ import annotations

import os
import shutil
import time
import uuid
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.fs_watcher import DEFAULT_POLL_INTERVAL_MS, FsWatcher, sha256_file
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp" / "fs-watcher"


class RecordingBus:
    """最小事件总线替身：只记录 publish 到的信封。"""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def publish(self, envelope: Mapping[str, Any]) -> Mapping[str, Any]:
        self.events.append(dict(envelope))
        return envelope

    def types(self) -> list[str]:
        return [str(getattr(event.get("type"), "value", event.get("type"))) for event in self.events]

    def of_type(self, name: str) -> list[dict[str, Any]]:
        return [event for event in self.events if str(getattr(event.get("type"), "value", "")) == name]


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    base = TMP_ROOT / uuid.uuid4().hex[:10]
    home = base / "home"
    home.mkdir(parents=True)
    workspace = base / "ws"
    workspace.mkdir(parents=True)
    db = SwarmDB(AppPaths(str(home)).db_path)
    project = db.create_project(name="p3-08-watch", root_path=str(workspace))
    session = db.create_session(
        project_id=str(project["id"]),
        title="fs-watcher",
        workspace_mode="plain",
        worktree_path=str(workspace),
        base_branch="main",
    )
    bus = RecordingBus()
    try:
        yield SimpleNamespace(
            base=base,
            db=db,
            workspace=workspace,
            project=project,
            session=str(session["id"]),
            bus=bus,
        )
    finally:
        db.close()
        shutil.rmtree(base, ignore_errors=True)


def make_watcher(env: SimpleNamespace, *, interval_ms: int = 100) -> FsWatcher:
    return FsWatcher(
        env.db,
        session_id=env.session,
        workspace_root=str(env.workspace),
        interval_ms=interval_ms,
        event_bus=env.bus,
    )


def anchor(env: SimpleNamespace, rel: str, *, content: str | None = None) -> dict[str, Any]:
    path = env.workspace / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if content is not None:
        path.write_text(content, encoding="utf-8")
    stat = path.stat()
    sha = "" if path.is_dir() else sha256_file(path)
    return env.db.upsert_context_anchor(
        session_id=env.session,
        anchor_type="file",
        target_path=rel,
        workspace_key="session",
        project_id=str(env.project["id"]),
        content_sha256=sha,
        file_mtime=stat.st_mtime,
        file_size=stat.st_size,
        status="fresh",
    )


def wait_until(predicate: Callable[[], bool], *, timeout: float = 3.0) -> float:
    started = time.perf_counter()
    while time.perf_counter() - started < timeout:
        if predicate():
            return (time.perf_counter() - started) * 1000.0
        time.sleep(0.01)
    raise AssertionError(f"等待超时（{timeout}s）：条件始终不成立")


def latest_anchor(env: SimpleNamespace, rel: str) -> dict[str, Any]:
    rows = env.db.list_anchors(env.session, target_path=rel)
    assert rows, f"{rel} 没有锚点"
    return rows[-1]


# ---------------------------------------------------------------------------
# 1. 默认周期 + 500ms 内 stale
# ---------------------------------------------------------------------------


def test_default_poll_interval_is_500ms() -> None:
    assert DEFAULT_POLL_INTERVAL_MS == 500


def test_anchored_file_change_becomes_stale_within_500ms(env: SimpleNamespace) -> None:
    original = "print('v1')\n"
    anchor(env, "app.py", content=original)
    watcher = make_watcher(env, interval_ms=100)
    try:
        assert watcher.start() is True
        (env.workspace / "app.py").write_text("print('v2 changed externally')\n", encoding="utf-8")
        elapsed_ms = wait_until(
            lambda: latest_anchor(env, "app.py")["status"] == "stale"
        )
    finally:
        watcher.stop()

    assert elapsed_ms < 500, f"stale 检测耗时 {elapsed_ms:.1f}ms，超出 500ms 预算"
    row = latest_anchor(env, "app.py")
    assert row["status"] == "stale"
    assert "sha256" in str(row["stale_reason"])
    session = env.db.get_session(env.session) or {}
    assert session["grounding_status"] == "stale"
    stale_events = env.bus.of_type("context.stale.detected")
    assert stale_events, "未推送 context.stale.detected"
    payload = stale_events[-1]["payload"]
    assert payload["path"] == "app.py" and payload["status"] == "stale"
    print(f"\n[P3-08] extern change -> stale latency: {elapsed_ms:.1f}ms (interval=100ms)")


# ---------------------------------------------------------------------------
# 2. 未锚定文件不触发
# ---------------------------------------------------------------------------


def test_unanchored_file_change_does_not_trigger(env: SimpleNamespace) -> None:
    anchor(env, "app.py", content="anchored\n")
    watcher = make_watcher(env, interval_ms=50)
    try:
        watcher.start()
        before = watcher.scan_count
        (env.workspace / "other.py").write_text("nobody anchored me\n", encoding="utf-8")
        (env.workspace / "new_dir").mkdir()
        (env.workspace / "new_dir" / "x.py").write_text("x\n", encoding="utf-8")
        wait_until(lambda: watcher.scan_count >= before + 3, timeout=2.0)
        assert watcher.changes_total == 0
        assert env.bus.events == []
        assert latest_anchor(env, "app.py")["status"] == "fresh"
    finally:
        watcher.stop()


# ---------------------------------------------------------------------------
# 3. 删除 → missing
# ---------------------------------------------------------------------------


def test_deleted_anchored_file_becomes_missing(env: SimpleNamespace) -> None:
    anchor(env, "gone.py", content="to be deleted\n")
    watcher = make_watcher(env, interval_ms=50)
    try:
        watcher.start()
        (env.workspace / "gone.py").unlink()
        wait_until(lambda: latest_anchor(env, "gone.py")["status"] == "missing")
    finally:
        watcher.stop()

    row = latest_anchor(env, "gone.py")
    assert row["status"] == "missing"
    assert row["content_sha256"] == ""
    events = env.db.list_anchor_events(env.session, target_path="gone.py")
    assert [event["event"] for event in events][-2:] == ["fresh", "missing"]
    assert events[-1]["source"] == "watcher"
    payload = env.bus.of_type("context.stale.detected")[-1]["payload"]
    assert payload["status"] == "missing" and payload["path"] == "gone.py"


# ---------------------------------------------------------------------------
# 4. 事件流：old/new sha、seq 单调、时间正序
# ---------------------------------------------------------------------------


def test_anchor_events_record_old_and_new_sha_in_order(env: SimpleNamespace) -> None:
    original = "a = 1\n"
    anchor(env, "mod.py", content=original)
    old_sha = sha256_file(env.workspace / "mod.py")
    watcher = make_watcher(env, interval_ms=50)
    try:
        watcher.start()
        (env.workspace / "mod.py").write_text("a = 2 and b = 3\n", encoding="utf-8")
        wait_until(lambda: latest_anchor(env, "mod.py")["status"] == "stale")
    finally:
        watcher.stop()

    events = env.db.list_anchor_events(env.session, target_path="mod.py")
    assert [event["event"] for event in events] == ["fresh", "stale"]
    stale = events[-1]
    assert stale["source"] == "watcher"
    assert "sha256" in stale["reason"]
    assert stale["old_sha256"] == old_sha
    assert stale["new_sha256"] == sha256_file(env.workspace / "mod.py")
    assert stale["new_sha256"] != stale["old_sha256"]
    seqs = [int(event["seq"]) for event in events]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)


# ---------------------------------------------------------------------------
# 5. 内容相同（仅 mtime 抖动）→ 不写库
# ---------------------------------------------------------------------------


def test_touch_without_content_change_writes_nothing(env: SimpleNamespace) -> None:
    anchor(env, "stable.py", content="same content\n")
    watcher = make_watcher(env, interval_ms=50)
    try:
        watcher.start()
        before_events = len(env.db.list_anchor_events(env.session, target_path="stable.py"))
        target = env.workspace / "stable.py"
        future = time.time() + 10
        os.utime(target, (future, future))
        before = watcher.scan_count
        wait_until(lambda: watcher.scan_count >= before + 3, timeout=2.0)
        assert watcher.changes_total == 0
        assert env.bus.events == []
        assert latest_anchor(env, "stable.py")["status"] == "fresh"
        assert len(env.db.list_anchor_events(env.session, target_path="stable.py")) == before_events
    finally:
        watcher.stop()


# ---------------------------------------------------------------------------
# 6. start/stop 幂等 + 重启不重复写事件
# ---------------------------------------------------------------------------


def test_start_stop_are_idempotent_and_restart_writes_no_duplicates(env: SimpleNamespace) -> None:
    anchor(env, "idem.py", content="idempotent\n")
    watcher = make_watcher(env, interval_ms=50)
    assert watcher.start() is True
    assert watcher.start() is False, "重复 start 必须幂等返回 False"
    assert watcher.stop() is True
    assert watcher.stop() is False, "未运行时 stop 必须返回 False"

    events_before = env.db.list_anchor_events(env.session, target_path="idem.py")
    restarted = make_watcher(env, interval_ms=50)
    try:
        assert restarted.start() is True
        before = restarted.scan_count
        wait_until(lambda: restarted.scan_count >= before + 2, timeout=2.0)
        assert env.db.list_anchor_events(env.session, target_path="idem.py") == events_before
    finally:
        restarted.stop()


# ---------------------------------------------------------------------------
# 7. 单文件异常不拖死轮询
# ---------------------------------------------------------------------------


def test_single_file_error_does_not_kill_polling(env: SimpleNamespace) -> None:
    (env.workspace / "dir_target").mkdir()
    anchor(env, "dir_target", content=None)  # 路径是目录：SHA 读取必然失败
    anchor(env, "healthy.py", content="healthy v1\n")
    watcher = make_watcher(env, interval_ms=50)
    try:
        watcher.start()
        wait_until(lambda: watcher.error_count >= 1, timeout=2.0)
        assert watcher.is_running, "单文件异常把轮询线程拖死了"
        (env.workspace / "healthy.py").write_text("healthy v2 external\n", encoding="utf-8")
        wait_until(lambda: latest_anchor(env, "healthy.py")["status"] == "stale")
    finally:
        watcher.stop()
    assert "不是常规文件" in watcher.last_error or watcher.error_count >= 1


# ---------------------------------------------------------------------------
# 8. 同一路径多个锚点 scope：一次变更全部失效
# ---------------------------------------------------------------------------


def test_multiple_anchor_rows_for_same_path_all_go_stale(env: SimpleNamespace) -> None:
    rel = "shared.py"
    anchor(env, rel, content="scope a\n")
    env.db.upsert_context_anchor(
        session_id=env.session,
        anchor_type="file_slice",
        target_path=rel,
        workspace_key="card:card-1",
        project_id=str(env.project["id"]),
        symbol_name="handler",
        line_start=1,
        line_end=3,
        content_sha256=sha256_file(env.workspace / rel),
        status="fresh",
    )
    watcher = make_watcher(env, interval_ms=50)
    try:
        watcher.start()
        (env.workspace / rel).write_text("scope a changed\n", encoding="utf-8")
        wait_until(
            lambda: all(row["status"] == "stale" for row in env.db.list_anchors(env.session, target_path=rel))
        )
    finally:
        watcher.stop()
    rows = env.db.list_anchors(env.session, target_path=rel)
    assert len(rows) == 2
    assert {row["workspace_key"] for row in rows} == {"session", "card:card-1"}
    watcher_events = [
        event
        for event in env.db.list_anchor_events(env.session, target_path=rel)
        if event["source"] == "watcher"
    ]
    assert len(watcher_events) == 2
