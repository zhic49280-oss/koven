"""附件删除（``DELETE /api/v1/attachments/{attachment_id}``）验收。

覆盖：

1. 删除成功：数据文件与 ``.meta.json`` 记录都从盘上消失，再下载 404；
2. 不存在 / 非法 id → 404（不做目录猜测、不误删别的会话）；
3. 重复删除 → 第二次 404（幂等语义靠真实状态，不是靠假成功）；
4. 磁盘删除失败 → 500 且文件仍在（**不吞错**，不返回假的 ``deleted: true``）。

Koven 的附件没有独立 DB 表：一份附件 = ``<att_id>.<ext>`` + 同目录的
``<att_id>.meta.json``（DB 只在 chat/board 的 ``attachments_json`` 里持有引用）。
所以「盘上文件 + DB 记录」在本仓库的真实落点就是这两个文件，测试同时断言两者。
"""

from __future__ import annotations

import base64
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from koven.api.app import create_app
from koven.runtime import handshake
from koven.storage.attachments import AttachmentStore

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "attachment-delete-home"

#: 真实 1×1 PNG。
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

TOKEN = "d7aa" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PROJECT = "proj-att-del"
SESSION = "sess-att-del"


def _files_under(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return sorted(path for path in root.rglob("*") if path.is_file())


@pytest.fixture()
def fixture_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)


@pytest.fixture()
def client(fixture_home: Path) -> Iterator[TestClient]:
    handshake.set_handshake_token(TOKEN)
    with TestClient(create_app()) as test_client:
        test_client.headers.update(AUTH)
        yield test_client
    handshake.clear_handshake_token()


def _upload(client: TestClient, *, session_id: str = SESSION) -> dict:
    response = client.post(
        f"/api/v1/projects/{PROJECT}/attachments",
        data={"session_id": session_id},
        files={"file": ("shot.png", PNG_1X1, "image/png")},
    )
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 1. 成功删除：数据文件 + 记录都消失，下载 404
# ---------------------------------------------------------------------------


def test_delete_removes_file_and_meta_record(client: TestClient, fixture_home: Path) -> None:
    uploaded = _upload(client)
    att_id = str(uploaded["id"])

    before = _files_under(fixture_home)
    assert len(before) == 2, before  # <id>.png + <id>.meta.json
    assert any(path.name == f"{att_id}.png" for path in before)
    assert any(path.name == f"{att_id}.meta.json" for path in before)
    assert client.get(f"/api/v1/attachments/{att_id}").status_code == 200

    response = client.delete(f"/api/v1/attachments/{att_id}")
    assert response.status_code == 200, response.text
    assert response.json() == {"id": att_id, "deleted": True}

    assert _files_under(fixture_home) == []
    assert client.get(f"/api/v1/attachments/{att_id}").status_code == 404


def test_delete_only_touches_target_attachment(client: TestClient, fixture_home: Path) -> None:
    """同会话里另一张附件必须还在（按 id 精确删，不整目录清空）。"""
    first = _upload(client)
    second = _upload(client)

    assert client.delete(f"/api/v1/attachments/{first['id']}").status_code == 200
    assert client.get(f"/api/v1/attachments/{first['id']}").status_code == 404
    assert client.get(f"/api/v1/attachments/{second['id']}").status_code == 200
    remaining = _files_under(fixture_home)
    assert sorted(path.name for path in remaining) == sorted(
        [f"{second['id']}.png", f"{second['id']}.meta.json"]
    )


# ---------------------------------------------------------------------------
# 2. 不存在 / 非法 id → 404
# ---------------------------------------------------------------------------


def test_delete_unknown_attachment_is_404(client: TestClient) -> None:
    response = client.delete("/api/v1/attachments/" + "0" * 32)
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "attachment not found"


def test_delete_malformed_id_is_404_without_touching_disk(
    client: TestClient, fixture_home: Path
) -> None:
    uploaded = _upload(client)
    for bad in ("../../etc/passwd", "not-a-hex-id", "0" * 31):
        response = client.delete(f"/api/v1/attachments/{bad}")
        assert response.status_code == 404, (bad, response.text)
    assert len(_files_under(fixture_home)) == 2
    assert client.get(f"/api/v1/attachments/{uploaded['id']}").status_code == 200


def test_delete_twice_second_is_404(client: TestClient) -> None:
    uploaded = _upload(client)
    assert client.delete(f"/api/v1/attachments/{uploaded['id']}").status_code == 200
    again = client.delete(f"/api/v1/attachments/{uploaded['id']}")
    assert again.status_code == 404, again.text


# ---------------------------------------------------------------------------
# 3. 磁盘失败不吞：500 且文件仍在
# ---------------------------------------------------------------------------


def test_disk_failure_surfaces_as_500_and_keeps_file(
    client: TestClient, fixture_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploaded = _upload(client)

    original = AttachmentStore.delete

    def _boom(self, att_id: str):  # noqa: ANN001 - 模拟占用/权限失败
        raise OSError("file is locked by another process")

    monkeypatch.setattr(AttachmentStore, "delete", _boom)
    response = client.delete(f"/api/v1/attachments/{uploaded['id']}")
    assert response.status_code == 500, response.text
    assert "file is locked" in response.json()["detail"]

    # 只还原这一个补丁（monkeypatch.undo() 会连 KOVEN_HOME 一起撤掉）。
    monkeypatch.setattr(AttachmentStore, "delete", original)
    assert len(_files_under(fixture_home)) == 2
    assert client.get(f"/api/v1/attachments/{uploaded['id']}").status_code == 200
