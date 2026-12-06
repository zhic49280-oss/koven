"""会话 diff 查询与审阅 accept/reject 的定向测试（真实 git，无 mock）。

覆盖：

1. **diff 解析**：修改 / 删除 / 未跟踪文件 → 文件级 status、增删行数与 hunk 行号；
2. **accept 不写盘**：返回 ``reverted=false``，磁盘字节不变；
3. **reject 回退**：``git checkout --`` 后文件回到 HEAD 版本、``git status`` 干净；
4. **路径穿越**：``../``、工作区外绝对路径、``.git/**``、目录 → 400，且不执行 git；
5. **非 Git**：diff 返回 200 空结果 + ``NOT_A_GIT_REPO``；reject 返回 409 ``WORKSPACE_NOT_GIT``；
6. **未跟踪文件 reject**：409 ``REVIEW_UNTRACKED_NO_BASELINE``，文件仍在（不偷偷删）；
7. 只读会话 reject → 409 ``SESSION_READONLY``；不存在的会话 → 404。

Git 项目用 ``isolated_worktree`` 会话：真实文件改动发生在 Koven 家目录下的 worktree 里，
不碰测试源仓。全部磁盘数据只落在仓库内 ``.tmp/sd``（KOVEN_HOME）与 ``.tmp/sdr``
（测试仓库），teardown 全量删除。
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

from koven.api.app import create_app
from koven.core.session_diff import parse_unified_diff
from koven.runtime import handshake

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "sd"
FIXTURE_REPOS = REPO_ROOT / ".tmp" / "sdr"

TOKEN = "sd00" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}

PROJECTS = "/api/v1/projects"


# ---------------------------------------------------------------------------
# 工具 / fixtures
# ---------------------------------------------------------------------------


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


def _init_repo(path: Path) -> Path:
    """建真实 Git 仓：``app.py``（3 行）、``gone.txt``、``docs/note.md`` 已提交。"""

    path.mkdir(parents=True, exist_ok=False)
    _git(path, "init", "-q", "--initial-branch=main")
    (path / "app.py").write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    (path / "gone.txt").write_text("bye\n", encoding="utf-8")
    (path / "docs").mkdir()
    (path / "docs" / "note.md").write_text("# note\n", encoding="utf-8")
    _git(path, "add", "app.py", "gone.txt", "docs/note.md")
    _git(
        path,
        "-c",
        "user.name=Koven Test",
        "-c",
        "user.email=test@koven.local",
        "commit",
        "-q",
        "-m",
        "init",
    )
    return path


@pytest.fixture()
def fixture_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    _rmtree(FIXTURE_HOME)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    _rmtree(FIXTURE_HOME)


@pytest.fixture()
def repo_root() -> Iterator[Path]:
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
        timeout=60.0,
    ) as http_client:
        yield http_client
    handshake.clear_handshake_token()


async def _project(http_client: httpx.AsyncClient, root: Path) -> dict:
    response = await http_client.post(PROJECTS, json={"root_path": str(root)})
    assert response.status_code == 201, response.text
    return response.json()


async def _session(
    http_client: httpx.AsyncClient, project_id: str, mode: str = "isolated_worktree"
) -> dict:
    response = await http_client.post(
        f"{PROJECTS}/{project_id}/sessions",
        json={"title": "diff 会话", "workspace_mode": mode},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _workspace(session: dict) -> Path:
    """会话实际写盘根：harness 也用 ``worktree_path`` 作 sandbox 根。"""

    return Path(session["worktree_path"])


def _file_by_path(files: list[dict], path: str) -> dict:
    for item in files:
        if item["path"] == path:
            return item
    raise AssertionError(f"diff 里没有 {path}：{[f['path'] for f in files]}")


# ---------------------------------------------------------------------------
# 1. diff 解析
# ---------------------------------------------------------------------------


async def test_diff_reports_modified_deleted_and_untracked(
    client: httpx.AsyncClient, repo_root: Path
) -> None:
    repo = _init_repo(repo_root / "repo")
    project = await _project(client, repo)
    session = await _session(client, project["id"])
    work = _workspace(session)
    assert work.is_dir() and work != repo

    (work / "app.py").write_text("alpha\nBETA\ngamma\ndelta\n", encoding="utf-8")
    (work / "gone.txt").unlink()
    (work / "untracked.txt").write_text("fresh\nnew\n", encoding="utf-8")

    response = await client.get(f"/api/v1/sessions/{session['id']}/diff")
    assert response.status_code == 200, response.text
    payload = response.json()

    assert payload["is_git"] is True
    assert payload["reason"] == ""
    assert payload["truncated"] is False
    assert Path(payload["workspace"]) == work

    files = payload["files"]
    assert [f["path"] for f in files] == ["app.py", "gone.txt", "untracked.txt"]

    modified = _file_by_path(files, "app.py")
    assert modified["status"] == "modified"
    assert modified["additions"] == 2
    assert modified["deletions"] == 1
    assert len(modified["hunks"]) == 1
    hunk = modified["hunks"][0]
    assert hunk["header"].startswith("@@ -1,3 +1,4 @@")
    assert [(line["kind"], line["text"]) for line in hunk["lines"]] == [
        ("context", "alpha"),
        ("delete", "beta"),
        ("add", "BETA"),
        ("context", "gamma"),
        ("add", "delta"),
    ]
    # 行号：context 两侧同步递增；add 只推 new（old=0），delete 只推 old（new=0）。
    assert [(line["old"], line["new"]) for line in hunk["lines"]] == [
        (1, 1),
        (2, 0),
        (0, 2),
        (3, 3),
        (0, 4),
    ]

    deleted = _file_by_path(files, "gone.txt")
    assert deleted["status"] == "deleted"
    assert deleted["additions"] == 0
    assert deleted["deletions"] == 1

    untracked = _file_by_path(files, "untracked.txt")
    assert untracked["status"] == "untracked"
    assert untracked["additions"] == 2
    assert untracked["deletions"] == 0
    assert [line["text"] for line in untracked["hunks"][0]["lines"]] == ["fresh", "new"]


async def test_diff_include_untracked_false_skips_new_files(
    client: httpx.AsyncClient, repo_root: Path
) -> None:
    repo = _init_repo(repo_root / "repo")
    project = await _project(client, repo)
    session = await _session(client, project["id"])
    work = _workspace(session)
    (work / "untracked.txt").write_text("fresh\n", encoding="utf-8")

    response = await client.get(
        f"/api/v1/sessions/{session['id']}/diff", params={"include_untracked": "false"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["files"] == []


async def test_diff_clean_worktree_returns_empty_files(
    client: httpx.AsyncClient, repo_root: Path
) -> None:
    repo = _init_repo(repo_root / "repo")
    project = await _project(client, repo)
    session = await _session(client, project["id"])

    response = await client.get(f"/api/v1/sessions/{session['id']}/diff")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["is_git"] is True
    assert payload["files"] == []


def test_parse_unified_diff_handles_new_file_and_no_newline_marker() -> None:
    text = (
        "diff --git a/new.txt b/new.txt\n"
        "new file mode 100644\n"
        "index 0000000..1111111\n"
        "--- /dev/null\n"
        "+++ b/new.txt\n"
        "@@ -0,0 +1,2 @@\n"
        "+one\n"
        "+two\n"
        "\\ No newline at end of file\n"
    )
    files = parse_unified_diff(text)
    assert len(files) == 1
    assert files[0]["path"] == "new.txt"
    assert files[0]["status"] == "added"
    assert files[0]["additions"] == 2
    assert files[0]["deletions"] == 0
    assert [line["text"] for line in files[0]["hunks"][0]["lines"]] == ["one", "two"]


# ---------------------------------------------------------------------------
# 2. accept 不写盘
# ---------------------------------------------------------------------------


async def test_accept_keeps_working_tree_changes(
    client: httpx.AsyncClient, repo_root: Path
) -> None:
    repo = _init_repo(repo_root / "repo")
    project = await _project(client, repo)
    session = await _session(client, project["id"])
    work = _workspace(session)

    (work / "app.py").write_text("alpha\nBETA\ngamma\n", encoding="utf-8")
    before = (work / "app.py").read_bytes()

    response = await client.post(
        f"/api/v1/sessions/{session['id']}/review",
        json={"path": "app.py", "decision": "accept"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["decision"] == "accept"
    assert body["reverted"] is False
    assert body["changed"] is True
    assert body["tracked"] is True
    # 磁盘字节不变，git status 仍显示改动（accept 不做任何写）。
    assert (work / "app.py").read_bytes() == before
    assert _git(work, "status", "--porcelain", "--", "app.py") != ""


# ---------------------------------------------------------------------------
# 3. reject 回退
# ---------------------------------------------------------------------------


async def test_reject_restores_file_from_head(
    client: httpx.AsyncClient, repo_root: Path
) -> None:
    repo = _init_repo(repo_root / "repo")
    project = await _project(client, repo)
    session = await _session(client, project["id"])
    work = _workspace(session)

    (work / "app.py").write_text("alpha\nBETA\ngamma\ndelta\n", encoding="utf-8")
    (work / "untracked.txt").write_text("fresh\n", encoding="utf-8")

    response = await client.post(
        f"/api/v1/sessions/{session['id']}/review",
        json={"path": "app.py", "decision": "reject"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["decision"] == "reject"
    assert body["reverted"] is True
    assert body["changed"] is True
    assert body["changed_after"] is False

    assert (work / "app.py").read_text(encoding="utf-8") == "alpha\nbeta\ngamma\n"
    assert _git(work, "status", "--porcelain", "--", "app.py") == ""

    after = await client.get(f"/api/v1/sessions/{session['id']}/diff")
    assert after.status_code == 200, after.text
    assert [f["path"] for f in after.json()["files"]] == ["untracked.txt"]


# ---------------------------------------------------------------------------
# 4. 路径穿越 / 非法路径
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "expected_code"),
    [
        ("../outside.txt", "PATH_ESCAPE"),
        ("docs/../../outside.txt", "PATH_ESCAPE"),
        (".git/config", "PATH_FORBIDDEN"),
        ("docs", "PATH_IS_DIRECTORY"),
    ],
)
async def test_review_rejects_unsafe_paths(
    client: httpx.AsyncClient, repo_root: Path, path: str, expected_code: str
) -> None:
    repo = _init_repo(repo_root / "repo")
    outside = repo_root / "outside.txt"
    outside.write_text("do not touch\n", encoding="utf-8")
    project = await _project(client, repo)
    session = await _session(client, project["id"])

    response = await client.post(
        f"/api/v1/sessions/{session['id']}/review",
        json={"path": path, "decision": "reject"},
    )
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == expected_code, detail
    # 工作区外文件没被动过。
    assert outside.read_text(encoding="utf-8") == "do not touch\n"


async def test_review_rejects_absolute_path_outside_workspace(
    client: httpx.AsyncClient, repo_root: Path
) -> None:
    repo = _init_repo(repo_root / "repo")
    secret = repo_root / "secret.txt"
    secret.write_text("keep\n", encoding="utf-8")
    project = await _project(client, repo)
    session = await _session(client, project["id"])

    response = await client.post(
        f"/api/v1/sessions/{session['id']}/review",
        json={"path": str(secret), "decision": "reject"},
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "PATH_ESCAPE"
    assert secret.read_text(encoding="utf-8") == "keep\n"


async def test_review_untracked_file_is_not_deleted(
    client: httpx.AsyncClient, repo_root: Path
) -> None:
    repo = _init_repo(repo_root / "repo")
    project = await _project(client, repo)
    session = await _session(client, project["id"])
    work = _workspace(session)
    (work / "untracked.txt").write_text("fresh\nnew\n", encoding="utf-8")

    response = await client.post(
        f"/api/v1/sessions/{session['id']}/review",
        json={"path": "untracked.txt", "decision": "reject"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "REVIEW_UNTRACKED_NO_BASELINE"
    assert (work / "untracked.txt").read_text(encoding="utf-8") == "fresh\nnew\n"

    accept = await client.post(
        f"/api/v1/sessions/{session['id']}/review",
        json={"path": "untracked.txt", "decision": "accept"},
    )
    assert accept.status_code == 200, accept.text
    body = accept.json()
    assert body["tracked"] is False
    assert body["changed"] is True
    assert body["reverted"] is False


# ---------------------------------------------------------------------------
# 5. 非 Git / 只读 / 不存在
# ---------------------------------------------------------------------------


async def test_non_git_workspace_diff_empty_and_review_conflict(
    client: httpx.AsyncClient, repo_root: Path
) -> None:
    plain = repo_root / "plain"
    plain.mkdir(parents=True, exist_ok=False)
    (plain / "note.txt").write_text("hello\n", encoding="utf-8")
    project = await _project(client, plain)
    assert project["vcs_type"] == "plain"
    session = await _session(client, project["id"], mode="direct_workspace")

    response = await client.get(f"/api/v1/sessions/{session['id']}/diff")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["is_git"] is False
    assert payload["reason"] == "NOT_A_GIT_REPO"
    assert payload["files"] == []

    review = await client.post(
        f"/api/v1/sessions/{session['id']}/review",
        json={"path": "note.txt", "decision": "reject"},
    )
    assert review.status_code == 409, review.text
    assert review.json()["detail"]["code"] == "WORKSPACE_NOT_GIT"
    assert (plain / "note.txt").read_text(encoding="utf-8") == "hello\n"

    # accept 是纯读（不写盘），非 Git 会话也应当可用。
    accept = await client.post(
        f"/api/v1/sessions/{session['id']}/review",
        json={"path": "note.txt", "decision": "accept"},
    )
    assert accept.status_code == 200, accept.text
    assert accept.json()["reverted"] is False


async def test_readonly_session_rejects_review(
    client: httpx.AsyncClient, repo_root: Path
) -> None:
    repo = _init_repo(repo_root / "repo")
    project = await _project(client, repo)
    session = await _session(client, project["id"], mode="readonly_head")

    response = await client.post(
        f"/api/v1/sessions/{session['id']}/review",
        json={"path": "app.py", "decision": "reject"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "SESSION_READONLY"

    # accept 不写盘，只读会话也应允许（它只确认「保留现状」）。
    accept = await client.post(
        f"/api/v1/sessions/{session['id']}/review",
        json={"path": "app.py", "decision": "accept"},
    )
    assert accept.status_code == 200, accept.text
    assert accept.json()["reverted"] is False


async def test_diff_unknown_session_is_404(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/sessions/sess-doesnotexist/diff")
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "SESSION_NOT_FOUND"
