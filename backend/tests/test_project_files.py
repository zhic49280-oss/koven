"""`@file` 补全的只读目录列举 API：过滤、忽略目录与诚实截断。

覆盖：
- 子串过滤命中（大小写不敏感）；
- `.git` / `node_modules` / `.worktrees` 等目录不进入结果；
- 无条件列举返回相对 POSIX 路径；
- `limit` 截断时 `truncated=true`，不静默当作全量；
- 未知项目 404；项目目录被删 400 PATH_NOT_FOUND。
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from dev_swarm.api.app import create_app
from dev_swarm.runtime import handshake

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp"
FIXTURE_HOME = TMP_ROOT / "files-home"
FIXTURE_REPOS = TMP_ROOT / "files-repos"

TOKEN = "p2files" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}

API = "/api/v1/projects"


def _rmtree(path: Path) -> None:
    def _onerror(func, target, _exc):  # noqa: ANN001 - shutil 3.11 callback signature
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


@pytest.fixture()
def fixture_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    _rmtree(FIXTURE_HOME)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    _rmtree(FIXTURE_HOME)


@pytest.fixture()
def project_root() -> Iterator[Path]:
    root = FIXTURE_REPOS / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=False)
    (root / "src" / "components").mkdir(parents=True)
    (root / "src" / "app.py").write_text("print('hi')\n", encoding="utf-8")
    (root / "src" / "components" / "Button.tsx").write_text("export {}\n", encoding="utf-8")
    (root / "README.md").write_text("# demo\n", encoding="utf-8")
    # 这些目录必须被忽略：依赖、版本库、其他 worktree 副本。
    for ignored in ("node_modules/pkg", ".git/objects", ".worktrees/copy", "dist"):
        target = root / ignored
        target.mkdir(parents=True, exist_ok=True)
        (target / "ignored.ts").write_text("nope\n", encoding="utf-8")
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


async def _register(http_client: httpx.AsyncClient, root: Path) -> dict[str, object]:
    response = await http_client.post(API, json={"root_path": str(root)})
    assert response.status_code == 201, response.text
    return response.json()


async def test_filter_matches_relative_path_case_insensitively(
    client: httpx.AsyncClient, project_root: Path
) -> None:
    project = await _register(client, project_root)
    response = await client.get(f"{API}/{project['id']}/files", params={"q": "BUTTON"})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["files"] == ["src/components/Button.tsx"]
    assert payload["truncated"] is False
    assert payload["root_path"] == str(project_root)


async def test_ignored_directories_never_listed(
    client: httpx.AsyncClient, project_root: Path
) -> None:
    project = await _register(client, project_root)
    response = await client.get(f"{API}/{project['id']}/files")
    assert response.status_code == 200, response.text
    files = response.json()["files"]
    assert "README.md" in files
    assert "src/app.py" in files
    assert all("node_modules" not in item for item in files)
    assert all(".git/" not in item for item in files)
    assert all(".worktrees" not in item for item in files)
    assert all(not item.startswith("dist/") for item in files)


async def test_limit_reports_truncation(client: httpx.AsyncClient, project_root: Path) -> None:
    project = await _register(client, project_root)
    response = await client.get(f"{API}/{project['id']}/files", params={"limit": 1})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload["files"]) == 1
    assert payload["truncated"] is True


async def test_unknown_project_is_404(client: httpx.AsyncClient) -> None:
    response = await client.get(f"{API}/missing/files")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "PROJECT_NOT_FOUND"


async def test_missing_directory_is_path_not_found(
    client: httpx.AsyncClient, project_root: Path
) -> None:
    project = await _register(client, project_root)
    _rmtree(project_root)
    response = await client.get(f"{API}/{project['id']}/files")
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "PATH_NOT_FOUND"
