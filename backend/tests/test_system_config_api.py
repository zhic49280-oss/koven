"""定向测试：``/api/v1/system/config`` 的真实读写、校验与回滚。

只覆盖本卡新增接口，不依赖全量测试：

1. GET 如实反映 ``config.yaml``（缺失为 null，默认值不冒充）；
2. PUT 白名单键的类型校验（int/bool/str/enum）与 422 字段名；
3. 非白名单 400、密钥类键 403；
4. 写盘备份 + 原子替换失败/回读不一致时回滚。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import dev_swarm.storage.app_config as app_config
from dev_swarm.api.app import create_app
from dev_swarm.api.system_config import WHITELIST
from dev_swarm.runtime import handshake
from dev_swarm.storage.app_config import config_path, get_path, read_file_config
from dev_swarm.storage.paths import AppPaths

TOKEN = "c3d4" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
CONFIG_URL = "/api/v1/system/config"


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """每个用例独立数据根；避免碰到真实 ``%LOCALAPPDATA%\\Koven``。"""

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


def _get(client: Any) -> dict[str, Any]:
    response = client.get(CONFIG_URL, headers=AUTH)
    assert response.status_code == 200, response.text
    return response.json()


def _put(client: Any, key: str, value: Any) -> Any:
    return client.put(CONFIG_URL, headers=AUTH, json={"key": key, "value": value})


def _paths(home: Path) -> AppPaths:
    return AppPaths(str(home), create=False)


def _seed_file(home: Path, text: str) -> Path:
    target = config_path(_paths(home))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def test_get_reports_missing_without_defaults(client: Any, home: Path) -> None:
    body = _get(client)

    assert body["exists"] is False
    assert Path(body["config_file"]) == config_path(_paths(home))
    assert set(body["values"]) == set(WHITELIST)
    # 文件不存在时所有键都是 null，绝不拿 DEFAULT_CONFIG 冒充用户配置。
    assert all(value is None for value in body["values"].values())
    assert body["writable_keys"] == sorted(WHITELIST)
    assert body["limits"]


def test_get_reads_file_values_only(client: Any, home: Path) -> None:
    _seed_file(home, "model:\n  provider: openai\n")

    body = _get(client)

    assert body["exists"] is True
    assert body["values"]["model.provider"] == "openai"
    # 未写在文件里的键保持 null（即使代码内有默认值）。
    assert body["values"]["model.model"] is None
    assert body["values"]["agent.max_turns"] is None
    assert body["values"]["gateway.port"] is None


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("model.provider", "openai"),
        ("model.model", "gpt-5.1"),
        ("model.model", "gpt 4# beta"),  # 特殊字符走引号往返
        ("model.reasoning_effort", "high"),
        ("agent.max_turns", 42),
        ("agent.allow_writes", False),
        ("web.search.primary", "tavily"),
        ("gateway.host", "0.0.0.0"),
        ("gateway.port", 9000),
    ],
)
def test_put_round_trip_for_every_whitelist_kind(
    client: Any,
    home: Path,
    key: str,
    value: Any,
) -> None:
    response = _put(client, key, value)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["key"] == key
    assert body["value"] == value
    # 落盘到真实文件（而不是只回显请求）。
    assert get_path(read_file_config(_paths(home)), key) == value
    # GET 再读一次，确认读写对称。
    assert _get(client)["values"][key] == value


def test_put_backs_up_previous_file_and_drops_comments(client: Any, home: Path) -> None:
    original = "# 用户手写注释\nmodel:\n  provider: xiaomi\n"
    target = _seed_file(home, original)

    response = _put(client, "gateway.port", 9000)

    assert response.status_code == 200, response.text
    backup = Path(response.json()["backup"])
    assert backup.name == "config.yaml.bak"
    assert backup.read_text(encoding="utf-8") == original

    written = target.read_text(encoding="utf-8")
    assert "用户手写注释" not in written  # 已知局限：dump_config_text 会重排并丢注释
    assert get_path(read_file_config(_paths(home)), "gateway.port") == 9000
    assert get_path(read_file_config(_paths(home)), "model.provider") == "xiaomi"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("agent.max_turns", "40"),  # 字符串数字也拒绝，避免隐式转换
        ("agent.max_turns", True),  # bool 不能当 int
        ("agent.max_turns", 0),
        ("agent.max_turns", 1001),
        ("agent.allow_writes", "true"),
        ("agent.allow_writes", 1),
        ("model.reasoning_effort", "extreme"),
        ("web.search.primary", "bing"),
        ("gateway.port", 70000),
        ("gateway.port", 1.5),
        ("model.provider", ""),
        ("model.model", 123),
    ],
)
def test_put_rejects_invalid_value_with_field_name(
    client: Any,
    home: Path,
    key: str,
    value: Any,
) -> None:
    original = "model:\n  provider: xiaomi\n"
    target = _seed_file(home, original)

    response = _put(client, key, value)

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "INVALID_CONFIG_VALUE"
    assert detail["field"] == key
    assert detail["key"] == key
    # 校验失败不落盘、也不覆盖旧文件。
    assert target.read_text(encoding="utf-8") == original
    assert not target.with_name("config.yaml.bak").exists()


@pytest.mark.parametrize("key", ["model.temperature", "agent.max_turns_x", "model", "model..provider"])
def test_put_rejects_non_whitelist_key(client: Any, key: str) -> None:
    response = _put(client, key, 1)

    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "KEY_NOT_WRITABLE"
    assert detail["key"] == key
    assert set(detail["writable_keys"]) == set(WHITELIST)


@pytest.mark.parametrize(
    "key",
    ["model.api_key", "gateway.token", "web.search.secret", "auth.password", "notWhitelisted.apiKey"],
)
def test_put_rejects_secret_like_keys(client: Any, home: Path, key: str) -> None:
    response = _put(client, key, "sk-should-not-be-stored")

    assert response.status_code == 403, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "SECRET_KEY_FORBIDDEN"
    assert "密钥" in detail["message"] and "提供方" in detail["message"]
    assert "sk-should-not-be-stored" not in response.text
    # 密钥值不能落进 config.yaml。
    assert not config_path(_paths(home)).exists()


def test_put_atomic_write_failure_keeps_old_file(
    client: Any,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = "model:\n  provider: xiaomi\n"
    target = _seed_file(home, original)

    def boom(_src: Any, _dst: Any) -> None:  # noqa: ANN401 - 模拟 os.replace 失败
        raise OSError("replace boom")

    monkeypatch.setattr(app_config.os, "replace", boom)

    response = _put(client, "model.provider", "openai")

    assert response.status_code == 500, response.text
    assert response.json()["detail"]["code"] == "CONFIG_WRITE_FAILED"
    assert target.read_text(encoding="utf-8") == original
    # 临时文件必须清理干净，不能留在配置目录里。
    assert list(target.parent.glob("*.tmp")) == []


def test_put_readback_mismatch_rolls_back(
    client: Any,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = "model:\n  provider: xiaomi\n"
    target = _seed_file(home, original)
    real_read = app_config.read_file_config
    calls = {"count": 0}

    def tampered(paths: Any = None) -> dict[str, Any]:
        calls["count"] += 1
        if calls["count"] == 1:  # 第一次：事务开始前的原始读取
            return real_read(paths)
        return {"model": {"provider": "tampered"}}  # 回读时故意给错值

    monkeypatch.setattr(app_config, "read_file_config", tampered)

    response = _put(client, "model.provider", "openai")

    assert response.status_code == 500, response.text
    assert response.json()["detail"]["code"] == "CONFIG_WRITE_FAILED"
    # 回读校验失败 → 按 .bak 回滚到旧内容。
    assert target.read_text(encoding="utf-8") == original
    assert get_path(real_read(_paths(home)), "model.provider") == "xiaomi"


def test_get_reports_unreadable_file(client: Any, home: Path) -> None:
    _seed_file(home, "model:\n\tprovider: openai\n")  # Tab 缩进在 YAML 子集里非法

    response = client.get(CONFIG_URL, headers=AUTH)

    assert response.status_code == 500, response.text
    assert response.json()["detail"]["code"] == "CONFIG_READ_FAILED"
