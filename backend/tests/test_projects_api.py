"""P2-03 验收：项目规范化、Git/Plain 探测与 Projects CRUD API。

四个必测场景（05 P2-03）：

1. 正常 Git 仓（``init`` + ``commit`` + 未跟踪文件）→ ``is_dirty=True``；
2. 刚 ``git init`` 无 commit 的空仓 → ``unborn_head=True`` 且不 500；
3. 普通非 Git 文件夹 → ``vcs_type="plain"``；
4. 不存在路径 → ``400 PATH_NOT_FOUND``。

额外覆盖：``E:/x`` 与 ``e:/x/`` 重复添加 → ``409 PROJECT_EXISTS``；``DELETE`` 后
磁盘源码与 ``.git`` 原样保留、DB 记录消失；添加仓库时事件循环最大延迟 ``< 50ms``；
``.git`` 为文件（linked worktree）同样识别为 Git；``AGENTS.md`` SHA256 优先于
``CLAUDE.md``。

所有磁盘操作只发生在仓库内 ``.tmp/``（``DEV_SWARM_HOME`` 注入），teardown 全量删除。
"""

from __future__ import annotations

import asyncio
import hashlib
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
from dev_swarm.core.db_async import install_event_loop_lag_meter
from dev_swarm.core.project_manager import DEFAULT_PROJECT_ID, normalize_path, probe
from dev_swarm.runtime import handshake
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp"
FIXTURE_HOME = TMP_ROOT / "projects-home"
FIXTURE_REPOS = TMP_ROOT / "projects-repos"

TOKEN = "p203" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}

API = "/api/v1/projects"


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _rmtree(path: Path) -> None:
    """Windows 下 `.git` 内有只读文件，rmtree 需要先清只读位。"""

    def _onerror(func, target, _exc):  # noqa: ANN001 - shutil 3.11 回调签名
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


def _git(cwd: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "--no-optional-locks", *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, (
        f"git {' '.join(args)} 失败 (cwd={cwd}): {completed.stderr}"
    )
    return completed.stdout.strip()


def _init_repo(
    path: Path,
    *,
    branch: str = "main",
    commit: bool = True,
    agents_md: str | None = None,
    untracked: bool = True,
) -> Path:
    """建真实 Git 仓；``commit=False`` 时只 ``git init``（unborn HEAD）。"""
    path.mkdir(parents=True, exist_ok=False)
    _git(path, "init", "-q", f"--initial-branch={branch}")
    if agents_md is not None:
        (path / "AGENTS.md").write_text(agents_md, encoding="utf-8")
    if commit:
        (path / "app.py").write_text("print('hello')\n", encoding="utf-8")
        _git(path, "add", "app.py")
        if agents_md is not None:
            _git(path, "add", "AGENTS.md")
        _git(
            path,
            "-c",
            "user.name=Dev Swarm Test",
            "-c",
            "user.email=test@dev-swarm.local",
            "commit",
            "-q",
            "-m",
            "init",
        )
    if untracked:
        (path / "dirty-note.txt").write_text("untracked\n", encoding="utf-8")
    return path


def _alt_spelling(path: Path) -> str:
    """同一路径的另一种合法写法：小写盘符 + 正斜杠 + 尾分隔符。"""
    text = str(path)
    if len(text) >= 2 and text[1] == ":":
        text = text[0].lower() + text[1:]
    return text.replace("\\", "/") + "/"


def _source_snapshot(root: Path) -> dict[str, str]:
    """源码目录指纹：相对路径 -> 内容哈希（用于证明 DELETE 未改磁盘）。"""
    snapshot: dict[str, str] = {}
    for item in root.rglob("*"):
        if item.is_file():
            digest = hashlib.sha256(item.read_bytes()).hexdigest()
            snapshot[item.relative_to(root).as_posix()] = digest
    return snapshot


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def fixture_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """隔离数据根：DB 落在 ``.tmp/projects-home``，测试结束删除。"""
    _rmtree(FIXTURE_HOME)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    _rmtree(FIXTURE_HOME)


@pytest.fixture()
def workdir() -> Iterator[Path]:
    """每个用例独立测试仓根目录，teardown 删除。"""
    root = FIXTURE_REPOS / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=False)
    yield root
    _rmtree(root)


