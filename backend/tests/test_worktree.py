"""P2-04 验收：Windows 安全 Git Worktree 管理器（真 git，全部落在 ``.tmp/``）。

覆盖 05 P2-04 的可执行硬验收标准与防敷衍红线：

1. **创建**：分支真实存在、路径 ``< 90`` 字符、``git status`` 干净、HEAD 等于基线；
2. **junction 安全**（最关键）：主仓 ``node_modules/`` 放 3 个 1MB 文件 → ``link_deps``
   → 断言 Worktree 体积 ``< 1MB``（证明是链接不是复制）→ ``unlink_deps`` → 断言主仓
   3 个文件仍在、字节数不变；再 ``remove`` 一次确认删除路径不会误伤主仓；
3. **删除**：目录消失、``git worktree list`` 不再包含、会话分支仍在；
4. **并发**：两个 session 同时创建互不干扰，主仓分支不被切换；
5. **plain 目录**：抛 ``WORKTREE_UNSUPPORTED`` 的明确异常，且不落任何目录；
6. **孤儿**：手删目录后的幽灵条目被 ``list_orphans`` 识别，``prune`` 后从 git 记录消失；
   数据根之外的 Worktree 同样被标记，主工作树永远不算孤儿。

本文件不 mock 任何 git 行为：全部用 ``subprocess`` 真跑，teardown 里 ``worktree prune``
并删除 ``.tmp/worktree``，不给宿主仓库留任何 worktree 记录。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from dev_swarm.core.worktree import (
    MAX_LINK_DELTA_BYTES,
    MAX_WORKTREE_PATH_LEN,
    WorktreeError,
    WorktreeManager,
    is_reparse_point,
)
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
#: DEV_SWARM_HOME 直接取 ``<repo>/.tmp/w``：worktree 短路径 = 68 + ``\wt\<8hex>\<8hex>``
#: = 89 字符（部署时 ``%LOCALAPPDATA%\DevSwarmDesktop`` 只有 63 字符，余量更大）。
#: 用单层短目录是为了让测试**在真实 90 上限下**跑，而不是放宽断言。
TMP_ROOT = REPO_ROOT / ".tmp" / "w"
#: 测试仓库与「越界 worktree」放在数据根**之外**（同级兄弟目录），才能验证孤儿判定。
REPOS_ROOT = REPO_ROOT / ".tmp" / "r"

GITIGNORE = "node_modules/\n.venv/\nvenv/\n.next/\ntarget/\n"


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _force_rmtree(path: Path) -> None:
    """测试侧清理：与生产实现同套路——先摘 reparse point，再 rmtree，绝不跟进目标。"""
    if not path.exists():
        return
    stack = [path]
    links: list[Path] = []
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    child = Path(entry.path)
                    if is_reparse_point(child):
                        links.append(child)
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(child)
        except OSError:
            continue
    for link in links:
        try:
            os.rmdir(link) if os.name == "nt" else os.unlink(link)
        except OSError:
            pass

    def _onerror(func, target, _exc):  # noqa: ANN001 - shutil 3.11 回调签名
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


def _git(cwd: Path | str, *args: str, check: bool = True) -> str:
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
    if check:
        assert completed.returncode == 0, (
            f"git {' '.join(args)} 失败（cwd={cwd}）：\n{completed.stderr}\n{completed.stdout}"
        )
    return (completed.stdout or "").strip()


def _make_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=False)
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "p204@example.com")
    _git(root, "config", "user.name", "P204 Worktree Test")
    _git(root, "config", "commit.gpgsign", "false")
    (root / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    (root / "README.md").write_text("# fixture repo\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "init")
    return root


def _project(repo: Path, project_id: str = "proj-1a2b3c4d") -> dict[str, str]:
    return {
        "id": project_id,
        "root_path": str(repo),
        "vcs_type": "git",
        "default_base_branch": "main",
    }


def _tree_size_no_follow(root: Path) -> int:
    """目录字节数，跳过 reparse point（否则会把主仓 node_modules 算进 Worktree）。"""
    total = 0
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if is_reparse_point(entry.path):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
        except OSError:
            continue
    return total


def _listing(repo: Path) -> list[str]:
    """``git worktree list`` 的路径列（git 输出正斜杠，统一 normcase）。"""
    raw = _git(repo, "worktree", "list", "--porcelain")
    return [
        os.path.normcase(line[len("worktree "):].replace("/", "\\"))
        for line in raw.splitlines()
        if line.startswith("worktree ")
    ]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module", autouse=True)
def _clean_tmp() -> Iterator[None]:
    _force_rmtree(TMP_ROOT)
    _force_rmtree(REPOS_ROOT)
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    REPOS_ROOT.mkdir(parents=True, exist_ok=True)
    yield
    _force_rmtree(TMP_ROOT)
    _force_rmtree(REPOS_ROOT)
    assert not TMP_ROOT.exists()
    assert not REPOS_ROOT.exists()
    # 不给仓库 .tmp 留空壳
    try:
        (REPO_ROOT / ".tmp").rmdir()
    except OSError:
        pass


@pytest.fixture
def env() -> Iterator[tuple[WorktreeManager, Path, AppPaths]]:
    paths = AppPaths(root=TMP_ROOT)
    manager = WorktreeManager(paths)
    repo = _make_repo(REPOS_ROOT / f"repo-{uuid.uuid4().hex[:8]}")
    try:
        yield manager, repo, paths
    finally:
        # teardown：先剥 junction，再逐个移除 worktree，最后 prune，保证仓库干净。
        raw = _git(repo, "worktree", "list", "--porcelain", check=False)
        for line in raw.splitlines():
            if not line.startswith("worktree "):
                continue
            wt = Path(line[len("worktree "):])
            if os.path.normcase(str(wt)) == os.path.normcase(str(repo)):
                continue
            if not wt.exists():
                continue
            manager.unlink_deps(wt)
            _git(repo, "worktree", "remove", "--force", str(wt), check=False)
        _git(repo, "worktree", "prune", check=False)
        _force_rmtree(repo)


# ---------------------------------------------------------------------------
# 1. 创建
# ---------------------------------------------------------------------------


def test_create_worktree_has_short_path_branch_and_clean_status(
    env: tuple[WorktreeManager, Path, AppPaths],
) -> None:
    manager, repo, paths = env
    project = _project(repo)
    short = manager.short_path(project["id"], "sess-11223344")

    assert len(str(short)) < MAX_WORKTREE_PATH_LEN, str(short)
    assert short.parent.parent == paths.wt_dir
    assert short.parent.name == "1a2b3c4d"  # proj- 前缀去掉后 8 hex
    assert short.name == "11223344"

    info = manager.create(project, "sess-11223344", "main", "swarm/11223344")

    assert Path(info["worktree_path"]) == short
    assert info["branch"] == "swarm/11223344"
    assert Path(info["worktree_path"]).is_dir()
    assert _git(short, "rev-parse", "--abbrev-ref", "HEAD") == "swarm/11223344"
    assert _git(short, "rev-parse", "HEAD") == _git(repo, "rev-parse", "main")
    assert _git(short, "status", "--porcelain") == ""
    # 主仓仍停在 main，未被切分支
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"

    manager.remove(project, "sess-11223344")
    assert not short.exists()
    # 分支保留（由 Merge Queue 决定何时删除）
    assert _git(repo, "rev-parse", "--verify", "swarm/11223344") != ""


# ---------------------------------------------------------------------------
# 2. junction 安全（最关键一条）
# ---------------------------------------------------------------------------


def test_link_deps_uses_junction_and_unlink_keeps_main_repo_files(
    env: tuple[WorktreeManager, Path, AppPaths],
) -> None:
    manager, repo, _paths = env
    project = _project(repo)

    node_modules = repo / "node_modules"
    node_modules.mkdir()
    payload = bytes(range(256)) * 4096  # 1 MiB
    for index in range(3):
        (node_modules / f"pkg{index}.bin").write_bytes(payload)
    assert sum(p.stat().st_size for p in node_modules.iterdir()) == 3 * len(payload)

    info = manager.create(project, "sess-22334455", "main", "swarm/22334455")
    worktree = Path(info["worktree_path"])
    size_before = _tree_size_no_follow(worktree)

    linked = manager.link_deps(repo, worktree)
    size_after = _tree_size_no_follow(worktree)
    delta = size_after - size_before

    assert [item["name"] for item in linked] == ["node_modules"]
    assert linked[0]["method"] in ("junction", "symlink")
    assert linked[0]["target"] == str(node_modules)
    assert is_reparse_point(worktree / "node_modules"), "node_modules 必须是 reparse point"
    # 未复制：Worktree 增量与绝对体积都必须 < 1MB
    assert delta < MAX_LINK_DELTA_BYTES, f"体积增量 {delta} 字节，疑似复制依赖"
    assert size_after < MAX_LINK_DELTA_BYTES, f"Worktree 体积 {size_after} 字节"
    # 通过链接读到的是主仓同一份内容
    assert sorted(p.name for p in (worktree / "node_modules").iterdir()) == [
        "pkg0.bin",
        "pkg1.bin",
        "pkg2.bin",
    ]
    assert (worktree / "node_modules" / "pkg0.bin").stat().st_size == len(payload)

    removed = manager.unlink_deps(worktree)
    assert str(worktree / "node_modules") in removed
    assert not os.path.lexists(worktree / "node_modules"), "junction 本身必须被摘掉"
    assert not is_reparse_point(worktree / "node_modules")

    # 最关键断言：主仓 node_modules 里的 3 个文件必须原封不动
    for index in range(3):
        target = node_modules / f"pkg{index}.bin"
        assert target.is_file(), f"主仓 {target} 被 junction 删除流程误伤"
        assert target.stat().st_size == len(payload)

    # 再走一次完整 remove：确认删除路径也不会顺带清空主仓
    manager.remove(project, "sess-22334455")
    assert not worktree.exists()
    for index in range(3):
        target = node_modules / f"pkg{index}.bin"
        assert target.is_file(), f"remove() 后主仓 {target} 丢失"
        assert target.stat().st_size == len(payload)
    assert _tree_size_no_follow(node_modules) == 3 * len(payload)


# ---------------------------------------------------------------------------
# 3. 删除
# ---------------------------------------------------------------------------


def test_remove_worktree_deletes_dir_and_keeps_branch(
    env: tuple[WorktreeManager, Path, AppPaths],
) -> None:
    manager, repo, _paths = env
    project = _project(repo)

    info = manager.create(project, "sess-33445566", "main", "swarm/33445566")
    worktree = Path(info["worktree_path"])
    (worktree / "card.txt").write_text("card output\n", encoding="utf-8")
    _git(worktree, "add", "-A")
    _git(worktree, "commit", "-m", "card work")
    (worktree / "untracked.tmp").write_text("junk\n", encoding="utf-8")  # 逼 --force

    # 依赖 junction 在场时 remove 也必须彻底删除（实测 git 单独 remove 会残留目录）
    node_modules = repo / "node_modules"
    node_modules.mkdir()
    (node_modules / "dep.bin").write_bytes(b"D" * 4096)
    manager.link_deps(repo, worktree)
    assert is_reparse_point(worktree / "node_modules")

    before = _listing(repo)
    assert os.path.normcase(str(worktree)) in before

    result = manager.remove(project, "sess-33445566")

    assert result["pruned"] is True
    assert result["branch_kept"] is True
    assert result["unlinked"] == [str(worktree / "node_modules")]
    assert not worktree.exists()
    assert (node_modules / "dep.bin").stat().st_size == 4096  # 主仓依赖未被误删
    after = _listing(repo)
    assert os.path.normcase(str(worktree)) not in after
    assert len(after) == len(before) - 1
    # 分支仍在，且带着 worktree 里那次提交
    assert _git(repo, "rev-parse", "--verify", "swarm/33445566") != ""
    assert _git(repo, "log", "-1", "--format=%s", "swarm/33445566") == "card work"


# ---------------------------------------------------------------------------
# 4. 并发
# ---------------------------------------------------------------------------


def test_two_sessions_create_worktrees_concurrently(
    env: tuple[WorktreeManager, Path, AppPaths],
) -> None:
    manager, repo, _paths = env
    project = _project(repo)
    sessions = ("sess-aaaa1111", "sess-bbbb2222")

    def _create(session_id: str) -> dict[str, str]:
        return manager.create(project, session_id, "main", f"swarm/{session_id[-8:]}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        infos = list(pool.map(_create, sessions))

    paths = [Path(info["worktree_path"]) for info in infos]
    assert paths[0] != paths[1]
    assert all(path.is_dir() for path in paths)
    assert {info["branch"] for info in infos} == {"swarm/aaaa1111", "swarm/bbbb2222"}

    # 内容隔离：只在 A 里写未跟踪文件，B 必须看不见、index 必须干净
    (paths[0] / "SESSION.txt").write_text(sessions[0], encoding="utf-8")
    assert (paths[0] / "SESSION.txt").read_text(encoding="utf-8") == sessions[0]
    assert not (paths[1] / "SESSION.txt").exists()
    assert "SESSION.txt" not in _git(paths[1], "status", "--porcelain")
    assert "SESSION.txt" in _git(paths[0], "status", "--porcelain")
    assert len(_listing(repo)) == 3  # 主工作树 + 2 个会话
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert manager.list_orphans(repo) == []

    for session_id in sessions:
        manager.remove(project, session_id)
    assert len(_listing(repo)) == 1


# ---------------------------------------------------------------------------
# 5. plain 目录
# ---------------------------------------------------------------------------


def test_plain_directory_project_raises_unsupported(
    env: tuple[WorktreeManager, Path, AppPaths],
) -> None:
    manager, _repo, _paths = env
    plain = TMP_ROOT / "plain-project"
    plain.mkdir(parents=True, exist_ok=True)
    (plain / "notes.txt").write_text("not a git repo\n", encoding="utf-8")
    project = {"id": "proj-deadbeef", "root_path": str(plain), "vcs_type": "plain"}

    with pytest.raises(WorktreeError) as excinfo:
        manager.create(project, "sess-cccc3333", "main", "swarm/cccc3333")

    error = excinfo.value
    assert error.code == "WORKTREE_UNSUPPORTED"
    assert "worktree" in error.message.lower()
    assert error.hint  # 必须给可执行的引导
    assert not manager.short_path(project["id"], "sess-cccc3333").exists()


# ---------------------------------------------------------------------------
# 6. 孤儿识别与 prune
# ---------------------------------------------------------------------------


def test_list_orphans_detects_ghost_and_prune_clears_it(
    env: tuple[WorktreeManager, Path, AppPaths],
) -> None:
    manager, repo, _paths = env
    project = _project(repo)

    kept = manager.create(project, "sess-1111aaaa", "main", "swarm/1111aaaa")
    ghost = manager.create(project, "sess-2222bbbb", "main", "swarm/2222bbbb")
    outside = REPOS_ROOT / "outside-wt"
    _git(repo, "worktree", "add", "-b", "swarm/outside", str(outside), "main")

    # 模拟目录被人工删除，git 记录还留着 → 幽灵条目
    _force_rmtree(Path(ghost["worktree_path"]))

    orphans = {os.path.normcase(item["path"]): item for item in manager.list_orphans(repo)}
    ghost_key = os.path.normcase(str(Path(ghost["worktree_path"]).resolve()))
    outside_key = os.path.normcase(str(outside.resolve()))
    assert ghost_key in orphans
    assert "missing" in orphans[ghost_key]["reason"]
    assert outside_key in orphans
    assert "outside_dev_swarm_home" in orphans[outside_key]["reason"]
    # 正常 worktree 与主工作树都不是孤儿
    assert os.path.normcase(str(Path(kept["worktree_path"]).resolve())) not in orphans
    assert os.path.normcase(str(repo.resolve())) not in orphans

    manager.prune(repo)

    remaining = {os.path.normcase(item["path"]) for item in manager.list_orphans(repo)}
    assert ghost_key not in remaining, "prune 后幽灵条目必须从 git 记录消失"
    assert outside_key in remaining, "prune 不删除仍存在的越界 worktree（需人工处理）"
    assert not any(
        line.startswith("prunable")
        for line in _git(repo, "worktree", "list", "--porcelain").splitlines()
    )

    _git(repo, "worktree", "remove", "--force", str(outside))
    manager.remove(project, "sess-1111aaaa")
    assert manager.list_orphans(repo) == []
    assert len(_listing(repo)) == 1


def test_short_path_rejects_overlong_home() -> None:
    """DEV_SWARM_HOME 太深时，短路径断言必须硬失败而不是悄悄创建。"""
    deep = TMP_ROOT / ("d" * 40) / ("e" * 30)
    manager = WorktreeManager(AppPaths(root=deep))
    with pytest.raises(WorktreeError) as excinfo:
        manager.short_path("proj-1a2b3c4d", "sess-11223344")
    assert excinfo.value.code == "WORKTREE_PATH_TOO_LONG"
    assert not deep.exists() or not any(deep.rglob("11223344"))
