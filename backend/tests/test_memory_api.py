"""定向测试：``GET/DELETE /api/v1/memory`` 的真实行为。

覆盖本卡：

1. GET 返回两个文件（顺序 memory→user）、正文预览、字符占用、上限与总开关；
2. ``chars`` 只算正文（标题/引用/空行不计），模板为 0；
3. DELETE 清空为模板（保留标题行），返回 ``chars:0``；
4. 非法 target 404 且不动文件；缺文件如实 ``exists=False``；
5. 无 Bearer 一律 401。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from dev_swarm.api.app import create_app
from dev_swarm.runtime import handshake
from dev_swarm.storage.layout import MEMORY_TEMPLATE, USER_TEMPLATE
from dev_swarm.storage.paths import AppPaths

TOKEN = "e7f1" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
MEMORY_URL = "/api/v1/memory"


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """每个用例独立数据根，避免碰到真实 ``%LOCALAPPDATA%\\Koven``。"""

    target = tmp_path / "home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(target))
    handshake.set_handshake_token(TOKEN)
    try:
        yield target
    finally:
        handshake.clear_handshake_token()


@pytest.fixture()
def client(home: Path) -> Any:
    with TestClient(create_app()) as test_client:
        yield test_client


def _memories(home: Path) -> Path:
    path = home / "memories"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_memory(home: Path, name: str, text: str) -> Path:
    target = _memories(home) / name
    target.write_text(text, encoding="utf-8")
    return target


def _get(client: Any, headers: dict[str, str] | None = AUTH) -> Any:
    return client.get(MEMORY_URL, headers=headers)


def _files_by_target(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["target"]: item for item in body["files"]}


def test_get_lists_two_files_in_fixed_order_with_usage(client: Any, home: Path) -> None:
    _write_memory(home, "MEMORY.md", "# Memory\n\n## Facts\n\n- hello\n")
    _write_memory(home, "USER.md", USER_TEMPLATE)

    response = _get(client)
    assert response.status_code == 200, response.text
    body = response.json()

    # 顺序固定 memory → user。
    assert [item["target"] for item in body["files"]] == ["memory", "user"]
    assert body["enabled"] is True

    memory = _files_by_target(body)["memory"]
    assert memory["path"] == "memories/MEMORY.md"
    assert memory["exists"] is True
    assert "hello" in memory["content"]
    # 只算正文：「# Memory」「## Facts」等标题不计，只有 "- hello" 7 个字。
    assert memory["chars"] == len("- hello") == 7
    assert memory["limit"] == 8000

    user = _files_by_target(body)["user"]
    assert user["path"] == "memories/USER.md"
    # 模板正文为 0，与 MemoryBundle 的「模板视为空」一致。
    assert user["chars"] == 0
    assert user["limit"] == 4000


def test_get_never_leaks_token_or_extra_secret_fields(client: Any, home: Path) -> None:
    _write_memory(home, "MEMORY.md", MEMORY_TEMPLATE)

    response = _get(client)
    assert response.status_code == 200, response.text
    text = response.text
    assert TOKEN not in text
    assert "Authorization" not in text
    # 只返回约定的字段，没有夹带密钥/凭据。
    body = response.json()
    assert set(body) == {"files", "enabled"}
    for item in body["files"]:
        assert set(item) == {"target", "path", "content", "chars", "limit", "exists"}


def test_chars_only_counts_body_lines(client: Any, home: Path) -> None:
    # 标题、引用、空条目、分隔线、空行都不计；只剩两条正文。
    _write_memory(
        home,
        "MEMORY.md",
        "# Memory\n\n> 说明\n\n## Facts\n\n- one\n\n- two\n\n---\n- \n",
    )

    memory = _files_by_target(_get(client).json())["memory"]

    assert memory["chars"] == len("- one") + len("- two")


def test_get_missing_files_reports_not_exists(client: Any, home: Path) -> None:
    # 不创建任何文件。
    body = _get(client).json()

    assert body["enabled"] is True
    assert [item["target"] for item in body["files"]] == ["memory", "user"]
    for item in body["files"]:
        assert item["exists"] is False
        assert item["content"] == ""
        assert item["chars"] == 0


def test_enabled_and_limits_follow_config(client: Any, home: Path) -> None:
    (home).mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(
        "memory:\n  enabled: false\n  memory_char_limit: 12000\n  user_char_limit: 2500\n",
        encoding="utf-8",
    )

    body = _get(client).json()

    assert body["enabled"] is False
    memory = _files_by_target(body)["memory"]
    assert memory["limit"] == 12000
    assert _files_by_target(body)["user"]["limit"] == 2500


def test_delete_clears_to_template_and_keeps_title(client: Any, home: Path) -> None:
    path = _write_memory(home, "MEMORY.md", "# Memory\n\n## Facts\n\n- secret-ish fact\n")

    response = client.delete(f"{MEMORY_URL}/memory", headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.json() == {"target": "memory", "chars": 0}

    # 落盘为模板：标题保留，正文清空。
    written = path.read_text(encoding="utf-8")
    assert written == MEMORY_TEMPLATE
    assert written.startswith("# Memory")

    # GET 复读：正文 0，仍是模板（exists 仍为真）。
    memory = _files_by_target(_get(client).json())["memory"]
    assert memory["chars"] == 0
    assert memory["exists"] is True


def test_delete_user_target(client: Any, home: Path) -> None:
    path = _write_memory(home, "USER.md", "# User\n\n## 偏好\n\n- 喜欢简短\n")

    response = client.delete(f"{MEMORY_URL}/user", headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.json() == {"target": "user", "chars": 0}
    assert path.read_text(encoding="utf-8") == USER_TEMPLATE


@pytest.mark.parametrize("target", ["foo", "MEMORY.md", "Memory", "users"])
def test_delete_invalid_target_is_404_and_leaves_file(
    client: Any, home: Path, target: str
) -> None:
    path = _write_memory(home, "MEMORY.md", "keep me exactly\n")

    response = client.delete(f"{MEMORY_URL}/{target}", headers=AUTH)

    assert response.status_code == 404, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "MEMORY_TARGET_NOT_FOUND"
    assert set(detail["targets"]) == {"memory", "user"}
    # 非法目标绝不改动任何文件。
    assert path.read_text(encoding="utf-8") == "keep me exactly\n"


def test_requires_bearer(client: Any, home: Path) -> None:
    _write_memory(home, "MEMORY.md", MEMORY_TEMPLATE)

    get_resp = _get(client, headers=None)
    assert get_resp.status_code == 401, get_resp.text

    del_resp = client.delete(f"{MEMORY_URL}/memory")
    assert del_resp.status_code == 401, del_resp.text
    # 未鉴权的删除不得落盘。
    assert _memories(home).joinpath("MEMORY.md").read_text(encoding="utf-8") == MEMORY_TEMPLATE