@pytest.fixture()
async def client(fixture_home: Path):
    """httpx.ASGITransport 直连 FastAPI app（同一事件循环，可测延迟）。"""
    handshake.set_handshake_token(TOKEN)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://sidecar.test",
        headers=AUTH,
        timeout=60.0,
    ) as http_client:
        yield http_client
    handshake.clear_handshake_token()


async def _add(http_client: httpx.AsyncClient, path: str | Path, **extra: object) -> httpx.Response:
    payload: dict[str, object] = {"root_path": str(path)}
    payload.update(extra)
    return await http_client.post(API, json=payload)


# ---------------------------------------------------------------------------
# 场景 1：正常 Git 仓（dirty）+ AGENTS.md SHA256 + 默认基线
# ---------------------------------------------------------------------------


async def test_add_normal_git_repo_is_dirty_and_hashes_agents_md(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    agents = "# 团队规范\n只读参考仓。\n"
    repo = _init_repo(workdir / "normal-repo", agents_md=agents, untracked=True)

    response = await _add(client, repo)
    assert response.status_code == 201, response.text
    project = response.json()

    assert project["root_path"] == normalize_path(repo)
    assert project["vcs_type"] == "git"
    assert project["default_base_branch"] == "main"
    expected_sha = hashlib.sha256((repo / "AGENTS.md").read_bytes()).hexdigest()
    assert project["agents_md_sha256"] == expected_sha
    assert project["default_dod_commands_json"] == []
    # 列表与详情返回同一份记录
    listed = await client.get(API)
    assert listed.status_code == 200, listed.text
    # 普通模式默认工作区（id="default"）永远在列表里，这里只校验用户项目本身。
    assert [item["id"] for item in listed.json() if item["id"] != DEFAULT_PROJECT_ID] == [
        project["id"]
    ]
    detail = await client.get(f"{API}/{project['id']}")
    assert detail.status_code == 200 and detail.json()["id"] == project["id"]

    status_response = await client.get(f"{API}/{project['id']}/git-status")
    assert status_response.status_code == 200, status_response.text
    status = status_response.json()
    assert status["vcs_type"] == "git"
    assert status["current_branch"] == "main"
    assert status["is_dirty"] is True
    assert status["unborn_head"] is False
    assert len(status["head_sha"]) == 40
    assert status["head_sha"] == _git(repo, "rev-parse", "HEAD")
    assert status["agents_md_sha256"] == expected_sha


async def test_default_base_prefers_main_then_master(client: httpx.AsyncClient, workdir: Path) -> None:
    main_repo = _init_repo(workdir / "main-repo", branch="main")
    master_repo = _init_repo(workdir / "master-repo", branch="master")

    main_project = (await _add(client, main_repo)).json()
    master_project = (await _add(client, master_repo)).json()
    assert main_project["default_base_branch"] == "main"
    assert master_project["default_base_branch"] == "master"


async def test_agents_md_falls_back_to_claude_md(client: httpx.AsyncClient, workdir: Path) -> None:
    repo = _init_repo(workdir / "claude-repo", agents_md=None)
    claude = "# CLAUDE fallback\n"
    (repo / "CLAUDE.md").write_text(claude, encoding="utf-8")

    project = (await _add(client, repo)).json()
    assert project["agents_md_sha256"] == hashlib.sha256(
        (repo / "CLAUDE.md").read_bytes()
    ).hexdigest()


async def test_linked_worktree_dot_git_file_is_git(client: httpx.AsyncClient, workdir: Path) -> None:
    """``git worktree`` 的 ``.git`` 是文件而非目录，也必须识别为 Git。"""
    repo = _init_repo(workdir / "wt-base", branch="main")
    linked = workdir / "wt-linked"
    _git(repo, "worktree", "add", "-q", "-b", "feat/linked", str(linked))
    try:
        assert (linked / ".git").is_file()
        assert probe(linked)["vcs_type"] == "git"

        response = await _add(client, linked)
        assert response.status_code == 201, response.text
        project_id = response.json()["id"]
        status = (await client.get(f"{API}/{project_id}/git-status")).json()
        assert status["vcs_type"] == "git"
        assert status["current_branch"] == "feat/linked"
        assert status["unborn_head"] is False
    finally:
        _git(repo, "worktree", "remove", "--force", str(linked))


# ---------------------------------------------------------------------------
# 场景 2：unborn HEAD（git init 后无 commit）不得 500
# ---------------------------------------------------------------------------


async def test_unborn_head_repo_is_detected_without_error(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _init_repo(workdir / "unborn-repo", branch="main", commit=False, untracked=False)

    response = await _add(client, repo)
    assert response.status_code == 201, response.text
    project = response.json()
    assert project["vcs_type"] == "git"
    assert project["default_base_branch"] == "main"  # 无分支可列 → 用当前分支

    status_response = await client.get(f"{API}/{project['id']}/git-status")
    assert status_response.status_code == 200, status_response.text
    status = status_response.json()
    assert status["unborn_head"] is True
    assert status["head_sha"] == ""
    assert status["current_branch"] == "main"
    assert status["is_dirty"] is False


# ---------------------------------------------------------------------------
# 场景 3：普通文件夹（plain）
# ---------------------------------------------------------------------------


async def test_plain_directory_is_detected_and_not_500(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    plain = workdir / "plain-docs"
    plain.mkdir()
    (plain / "README.txt").write_text("no git here\n", encoding="utf-8")

    response = await _add(client, plain)
    assert response.status_code == 201, response.text
    project = response.json()
    assert project["vcs_type"] == "plain"
    assert project["default_base_branch"] == ""
    assert project["agents_md_sha256"] == ""

    status_response = await client.get(f"{API}/{project['id']}/git-status")
    assert status_response.status_code == 200, status_response.text
    status = status_response.json()
    assert status["vcs_type"] == "plain"
    assert status["is_dirty"] is False
    assert status["head_sha"] == ""
    assert status["unborn_head"] is False
    assert status["current_branch"] == ""


# ---------------------------------------------------------------------------
# 场景 4：不存在路径 → 400 PATH_NOT_FOUND
# ---------------------------------------------------------------------------


async def test_missing_path_returns_400_path_not_found(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    missing = workdir / "not-created" / "nope"
    assert not missing.exists()

    response = await _add(client, missing)
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "PATH_NOT_FOUND"
    assert detail["hint"], "错误必须带可执行引导语"
    assert str(missing) in detail["path"]

    # 失败不落库（列表里只剩普通模式的默认工作区）
    assert [p["id"] for p in (await client.get(API)).json()] == [DEFAULT_PROJECT_ID]


async def test_file_instead_of_directory_returns_400_not_a_directory(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    target = workdir / "single-file.py"
    target.write_text("print(1)\n", encoding="utf-8")

    response = await _add(client, target)
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "NOT_A_DIRECTORY"


async def test_unreadable_directory_returns_400_permission_denied(
    client: httpx.AsyncClient, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows 下难以构造真实 ACL 拒绝，直接让 scandir 抛 PermissionError。"""
    locked = workdir / "locked-dir"
    locked.mkdir()
    import dev_swarm.core.project_manager as pm

    real_scandir = os.scandir

    def _deny(path):  # noqa: ANN001 - 与 os.scandir 同签名
        if os.path.normcase(os.fspath(path)) == os.path.normcase(str(locked)):
            raise PermissionError(13, "Access is denied", str(path))
        return real_scandir(path)

    monkeypatch.setattr(pm.os, "scandir", _deny)
    response = await _add(client, locked)
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "PERMISSION_DENIED"
    assert detail["hint"]


# ---------------------------------------------------------------------------
# 重复路径（E:/x 与 e:/x/）→ 409 PROJECT_EXISTS
# ---------------------------------------------------------------------------


async def test_duplicate_path_with_alternate_spelling_returns_409(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _init_repo(workdir / "dup-repo")
    first = await _add(client, str(repo))
    assert first.status_code == 201, first.text

    alternate = _alt_spelling(repo)
    assert alternate != str(repo)
    second = await _add(client, alternate)
    assert second.status_code == 409, second.text
    detail = second.json()["detail"]
    assert detail["code"] == "PROJECT_EXISTS"
    assert detail["hint"]

    projects = [p for p in (await client.get(API)).json() if p["id"] != DEFAULT_PROJECT_ID]
    assert len(projects) == 1
    assert projects[0]["id"] == first.json()["id"]


async def test_normalize_path_unifies_drive_case_and_trailing_separator(workdir: Path) -> None:
    target = workdir / "CaseDir"
    target.mkdir()
    native = normalize_path(str(target))
    assert native == normalize_path(str(target) + os.sep)
    if len(native) >= 2 and native[1] == ":":
        lower = native[0].lower() + native[1:]
        assert native == normalize_path(lower.replace("\\", "/") + "/")
        assert native[0].isupper()


# ---------------------------------------------------------------------------
# DELETE：只删 DB 记录，磁盘源码原样保留
# ---------------------------------------------------------------------------


async def test_delete_removes_db_record_but_keeps_source_on_disk(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _init_repo(workdir / "keep-repo", agents_md="# keep\n")
    head_before = _git(repo, "rev-parse", "HEAD")
    snapshot_before = _source_snapshot(repo)
    assert snapshot_before

    created = await _add(client, repo)
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]

    response = await client.delete(f"{API}/{project_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == project_id
    assert body["deleted"] is True
    assert body["source_preserved"] is True
    assert body["root_path"] == normalize_path(repo)

    # 1) 磁盘文件逐字节未变，.git 仍是可用仓库
    assert repo.is_dir()
    assert (repo / "app.py").is_file()
    assert (repo / ".git").exists()
    assert _source_snapshot(repo) == snapshot_before
    assert _git(repo, "rev-parse", "HEAD") == head_before
    assert _git(repo, "status", "--porcelain") == "?? dirty-note.txt"

    # 2) DB 记录消失（HTTP 404 + DAL 直查）
    assert (await client.get(f"{API}/{project_id}")).status_code == 404
    with SwarmDB(AppPaths().db_path) as db:
        assert db.get_project(project_id) is None
    # 列表只剩默认工作区（用户项目记录已删，磁盘内容未动）
    assert [p["id"] for p in (await client.get(API)).json()] == [DEFAULT_PROJECT_ID]


async def test_delete_unknown_project_returns_404(client: httpx.AsyncClient) -> None:
    response = await client.delete(f"{API}/proj-not-exists")
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "PROJECT_NOT_FOUND"


# ---------------------------------------------------------------------------
# 事件循环不被 git / 迁移器阻塞：添加仓库时最大延迟 < 50ms
# ---------------------------------------------------------------------------


async def test_add_project_keeps_event_loop_lag_below_50ms(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _init_repo(workdir / "lag-repo")
    meter = install_event_loop_lag_meter()
    try:
        response = await _add(client, repo)
        # 给采样器留出跨请求前后各若干 tick 的采样窗口
        await asyncio.sleep(0.05)
    finally:
        await meter.stop()

    assert response.status_code == 201, response.text
    assert meter.sample_count > 0
    assert meter.max_lag_ms < 50.0, (
        f"添加仓库阻塞事件循环 {meter.max_lag_ms:.1f}ms（阈值 50ms）；"
        "同步 git/DB 必须经 asyncio.to_thread 执行"
    )
