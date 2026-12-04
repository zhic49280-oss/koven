"""B-B4 验收：``GET /api/v1/diagnostics/export`` 的内容、真实字段与凭据边界。

全部用例只写 ``tmp_path``；不碰真实数据根。断言直接读 zip 字节，避免只看文件名。
"""

from __future__ import annotations

import io
import json
import platform
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import dev_swarm
from dev_swarm.api.app import create_app
from dev_swarm.core.db import SwarmDB
from dev_swarm.core.migrations import MIGRATIONS
from dev_swarm.runtime import handshake
from dev_swarm.storage.paths import AppPaths

TOKEN = "b4d1" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
EXPORT_URL = "/api/v1/diagnostics/export"

#: 刻意写得可识别、且不会与正常输出重合的假凭据。
ENV_SECRET = "env-secret-value-9f3a"
DPAPI_SECRET = "dpapi-secret-value-7c1b"
CONFIG_SECRET = "config-secret-value-5e2d"
LOG_BEARER = "bearer-secret-value-2d4e"
LOG_SK = "sk-logsecret-1234567890"


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(target))
    handshake.set_handshake_token(TOKEN)
    try:
        yield target
    finally:
        handshake.clear_handshake_token()


@pytest.fixture()
def seeded(home: Path) -> AppPaths:
    """数据根里故意放上最容易泄漏的几类文件，并写一份真实 DB + 日志。"""

    paths = AppPaths(str(home))
    (paths.root / ".env").write_text(
        f"OPENAI_API_KEY={ENV_SECRET}\nDEEPSEEK_API_KEY={LOG_SK}\n",
        encoding="utf-8",
    )
    (paths.config_dir / "secrets.dpapi").write_bytes(DPAPI_SECRET.encode())
    (paths.config_dir / "config.yaml").write_text(
        f"model:\n  api_key: {CONFIG_SECRET}\n",
        encoding="utf-8",
    )
    paths.logs_dir.mkdir(parents=True, exist_ok=True)
    (paths.logs_dir / "backend.log").write_text(
        "\n".join(
            [
                "2026-12-04 INFO dev_swarm.runtime started",
                f"2026-12-04 INFO dev_swarm.providers Authorization: Bearer {LOG_BEARER}",
                f"2026-12-04 INFO dev_swarm.providers api_key={LOG_SK}",
                "2026-12-04 INFO dev_swarm.core.tail-marker",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (paths.logs_dir / "renderer-crash.log").write_text(
        '{"kind":"uncaught-error","message":"boom","source":"renderer"}\n',
        encoding="utf-8",
    )
    with SwarmDB(paths.db_path) as db:
        assert db.schema_version > 0
    return paths


@pytest.fixture()
def client(home: Path) -> Any:
    with TestClient(create_app()) as test_client:
        yield test_client


def _zip(response: Any) -> zipfile.ZipFile:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/zip")
    assert "koven-diagnostics-" in response.headers["content-disposition"]
    return zipfile.ZipFile(io.BytesIO(response.content))


def _blob(bundle: zipfile.ZipFile) -> bytes:
    return b"".join(bundle.read(name) for name in bundle.namelist())


def test_export_contains_required_sections_with_real_values(
    client: Any, seeded: AppPaths
) -> None:
    bundle = _zip(client.get(EXPORT_URL, headers=AUTH))
    names = set(bundle.namelist())

    assert {"README.txt", "diagnostics.json", "capabilities.json"} <= names
    assert "logs/backend.log.tail.txt" in names
    assert "logs/renderer-crash.log.tail.txt" in names
    # 白名单之外一律不允许出现（防止以后有人加目录递归）。
    assert names <= {
        "README.txt",
        "diagnostics.json",
        "capabilities.json",
        "logs/backend.log.tail.txt",
        "logs/renderer-crash.log.tail.txt",
        "logs/sidecar-crash.log.tail.txt",
    }

    report = json.loads(bundle.read("diagnostics.json"))
    assert report["schema"] == 1
    assert report["generated_at"].endswith("+00:00")
    assert report["system"]["app"] == "Koven"
    assert report["system"]["app_version"] == dev_swarm.__version__
    assert report["system"]["python_version"] == platform.python_version()
    assert report["system"]["platform"] == sys.platform
    assert report["system"]["frozen"] in (True, False)
    assert report["process"]["pid"] > 0
    assert Path(report["paths"]["home"]) == seeded.root

    expected_version = max(version for version, _sql, _desc in MIGRATIONS)
    database = report["database"]
    assert database["exists"] is True
    assert database["migration_version"] == expected_version
    assert database["known_max_version"] == expected_version
    assert database["migration_name"]
    assert database["size_bytes"] > 0
    assert database["error"] is None

    logs = report["logs"]
    assert "logs/backend.log.tail.txt" in logs["included"]
    assert "logs/renderer-crash.log.tail.txt" in logs["included"]
    assert logs["files"]["backend.log"]["included"] is True
    assert logs["files"]["backend.log"]["lines"] >= 3
    assert "tail-marker" in bundle.read("logs/backend.log.tail.txt").decode("utf-8")

    caps = json.loads(bundle.read("capabilities.json"))["capabilities"]
    assert {item["id"] for item in caps} >= {"files", "terminal", "web_extract", "browser"}
    assert all({"id", "enabled", "available", "degraded"} <= set(item) for item in caps)
    assert report["capabilities"] == caps


def test_export_never_contains_env_key_store_or_secret_values(
    client: Any, seeded: AppPaths
) -> None:
    bundle = _zip(client.get(EXPORT_URL, headers=AUTH))
    names = bundle.namelist()

    # 白名单：不打包 config/、不打包 .env、不打包密钥库。
    assert not any(".env" in name for name in names)
    assert not any("secrets.dpapi" in name for name in names)
    assert not any(name.startswith("config/") for name in names)
    assert not any(name.endswith("config.yaml") for name in names)

    blob = _blob(bundle)
    for secret in (ENV_SECRET, DPAPI_SECRET, CONFIG_SECRET, LOG_BEARER, LOG_SK):
        assert secret.encode("utf-8") not in blob, f"secret leaked: {secret}"

    # 日志仍在，但凭据被替换成占位符，排障上下文不丢。
    backend_log = bundle.read("logs/backend.log.tail.txt").decode("utf-8")
    assert "tail-marker" in backend_log
    assert "[REDACTED]" in backend_log


def test_export_requires_bearer_token(client: Any) -> None:
    response = client.get(EXPORT_URL)
    assert response.status_code == 401


def test_log_tail_is_bounded_and_keeps_only_recent_lines(
    client: Any, seeded: AppPaths
) -> None:
    old_secret = "old-line-secret-1a2b"
    extra = [f"line-{index}" for index in range(700)]
    extra[0] = f"old api_key={old_secret}"
    (seeded.logs_dir / "backend.log").write_text("\n".join(extra) + "\n", encoding="utf-8")

    bundle = _zip(client.get(EXPORT_URL, headers=AUTH))
    report = json.loads(bundle.read("diagnostics.json"))
    entry = report["logs"]["files"]["backend.log"]

    assert entry["truncated"] is True
    assert entry["lines"] <= 500
    text = bundle.read("logs/backend.log.tail.txt").decode("utf-8")
    assert "line-699" in text
    assert old_secret not in text


def test_export_redacts_oauth_tokens_in_logs(client: Any, seeded: AppPaths) -> None:
    """B-D7：订阅登录的 access/refresh token 进日志后，诊断包只留占位符。"""

    access_token = "nous-access-token-4f3a2b1c"
    refresh_token = "nous-refresh-token-9d8c7b6a"
    with (seeded.logs_dir / "backend.log").open("a", encoding="utf-8") as handle:
        handle.write(
            "2026-12-04 INFO dev_swarm.providers.oauth "
            f"access_token={access_token} refresh_token={refresh_token}\n"
        )
        handle.write(
            '2026-12-04 INFO dev_swarm.providers.oauth '
            f'{{"access_token": "{access_token}", "refresh_token": "{refresh_token}"}}\n'
        )

    bundle = _zip(client.get(EXPORT_URL, headers=AUTH))
    blob = _blob(bundle)
    text = bundle.read("logs/backend.log.tail.txt").decode("utf-8")

    assert access_token.encode("utf-8") not in blob
    assert refresh_token.encode("utf-8") not in blob
    assert "[REDACTED]" in text
    # 脱敏不等于整行删除：排障上下文仍在。
    assert "dev_swarm.providers.oauth" in text
