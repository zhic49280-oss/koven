"""会话创建默认隔离策略：不传 ``workspace_mode`` 时按项目类型决定。

背景：前端新建普通会话不传 ``workspace_mode``，旧默认值 ``isolated_worktree``
让非 Git 文件夹直接报 ``WORKTREE_UNSUPPORTED``。现在的规则：

- 未显式指定（``""`` / ``None``）：Git 仓库 → ``isolated_worktree``；
  非 Git 文件夹 → ``direct_workspace``，普通聊天不再要求文件夹是 Git 仓库；
- 显式传入的值原样遵守：在非 Git 项目上显式要求 ``isolated_worktree``
  仍然报 ``SESSION_MODE_INVALID``（保持原有安全语义）；
- ``agent_mode`` 缺省仍是 ``chat``。

磁盘只落在仓库内 ``.tmp/m``（DEV_SWARM_HOME）与 ``.tmp/mr``（测试项目根），
teardown 全量删除；``.tmp/m`` 取短名是为了 Worktree 路径 < 90 字符的硬约束。
"""

from __future__ import annotations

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
from dev_swarm.core.project_manager import ProjectManager
from dev_swarm.core.session_manager import SessionError, SessionManager
from dev_swarm.runtime import handshake
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "m"
FIXTURE_REPOS = REPO_ROOT / ".tmp" / "mr"

TOKEN = "wm00" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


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


def _git(cwd: Path, *args: str) -> None:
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


def _make_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=False)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "wm@example.com")
    _git(path, "config", "user.name", "Workspace Mode Test")
    _git(path, "config", "commit.gpgsign", "false")
    (path / "README.md").write_text("# workspace mode fixture\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-q", "-m", "init")
    return path


def _make_plain_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=False)
    (path / "notes.txt").write_text("not a git repository\n", encoding="utf-8")
    return path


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


# ---------------------------------------------------------------------------
# API：不传 workspace_mode
# ---------------------------------------------------------------------------


async def test_plain_project_without_mode_uses_direct_workspace(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    plain = _make_plain_dir(workdir / "plain")
    project = await _add_project(client, plain)
    assert project["vcs_type"] == "plain"

    response = await client.post(
        f"/api/v1/projects/{project['id']}/sessions",
        json={"title": "普通聊天"},
    )
    assert response.status_code == 201, response.text
    session = response.json()
    assert session["workspace_mode"] == "direct_workspace"
    assert session["agent_mode"] == "chat"
    # direct_workspace 直接使用项目文件夹，不创建 Worktree。
    assert Path(session["worktree_path"]) == plain

    detail = await client.get(f"/api/v1/sessions/{session['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["workspace_mode"] == "direct_workspace"


async def test_git_project_without_mode_uses_isolated_worktree(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    repo = _make_git_repo(workdir / "repo")
    project = await _add_project(client, repo)
    assert project["vcs_type"] == "git"

    response = await client.post(
        f"/api/v1/projects/{project['id']}/sessions",
        json={"title": "Git 会话"},
    )
    assert response.status_code == 201, response.text
    session = response.json()
    assert session["workspace_mode"] == "isolated_worktree"
    assert session["agent_mode"] == "chat"
    worktree = Path(session["worktree_path"])
    assert worktree != repo
    assert worktree.is_dir()
    assert session["session_branch"]


async def test_explicit_isolated_worktree_on_plain_still_fails(
    client: httpx.AsyncClient, workdir: Path
) -> None:
    plain = _make_plain_dir(workdir / "plain")
    project = await _add_project(client, plain)

    response = await client.post(
        f"/api/v1/projects/{project['id']}/sessions",
        json={"title": "强制隔离", "workspace_mode": "isolated_worktree"},
    )
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "SESSION_MODE_INVALID"
    assert "Worktree" in detail["message"]

    listed = await client.get(f"/api/v1/projects/{project['id']}/sessions")
    assert listed.status_code == 200, listed.text
    assert listed.json() == []


# ---------------------------------------------------------------------------
# 核心层：直接调用 SessionManager（其它调用方不经过 API 模型）
# ---------------------------------------------------------------------------


def test_manager_defaults_follow_project_type(fixture_home: Path, workdir: Path) -> None:
    plain = _make_plain_dir(workdir / "plain")
    repo = _make_git_repo(workdir / "repo")
    with ProjectManager() as projects:
        plain_project = projects.add_project(plain)
        git_project = projects.add_project(repo)

    with SessionManager() as manager:
        plain_session = manager.create_session(plain_project["id"], title="普通会话")
        assert plain_session["workspace_mode"] == "direct_workspace"
        assert plain_session["agent_mode"] == "chat"
        assert Path(plain_session["worktree_path"]) == plain

        git_session = manager.create_session(git_project["id"], title="隔离会话")
        assert git_session["workspace_mode"] == "isolated_worktree"
        assert Path(git_session["worktree_path"]).is_dir()

        with pytest.raises(SessionError) as excinfo:
            manager.create_session(
                plain_project["id"],
                title="显式隔离",
                workspace_mode="isolated_worktree",
            )
        assert excinfo.value.code == "SESSION_MODE_INVALID"
