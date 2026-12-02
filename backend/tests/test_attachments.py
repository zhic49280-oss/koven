"""P1-07 验收：附件魔数校验、15MB 上限、带鉴权下载、会话清理。

所有磁盘操作只发生在仓库内 ``.tmp/attachments-home``（``DEV_SWARM_HOME`` 注入），
并且把 ``tempfile`` 的默认目录也指向 ``.tmp/``，确保 multipart 解析的大文件缓冲
不会写 C 盘用户临时目录。
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dev_swarm.api.app import create_app
from dev_swarm.runtime import handshake
from dev_swarm.storage import (
    MAX_ATTACHMENT_BYTES,
    AppPaths,
    AttachmentStore,
    AttachmentTooLargeError,
    PathEscapeError,
    UnsupportedAttachmentError,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp"
FIXTURE_HOME = TMP_ROOT / "attachments-home"
SCRATCH_DIR = TMP_ROOT / "attachments-tmp"

#: 真实 1×1 PNG（IHDR 宽高均为 1）。
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

TOKEN = "a1b2" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SESSION = "sess-p1-07"
PROJECT = "proj-p1-07"


def _files_under(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return sorted(path for path in root.rglob("*") if path.is_file())


def _upload_url(project_id: str = PROJECT) -> str:
    return f"/api/v1/projects/{project_id}/attachments"


@pytest.fixture()
def fixture_home(monkeypatch: pytest.MonkeyPatch):
    """隔离数据根与系统临时目录，全部落在仓库 ``.tmp/`` 内。"""
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
    for stale in SCRATCH_DIR.iterdir():
        if stale.is_file():
            stale.unlink()
    monkeypatch.setenv("DEV_SWARM_HOME", str(FIXTURE_HOME))
    monkeypatch.setenv("TEMP", str(SCRATCH_DIR))
    monkeypatch.setenv("TMP", str(SCRATCH_DIR))
    monkeypatch.setattr(tempfile, "tempdir", str(SCRATCH_DIR))
    yield FIXTURE_HOME
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)


@pytest.fixture()
def client(fixture_home: Path):
    handshake.set_handshake_token(TOKEN)
    with TestClient(create_app()) as test_client:
        yield test_client
    handshake.clear_handshake_token()


def _upload(
    client: TestClient,
    data: bytes,
    *,
    filename: str = "shot.png",
    content_type: str = "image/png",
    session_id: str = SESSION,
):
    return client.post(
        _upload_url(),
        data={"session_id": session_id},
        files={"file": (filename, data, content_type)},
        headers=AUTH,
    )


# ---------------------------------------------------------------------------
# 1. 伪 PNG / HTML / 文本必须 400，且不落盘
# ---------------------------------------------------------------------------


def test_svg_disguised_as_png_is_rejected(client: TestClient, fixture_home: Path) -> None:
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    response = _upload(client, svg, filename="evil.png", content_type="image/png")
    assert response.status_code == 400, response.text
    assert "SVG" in response.json()["detail"]
    assert _files_under(fixture_home) == []


def test_html_disguised_as_png_is_rejected(client: TestClient, fixture_home: Path) -> None:
    html = b"<!doctype html><html><body>not an image</body></html>"
    response = _upload(client, html, filename="evil.png", content_type="image/png")
    assert response.status_code == 400, response.text
    assert "HTML" in response.json()["detail"]
    assert _files_under(fixture_home) == []


def test_plain_text_disguised_as_png_is_rejected(client: TestClient, fixture_home: Path) -> None:
    response = _upload(client, b"hello, this is definitely not a png", filename="evil.png")
    assert response.status_code == 400, response.text
    assert "unsupported" in response.json()["detail"].lower()
    assert _files_under(fixture_home) == []


# ---------------------------------------------------------------------------
# 2. 真实 PNG：落盘 → 带鉴权 GET 回原始字节；无 Base64；扩展名由魔数决定
# ---------------------------------------------------------------------------


def test_real_png_roundtrip_returns_original_bytes(client: TestClient, fixture_home: Path) -> None:
    response = _upload(client, PNG_1X1, filename="screenshot.PNG")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"id", "mime", "size", "width", "height"}
    assert body["mime"] == "image/png"
    assert body["size"] == len(PNG_1X1)
    assert (body["width"], body["height"]) == (1, 1)
    assert len(body["id"]) == 32

    # 响应 JSON 只含引用，绝无 Base64 / data: 前缀。
    raw_text = response.text
    assert "data:" not in raw_text
    assert base64.b64encode(PNG_1X1).decode() not in raw_text
    assert "base64" not in raw_text.lower()

    stored = fixture_home / "attachments" / SESSION / f"{body['id']}.png"
    assert stored.is_file()
    assert stored.read_bytes() == PNG_1X1
    meta_file = stored.with_name(f"{body['id']}.meta.json")
    meta_text = meta_file.read_text(encoding="utf-8")
    assert "data:" not in meta_text
    assert base64.b64encode(PNG_1X1).decode() not in meta_text
    assert json.loads(meta_text)["mime"] == "image/png"

    download = client.get(f"/api/v1/attachments/{body['id']}", headers=AUTH)
    assert download.status_code == 200, download.text
    assert download.content == PNG_1X1
    assert download.headers["content-type"].startswith("image/png")
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.headers["content-length"] == str(len(PNG_1X1))


def test_download_requires_bearer_and_unknown_id_404(client: TestClient) -> None:
    uploaded = _upload(client, PNG_1X1)
    assert uploaded.status_code == 200
    att_id = uploaded.json()["id"]

    assert client.get(f"/api/v1/attachments/{att_id}").status_code == 401
    wrong = client.get(f"/api/v1/attachments/{att_id}", headers={"Authorization": "Bearer deadbeef"})
    assert wrong.status_code == 401
    assert client.get("/api/v1/attachments/" + uuid.uuid4().hex, headers=AUTH).status_code == 404
    assert client.get("/api/v1/attachments/not-an-id", headers=AUTH).status_code == 404


def test_extension_comes_from_magic_not_from_suffix(client: TestClient, fixture_home: Path) -> None:
    response = _upload(client, PNG_1X1, filename="misleading.jpg", content_type="image/jpeg")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mime"] == "image/png"
    assert (fixture_home / "attachments" / SESSION / f"{body['id']}.png").is_file()
    assert not (fixture_home / "attachments" / SESSION / f"{body['id']}.jpg").exists()


# ---------------------------------------------------------------------------
# 3. 16MB 超限：HTTP 413/400，且磁盘上没有附件文件
# ---------------------------------------------------------------------------


def test_16mb_upload_is_rejected_without_writing(client: TestClient, fixture_home: Path) -> None:
    oversize = PNG_1X1 + b"\x00" * (16 * 1024 * 1024)
    assert len(oversize) > MAX_ATTACHMENT_BYTES
    response = _upload(client, oversize, filename="huge.png")
    assert response.status_code in (400, 413), response.text
    assert "too large" in response.json()["detail"].lower()
    assert _files_under(fixture_home) == []


def test_store_rejects_oversize_before_disk_write(fixture_home: Path) -> None:
    store = AttachmentStore(AppPaths(str(fixture_home)))
    with pytest.raises(AttachmentTooLargeError):
        store.save(PROJECT, SESSION, "huge.png", PNG_1X1 + b"\x00" * MAX_ATTACHMENT_BYTES)
    assert _files_under(fixture_home) == []


# ---------------------------------------------------------------------------
# 4. 删除会话目录 / 孤儿清理
# ---------------------------------------------------------------------------


def test_delete_session_removes_directory_and_breaks_download(client: TestClient, fixture_home: Path) -> None:
    first = _upload(client, PNG_1X1)
    second = _upload(client, PNG_1X1, session_id="sess-keep")
    assert first.status_code == second.status_code == 200
    first_id = first.json()["id"]
    keep_id = second.json()["id"]
    assert (fixture_home / "attachments" / SESSION).is_dir()

    store = AttachmentStore(AppPaths(str(fixture_home)))
    assert store.delete_session(SESSION) is True
    assert not (fixture_home / "attachments" / SESSION).exists()
    assert store.get(first_id) is None
    assert client.get(f"/api/v1/attachments/{first_id}", headers=AUTH).status_code == 404

    # 其他会话不受影响。
    assert store.get(keep_id) is not None
    assert client.get(f"/api/v1/attachments/{keep_id}", headers=AUTH).status_code == 200
    assert store.delete_session(SESSION) is False


def test_cleanup_orphans_removes_unindexed_files(fixture_home: Path) -> None:
    store = AttachmentStore(AppPaths(str(fixture_home)))
    meta = store.save(PROJECT, SESSION, "ok.png", PNG_1X1)
    session_dir = fixture_home / "attachments" / SESSION

    stray = session_dir / "stray.png"
    stray.write_bytes(PNG_1X1)
    unindexed = session_dir / f"{uuid.uuid4().hex}.png"
    unindexed.write_bytes(PNG_1X1)
    stale_temp = session_dir / ".upload-abc.tmp"
    stale_temp.write_bytes(b"partial")
    dangling = session_dir / f"{uuid.uuid4().hex}.meta.json"
    dangling.write_text(
        json.dumps(
            {
                "id": dangling.name[: -len(".meta.json")],
                "project_id": PROJECT,
                "session_id": SESSION,
                "filename": "gone.png",
                "mime": "image/png",
                "size": 1,
                "ext": "png",
                "width": 1,
                "height": 1,
                "created_at": 0,
            }
        ),
        encoding="utf-8",
    )

    removed = store.cleanup_orphans()
    assert set(removed) == {str(stray), str(unindexed), str(stale_temp), str(dangling)}
    assert not stray.exists() and not unindexed.exists() and not stale_temp.exists() and not dangling.exists()
    assert store.get(meta.id) is not None
    assert (session_dir / f"{meta.id}.png").is_file()


# ---------------------------------------------------------------------------
# 5. 隔离：只写 DEV_SWARM_HOME，路径注入被拒绝
# ---------------------------------------------------------------------------


def test_attachments_only_live_under_dev_swarm_home(client: TestClient, fixture_home: Path) -> None:
    assert Path(os.environ["DEV_SWARM_HOME"]).resolve() == fixture_home.resolve()
    assert AppPaths().root == fixture_home.resolve()

    response = _upload(client, PNG_1X1)
    assert response.status_code == 200, response.text
    files = _files_under(fixture_home)
    assert files, "预期至少落盘一个附件与元数据"
    for path in files:
        assert str(path.resolve()).startswith(str(fixture_home.resolve()))
        assert path.resolve().is_relative_to(fixture_home.resolve())
        # 绝不出现 C 盘 AppData 或系统临时目录。
        assert "AppData" not in str(path)
        assert str(SCRATCH_DIR) not in str(path.resolve())


def test_path_components_cannot_escape_data_root(fixture_home: Path) -> None:
    store = AttachmentStore(AppPaths(str(fixture_home)))
    with pytest.raises(PathEscapeError):
        store.save("../escaped", SESSION, "x.png", PNG_1X1)
    with pytest.raises(PathEscapeError):
        store.save(PROJECT, "../escaped", "x.png", PNG_1X1)
    with pytest.raises(PathEscapeError):
        store.session_dir("a/b")
    assert store.get("../../etc/passwd") is None
    assert _files_under(fixture_home) == []


def test_store_rejects_unsupported_content_directly(fixture_home: Path) -> None:
    store = AttachmentStore(AppPaths(str(fixture_home)))
    with pytest.raises(UnsupportedAttachmentError):
        store.save(PROJECT, SESSION, "evil.png", b"<svg></svg>")
    assert _files_under(fixture_home) == []


def test_missing_session_id_form_field_is_422(client: TestClient) -> None:
    response = client.post(
        _upload_url(),
        files={"file": ("shot.png", PNG_1X1, "image/png")},
        headers=AUTH,
    )
    assert response.status_code == 422, response.text
