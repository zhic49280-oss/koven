"""P1-05 行为测试：AppPaths / ConfigStore / 日志脱敏 / 外部目录零污染。

所有磁盘操作只发生在仓库内 ``.tmp/fixture-home``（通过 ``DEV_SWARM_HOME`` 注入），
不写 C 盘用户目录；每个用例结束由 fixture 清理并关闭本模块安装的日志 Handler。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
from pathlib import Path

import pytest

from dev_swarm.storage import (
    CONFIG_FILENAMES,
    MANAGED_DIRS,
    AppPaths,
    ConfigStore,
    PathEscapeError,
    redact_secrets,
    setup_logging,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp"
FIXTURE_HOME = TMP_ROOT / "fixture-home"

SK_SECRET = "sk-abcdef1234567890"
BEARER_SECRET = "Bearer abcdefghijklmnop1234"
AIZA_SECRET = "AIzaSyDummyKey1234567890"
GHP_SECRET = "ghp_abcdefghijklmnop6789"


def _file_count(directory: Path) -> int:
    """递归统计目录内文件数；目录不存在返回 0。"""
    if not directory.exists():
        return 0
    total = 0
    for _dirpath, _dirnames, filenames in os.walk(directory, onerror=lambda _e: None):
        total += len(filenames)
    return total


def _file_set(directory: Path) -> set[str]:
    if not directory.exists():
        return set()
    found: set[str] = set()
    for dirpath, _dirnames, filenames in os.walk(directory, onerror=lambda _e: None):
        for name in filenames:
            found.add(str(Path(dirpath) / name))
    return found


def _close_managed_logger(logger) -> None:
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


@pytest.fixture()
def fixture_home(monkeypatch: pytest.MonkeyPatch):
    """隔离数据根：``<repo>/.tmp/fixture-home``，并注入 DEV_SWARM_HOME。"""
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    _close_managed_logger(logging.getLogger("dev_swarm"))
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)


# ---------------------------------------------------------------------------
# AppPaths
# ---------------------------------------------------------------------------


def test_app_paths_env_override_creates_all_dirs(fixture_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 即使 LOCALAPPDATA 指向别处，DEV_SWARM_HOME 也必须完全优先。
    monkeypatch.setenv("LOCALAPPDATA", str(TMP_ROOT / "should-not-be-used"))

    paths = AppPaths()
    assert paths.root == FIXTURE_HOME.resolve()

    for name in MANAGED_DIRS:
        assert (paths.root / name).is_dir(), f"缺少受管目录 {name}"
    assert paths.config_dir == paths.root / "config"
    assert paths.db_path == paths.root / "db" / "swarm.db"
    assert paths.log_path == paths.root / "logs" / "backend.log"

    # 幂等：重复构造不报错、目录仍在。
    AppPaths()
    for name in MANAGED_DIRS:
        assert (paths.root / name).is_dir()

    assert not (TMP_ROOT / "should-not-be-used").exists()


def test_default_root_falls_back_to_localappdata(monkeypatch: pytest.MonkeyPatch) -> None:
    base = FIXTURE_HOME / "localappdata-fallback"
    shutil.rmtree(base, ignore_errors=True)
    monkeypatch.delenv("DEV_SWARM_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(base))
    try:
        paths = AppPaths()
        assert paths.root == (base / "DevSwarmDesktop").resolve()
        assert paths.logs_dir.is_dir()
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_worktree_root_rejects_traversal(fixture_home: Path) -> None:
    paths = AppPaths()
    valid = paths.worktree_root("a1b2c3d4", "0123abcd")
    assert valid == paths.root / "wt" / "a1b2c3d4" / "0123abcd"
    assert paths.is_inside(valid)

    for bad in ("..", ".", "../evil", "..\\evil", "a/b", "a\\b", "", "x\x00y", "bad.", "C:", "a:b"):
        with pytest.raises(PathEscapeError):
            paths.worktree_root(bad, "0123abcd")
        with pytest.raises(PathEscapeError):
            paths.worktree_root("a1b2c3d4", bad)

    with pytest.raises(PathEscapeError):
        paths.resolve_inside(paths.root.parent / "escaped")
    assert not (paths.root.parent / "escaped").exists()
    assert paths.is_inside(paths.root / "config" / "settings.json")


# ---------------------------------------------------------------------------
# ConfigStore
# ---------------------------------------------------------------------------


def test_config_store_manages_six_files_and_whitelist(fixture_home: Path) -> None:
    store = ConfigStore(AppPaths())
    created = store.ensure_all()
    assert {path.name for path in created} == set(CONFIG_FILENAMES)
    for name in CONFIG_FILENAMES:
        assert json.loads(store.path(name).read_text(encoding="utf-8")) == {}

    with pytest.raises(ValueError):
        store.read("../settings.json")
    with pytest.raises(ValueError):
        store.write("secrets.dpapi", {})


def test_corrupt_json_is_quarantined_not_raised(fixture_home: Path) -> None:
    store = ConfigStore(AppPaths())
    target = store.path("settings.json")
    target.write_text("{ this is not json", encoding="utf-8")

    assert store.read("settings.json") == {}
    backup = target.with_name("settings.json.corrupt")
    assert backup.read_text(encoding="utf-8") == "{ this is not json"
    assert not target.exists()
    # 再次读取仍是默认值，不会因 .corrupt 备份反复报错。
    assert store.read("settings.json") == {}

    # 合法 JSON 但根节点不是对象，同样视为损坏并备份。
    store.path("providers.json").write_text("[]", encoding="utf-8")
    assert store.read("providers.json") == {}
    assert store.path("providers.json").with_name("providers.json.corrupt").is_file()


def test_concurrent_updates_are_atomic_and_lossless(fixture_home: Path) -> None:
    store = ConfigStore(AppPaths())
    store.write("settings.json", {"counter": 0})

    errors: list[BaseException] = []
    parsed_reads: list[dict] = []
    writers = 8
    per_writer = 50
    start = threading.Barrier(writers + 1)

    def writer() -> None:
        try:
            start.wait()
            for _ in range(per_writer):
                store.update(
                    "settings.json",
                    lambda current: {**current, "counter": int(current.get("counter", 0)) + 1},
                )
        except BaseException as exc:  # noqa: BLE001 - 在线程内收集后主线程断言
            errors.append(exc)

    def reader() -> None:
        try:
            start.wait()
            for _ in range(200):
                data = store.read("settings.json")
                if not isinstance(data, dict) or "counter" not in data:
                    raise AssertionError(f"读到了非法配置：{data!r}")
                parsed_reads.append(data)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer) for _ in range(writers)]
    threads.append(threading.Thread(target=reader))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads), "并发测试线程未退出"
    assert not errors, errors

    final_text = store.path("settings.json").read_text(encoding="utf-8")
    final = json.loads(final_text)
    # 读-改-写在锁内完成：8×50 次自增一次都不能丢。
    assert final["counter"] == writers * per_writer
    assert len(parsed_reads) == 200
    # os.replace 后不留半截临时文件。
    leftovers = [p.name for p in store.config_dir.iterdir() if p.suffix == ".tmp"]
    assert leftovers == []


# ---------------------------------------------------------------------------
# 日志脱敏
# ---------------------------------------------------------------------------


def test_log_file_never_contains_plaintext_secrets(fixture_home: Path) -> None:
    paths = AppPaths()
    logger = setup_logging(paths)
    try:
        logger.info("provider=%s auth=%s", SK_SECRET, BEARER_SECRET)
        logger.info("google=%s github=%s", AIZA_SECRET, GHP_SECRET)
        for handler in logger.handlers:
            handler.flush()

        text = paths.log_path.read_text(encoding="utf-8")
        assert SK_SECRET not in text
        assert BEARER_SECRET not in text
        assert AIZA_SECRET not in text
        assert GHP_SECRET not in text
        assert "sk-****7890" in text
        assert "Bearer ****1234" in text
        assert "AIza****7890" in text
        assert "ghp_****6789" in text
        # 脱敏幂等：再次 redact 不会把掩码继续破坏。
        assert redact_secrets("sk-****7890") == "sk-****7890"
    finally:
        _close_managed_logger(logger)


# ---------------------------------------------------------------------------
# 外部数据目录零污染
# ---------------------------------------------------------------------------


def test_no_files_written_to_hermes_or_claude_dirs(fixture_home: Path) -> None:
    appdata = os.environ.get("APPDATA", "")
    external = [Path.home() / ".hermes"]
    if appdata:
        external.append(Path(appdata) / "Claude")

    before_counts = {str(path): _file_count(path) for path in external}
    before_sets = {str(path): _file_set(path) for path in external}

    isolated = fixture_home / "isolated"
    paths = AppPaths(isolated)
    store = ConfigStore(paths)
    store.write("settings.json", {"theme": "dark"})
    assert store.read("settings.json") == {"theme": "dark"}
    logger = setup_logging(paths)
    try:
        logger.info("secret=%s", SK_SECRET)
        for handler in logger.handlers:
            handler.flush()
    finally:
        _close_managed_logger(logger)

    after_counts = {str(path): _file_count(path) for path in external}
    after_sets = {str(path): _file_set(path) for path in external}

    assert after_counts == before_counts, (before_counts, after_counts)
    assert after_sets == before_sets, {
        key: sorted(after_sets[key] - before_sets[key]) for key in after_sets
    }
    # 反向确认：数据确实只落在隔离目录内。
    assert paths.root.is_relative_to(TMP_ROOT.resolve())
    assert paths.log_path.is_file()
