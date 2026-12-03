"""P1 验收：``POST /api/v1/projects/{id}/init-git`` 就地初始化 Git 仓库。

为什么需要这个接口：非 Git 文件夹在「新建对话」里「独立分支」是灰的，用户
不知道原因、也没有可点的出口。接口必须真的跑 ``git init`` + 首个空提交，
让 ``isolated_worktree`` 立即可用；已存在 ``.git`` 时返回 409 且不动用户历史。

覆盖：
1. 空目录项目 → 初始化成功，``.git`` 存在、HEAD 是真实提交、DB ``vcs_type`` 原地刷成 git；
2. 第二次调用 → 409 ``ALREADY_GIT``；
3. 未知项目 → 404 ``PROJECT_NOT_FOUND``；
4. 目录被删掉 → 400 ``PATH_NOT_FOUND``（真实失败，不伪造成功）。

所有磁盘操作只发生在 ``tmp_path`` 里，不碰真实用户目录。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from dev_swarm.api.app import create_app
from dev_swarm.runtime import handshake

TOKEN = "p1init" * 8
AUTH = {"Authorization": f"Bearer {TOKEN}"}

API = "/api/v1/projects"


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
    assert completed.returncode == 0, f"git {' '.join(args)} 失败: {completed.stderr}"
    return completed.stdout.strip()


def _rmtree(path: Path) -> None:
    """Windows 下 `.git` 里有只读文件，rmtree 需要先清只读位。"""

    def _onerror(func, target, _exc):  # noqa: ANN001 - shutil 3.11 回调签名
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """隔离数据根：DB 落在系统临时目录下的短路径里，不碰真实用户目录。

    为什么不用 ``tmp_path``：``DEV_SWARM_HOME`` 里会拼 ``wt/<session>/<hash>``
    作为 worktree 路径，深目录会先撞上核心层的 90 字符上限（WORKTREE_PATH_TOO_LONG），
    让测试失败在一个与「初始化 git」无关的约束上。
    """
    root = Path(tempfile.mkdtemp(prefix="dsinit-"))
    monkeypatch.setenv("DEV_SWARM_HOME", str(root))
    yield root
    _rmtree(root)


@pytest.fixture()
async def client(home: Path) -> Iterator[httpx.AsyncClient]:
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


async def _add_plain_project(client: httpx.AsyncClient, root: Path) -> dict[str, object]:
    """注册一个普通（非 Git）文件夹项目：先建目录，再走真实 POST /projects。"""
    root.mkdir(parents=True, exist_ok=True)
    (root / "notes.txt").write_text("plain folder\n", encoding="utf-8")
    response = await client.post(API, json={"root_path": str(root)})
    assert response.status_code == 201, response.text
    project = response.json()
    assert project["vcs_type"] == "plain"
    return project


async def test_init_git_creates_real_repository_and_unlocks_worktree(
    client: httpx.AsyncClient, tmp_path: Path
) -> None:
    root = tmp_path / "plain-project"
    project = await _add_plain_project(client, root)
    project_id = str(project["id"])

    response = await client.post(f"{API}/{project_id}/init-git")
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["ok"] is True
    assert body["project_id"] == project_id
    assert body["branch"], "必须返回真实分支名"
    assert len(body["commit"]) == 40, f"commit 应为完整 SHA，实际 {body['commit']!r}"

    # 磁盘上是真仓库，HEAD 与响应一致（不是编造的成功）。
    assert (root / ".git").is_dir()
    assert _git(root, "rev-parse", "HEAD") == body["commit"]
    assert _git(root, "symbolic-ref", "--short", "HEAD") == body["branch"]
    # 没有把用户已有文件吞进提交（空提交，只建基线）。
    assert _git(root, "show", "--name-only", "--format=", "HEAD") == ""

    # DB 快照原地刷新：会话创建才不会按旧的 plain 拒绝独立分支。
    detail = await client.get(f"{API}/{project_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["vcs_type"] == "git"
    assert detail.json()["default_base_branch"] == body["branch"]

    status = await client.get(f"{API}/{project_id}/git-status")
    assert status.status_code == 200, status.text
    status_body = status.json()
    assert status_body["vcs_type"] == "git"
    assert status_body["unborn_head"] is False
    assert status_body["head_sha"] == body["commit"]

    # 同一个文件夹可以直接开独立分支会话（P1 目标：解锁后真能用）。
    session = await client.post(
        f"{API}/{project_id}/sessions",
        json={"title": "初始化后新建", "workspace_mode": "isolated_worktree"},
    )
    assert session.status_code == 201, session.text
    assert session.json()["workspace_mode"] == "isolated_worktree"


async def test_init_git_is_idempotent_guard_with_409(
    client: httpx.AsyncClient, tmp_path: Path
) -> None:
    root = tmp_path / "already-git"
    project = await _add_plain_project(client, root)
    project_id = str(project["id"])

    first = await client.post(f"{API}/{project_id}/init-git")
    assert first.status_code == 200, first.text
    head_before = _git(root, "rev-parse", "HEAD")

    second = await client.post(f"{API}/{project_id}/init-git")
    assert second.status_code == 409, second.text
    detail = second.json()["detail"]
    assert detail["code"] == "ALREADY_GIT"
    assert "Git 仓库" in detail["message"]
    assert detail["hint"], "必须给可执行引导语"
    # 第二次调用绝不新增提交、绝不动已有历史。
    assert _git(root, "rev-parse", "HEAD") == head_before
    assert _git(root, "rev-list", "--count", "HEAD") == "1"


async def test_init_git_unknown_project_404(client: httpx.AsyncClient) -> None:
    response = await client.post(f"{API}/proj-does-not-exist/init-git")
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "PROJECT_NOT_FOUND"


async def test_init_git_missing_folder_reports_real_error(
    client: httpx.AsyncClient, tmp_path: Path
) -> None:
    root = tmp_path / "will-vanish"
    project = await _add_plain_project(client, root)
    project_id = str(project["id"])

    for item in sorted(root.rglob("*"), reverse=True):
        item.unlink() if item.is_file() else item.rmdir()
    root.rmdir()

    response = await client.post(f"{API}/{project_id}/init-git")
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "PATH_NOT_FOUND"
    assert str(root) in detail["message"]
