"""定向测试：``/api/v1/updates/{check,download,install}``。

全部 HTTP 走 ``httpx.MockTransport``（不联网），覆盖：

1. 未配置清单地址 → ``configured=false`` 且**一个请求都不发**（不编版本号）；
2. 配置后成功 → 返回清单里的真实 ``latest/notes/url/sha256``；
3. 超时 / 连不上 / 非 200 / 非 JSON / 清单缺版本 / 非法 URL → 明确错误码；
4. 下载只认清单里的 https URL，落 ``<home>/updates/``，返回真实字节数与 sha256；
   sha256 不匹配、中途超时都**不留半截文件**；
5. 安装固定 501（列出原因，不执行任何安装动作）；
6. 配置项 ``updates.manifest_url`` 进 settings 白名单且能读写。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from koven import __version__
from koven.api import updates as updates_api
from koven.api.app import create_app
from koven.runtime import handshake

TOKEN = "a7f1" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}

MANIFEST_URL = "https://updates.example.test/koven/manifest.json"
ARTIFACT_URL = "https://updates.example.test/koven/koven_agent-9.9.9-py3-none-any.whl"
ARTIFACT = b"PK\x03\x04 fake wheel bytes"
SHA = hashlib.sha256(ARTIFACT).hexdigest()

CHECK_URL = "/api/v1/updates/check"
DOWNLOAD_URL = "/api/v1/updates/download"
INSTALL_URL = "/api/v1/updates/install"
CONFIG_URL = "/api/v1/system/config"


# ---------------------------------------------------------------------------
# fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_client_factory() -> Any:
    """每个用例后恢复真实客户端工厂，避免 mock 泄漏到别的测试。"""

    yield
    updates_api.set_client_factory(None)


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    handshake.set_handshake_token(TOKEN)
    try:
        yield target
    finally:
        handshake.clear_handshake_token()


@pytest.fixture()
def client(home: Path) -> Any:
    with TestClient(create_app()) as test_client:
        yield test_client


def _seed_manifest_url(home: Path, url: str) -> Path:
    """直接写 config.yaml（等价于用户在设置页保存），避免测试依赖写入接口。"""

    target = home / "config.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f'updates:\n  manifest_url: "{url}"\n', encoding="utf-8")
    return target


def _use_transport(handler: Any) -> None:
    """把路由的 HTTP 客户端换成 MockTransport（``handler`` 自己记录请求）。"""

    transport = httpx.MockTransport(handler)

    def factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=transport, follow_redirects=True)

    updates_api.set_client_factory(factory)


def _manifest(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "version": "9.9.9",
        "notes": "修了三个问题",
        "url": ARTIFACT_URL,
        "sha256": SHA,
    }
    payload.update(overrides)
    return payload


def _handler(
    manifest: dict[str, Any] | None,
    *,
    manifest_status: int = 200,
    manifest_body: bytes | None = None,
    artifact: bytes = ARTIFACT,
    artifact_chunks: Any = None,
    calls: list[str] | None = None,
) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if calls is not None:
            calls.append(url)
        if url == MANIFEST_URL:
            if manifest_body is not None:
                return httpx.Response(manifest_status, content=manifest_body)
            return httpx.Response(manifest_status, json=manifest)
        if url == ARTIFACT_URL:
            if artifact_chunks is not None:
                return httpx.Response(200, content=artifact_chunks)
            return httpx.Response(200, content=artifact)
        return httpx.Response(404, json={"error": "unexpected url"})

    return handler


def _check(client: Any) -> Any:
    return client.get(CHECK_URL, headers=AUTH)


# ---------------------------------------------------------------------------
# check：未配置
# ---------------------------------------------------------------------------


def test_check_unconfigured_does_not_touch_network(client: Any) -> None:
    def factory() -> httpx.AsyncClient:  # pragma: no cover - 不应被调用
        raise AssertionError("未配置清单地址时不许发 HTTP 请求")

    updates_api.set_client_factory(factory)

    response = _check(client)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["configured"] is False
    assert body["current_version"] == __version__
    # 没有检查就没有「检查时间」，更不能编一个 latest。
    assert body["latest"] is None
    assert body["url"] is None
    assert body["update_available"] is None
    assert body["checked_at"] is None


def test_check_unconfigured_when_manifest_url_is_blank(client: Any, home: Path) -> None:
    _seed_manifest_url(home, "")

    assert _check(client).json()["configured"] is False


# ---------------------------------------------------------------------------
# check：成功
# ---------------------------------------------------------------------------


def test_check_success_returns_manifest_values(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)
    calls: list[str] = []
    _use_transport(_handler(_manifest(), calls=calls))

    response = _check(client)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["configured"] is True
    assert body["current_version"] == __version__
    assert body["latest"] == "9.9.9"
    assert body["notes"] == "修了三个问题"
    assert body["url"] == ARTIFACT_URL
    assert body["sha256"] == SHA
    assert body["manifest_url"] == MANIFEST_URL
    assert body["update_available"] is True
    assert body["checked_at"].endswith("Z")
    assert calls == [MANIFEST_URL]


def test_check_same_version_is_not_an_update(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)
    _use_transport(_handler(_manifest(version=__version__)))

    body = _check(client).json()

    assert body["latest"] == __version__
    assert body["update_available"] is False


def test_check_old_version_on_manifest_is_not_an_update(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)
    _use_transport(_handler(_manifest(version="0.0.1")))

    assert _check(client).json()["update_available"] is False


def test_check_reports_missing_notes_as_null(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)
    manifest = _manifest()
    manifest.pop("notes")
    _use_transport(_handler(manifest))

    body = _check(client).json()

    assert body["notes"] is None
    assert body["latest"] == "9.9.9"


def test_manifest_reads_exactly_the_documented_keys(client: Any, home: Path) -> None:
    """清单只读 :data:`MANIFEST_KEYS` 里的字段；多出来的键（如 channel）忽略不报错。"""

    assert set(updates_api.MANIFEST_KEYS) == {"version", "notes", "url", "sha256"}

    _seed_manifest_url(home, MANIFEST_URL)
    _use_transport(_handler(_manifest(channel="beta", size=12345)))

    body = _check(client).json()

    assert body["latest"] == "9.9.9"
    assert "channel" not in body


# ---------------------------------------------------------------------------
# check：失败路径（错误码明确）
# ---------------------------------------------------------------------------


def test_check_timeout_returns_504(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("connect timeout", request=request)

    _use_transport(handler)

    response = _check(client)

    assert response.status_code == 504, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "UPDATE_CHECK_TIMEOUT"
    assert MANIFEST_URL in detail["manifest_url"]


def test_check_unreachable_returns_502(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("name resolution failed", request=request)

    _use_transport(handler)

    response = _check(client)

    assert response.status_code == 502, response.text
    assert response.json()["detail"]["code"] == "UPDATE_CHECK_UNREACHABLE"


def test_check_http_error_returns_502_with_status(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)
    _use_transport(_handler(_manifest(), manifest_status=503))

    response = _check(client)

    assert response.status_code == 502, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "UPDATE_CHECK_HTTP_ERROR"
    assert detail["status_code"] == 503


def test_check_non_json_body_returns_502(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)
    _use_transport(_handler(None, manifest_body=b"<html>nope</html>"))

    response = _check(client)

    assert response.status_code == 502, response.text
    assert response.json()["detail"]["code"] == "UPDATE_CHECK_INVALID_RESPONSE"


@pytest.mark.parametrize(
    "manifest",
    [
        {"url": ARTIFACT_URL},  # 缺 version
        {"version": "", "url": ARTIFACT_URL},  # 空 version
        {"version": "nightly", "url": ARTIFACT_URL},  # 非点分数字
        {"version": "9.9.9", "url": "http://insecure.test/a.whl"},  # 非 https 下载地址
        {"version": "9.9.9", "url": ARTIFACT_URL, "sha256": "abc"},  # 坏 sha256
    ],
)
def test_check_rejects_broken_manifest(client: Any, home: Path, manifest: dict[str, Any]) -> None:
    _seed_manifest_url(home, MANIFEST_URL)
    _use_transport(_handler(manifest))

    response = _check(client)

    assert response.status_code == 502, response.text
    assert response.json()["detail"]["code"] == "UPDATE_MANIFEST_INVALID"


@pytest.mark.parametrize(
    "manifest_url",
    [
        "http://updates.example.test/manifest.json",
        "updates.example.test/manifest.json",
        "https://user:pass@updates.example.test/manifest.json",
        "https://",
    ],
)
def test_check_rejects_invalid_configured_url_before_request(
    client: Any, home: Path, manifest_url: str
) -> None:
    _seed_manifest_url(home, manifest_url)

    def factory() -> httpx.AsyncClient:  # pragma: no cover - 不应被调用
        raise AssertionError("非法地址不该发请求")

    updates_api.set_client_factory(factory)

    response = _check(client)

    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "UPDATE_URL_INVALID"


# ---------------------------------------------------------------------------
# download
# ---------------------------------------------------------------------------


def _updates_files(home: Path) -> list[str]:
    target = home / "updates"
    if not target.is_dir():
        return []
    return sorted(path.name for path in target.iterdir())


def test_download_writes_real_file_into_home_updates(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)
    calls: list[str] = []
    _use_transport(_handler(_manifest(), calls=calls))

    response = client.post(DOWNLOAD_URL, headers=AUTH, json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["bytes"] == len(ARTIFACT)
    assert body["sha256"] == SHA
    assert body["verified"] is True
    assert body["version"] == "9.9.9"
    assert body["url"] == ARTIFACT_URL

    target = Path(body["path"])
    assert target.parent == (home / "updates").resolve()
    assert target.name == "koven_agent-9.9.9-py3-none-any.whl"
    assert target.read_bytes() == ARTIFACT
    # 只留最终产物：没有 .part / 临时文件残留。
    assert _updates_files(home) == [target.name]
    assert [str(MANIFEST_URL), ARTIFACT_URL] == calls


def test_download_checksum_mismatch_leaves_nothing(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)
    _use_transport(_handler(_manifest(sha256="0" * 64)))

    response = client.post(DOWNLOAD_URL, headers=AUTH)

    assert response.status_code == 502, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "UPDATE_CHECKSUM_MISMATCH"
    assert detail["actual"] == SHA
    assert _updates_files(home) == []


def test_download_timeout_mid_stream_leaves_no_partial_file(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)

    async def chunks() -> Any:
        yield b"PK\x03\x04 first chunk"
        raise httpx.ReadTimeout("stalled mid-download")

    _use_transport(_handler(_manifest(), artifact_chunks=chunks()))

    response = client.post(DOWNLOAD_URL, headers=AUTH)

    assert response.status_code == 504, response.text
    assert response.json()["detail"]["code"] == "UPDATE_DOWNLOAD_TIMEOUT"
    assert _updates_files(home) == []


def test_download_without_configured_url_returns_400(client: Any) -> None:
    response = client.post(DOWNLOAD_URL, headers=AUTH)

    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "UPDATE_NOT_CONFIGURED"


def test_download_refuses_caller_supplied_url(client: Any, home: Path) -> None:
    """请求体只收校验和；传 url 一律 422（引擎不是任意文件下载器）。"""

    _seed_manifest_url(home, MANIFEST_URL)

    response = client.post(
        DOWNLOAD_URL,
        headers=AUTH,
        json={"url": "https://evil.example.test/payload.exe"},
    )

    assert response.status_code == 422, response.text
    assert _updates_files(home) == []


def test_download_manifest_without_url_is_invalid(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)
    manifest = _manifest()
    manifest.pop("url")
    _use_transport(_handler(manifest))

    response = client.post(DOWNLOAD_URL, headers=AUTH)

    assert response.status_code == 502, response.text
    assert response.json()["detail"]["code"] == "UPDATE_MANIFEST_INVALID"


def test_download_rejects_bad_expected_sha256(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)

    response = client.post(DOWNLOAD_URL, headers=AUTH, json={"expected_sha256": "not-a-hash"})

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "UPDATE_CHECKSUM_INVALID"


def test_download_rejects_pin_conflicting_with_manifest(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)
    _use_transport(_handler(_manifest()))

    response = client.post(DOWNLOAD_URL, headers=AUTH, json={"expected_sha256": "1" * 64})

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "UPDATE_CHECKSUM_PIN_CONFLICT"
    assert _updates_files(home) == []


def test_download_accepts_matching_pin_without_manifest_checksum(client: Any, home: Path) -> None:
    _seed_manifest_url(home, MANIFEST_URL)
    _use_transport(_handler(_manifest(sha256="")))

    response = client.post(DOWNLOAD_URL, headers=AUTH, json={"expected_sha256": SHA})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sha256"] == SHA
    assert body["verified"] is True


def test_download_artifact_too_large_aborts(
    client: Any, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_manifest_url(home, MANIFEST_URL)
    monkeypatch.setattr(updates_api, "MAX_ARTIFACT_BYTES", 4)
    _use_transport(_handler(_manifest(sha256="")))

    response = client.post(DOWNLOAD_URL, headers=AUTH)

    assert response.status_code == 413, response.text
    assert response.json()["detail"]["code"] == "UPDATE_ARTIFACT_TOO_LARGE"
    assert _updates_files(home) == []


# ---------------------------------------------------------------------------
# install：固定 501
# ---------------------------------------------------------------------------


def test_install_always_returns_501_with_reasons(client: Any) -> None:
    response = client.post(INSTALL_URL, headers=AUTH)

    assert response.status_code == 501, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "INSTALL_UNSUPPORTED"
    assert detail["reasons"] == list(updates_api.INSTALL_BLOCKERS)
    assert detail["artifact"] is None
    assert detail["platform"]
    assert "koven update" in detail["hint"]


def test_install_reports_located_artifact_but_still_refuses(client: Any, home: Path) -> None:
    artifact = home / "updates" / "koven_agent-9.9.9-py3-none-any.whl"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(ARTIFACT)

    response = client.post(INSTALL_URL, headers=AUTH, json={"path": str(artifact)})

    assert response.status_code == 501, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "INSTALL_UNSUPPORTED"
    assert detail["artifact"] == str(artifact.resolve())
    assert artifact.is_file()  # 只读定位：文件没被改动/删除


def test_install_rejects_path_outside_home(client: Any, tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere" / "evil.whl"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_bytes(b"not ours")

    response = client.post(INSTALL_URL, headers=AUTH, json={"path": str(outside)})

    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "INSTALL_PATH_OUTSIDE_HOME"


def test_install_missing_artifact_returns_404(client: Any, home: Path) -> None:
    response = client.post(
        INSTALL_URL, headers=AUTH, json={"path": str(home / "updates" / "missing.whl")}
    )

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "INSTALL_ARTIFACT_NOT_FOUND"


# ---------------------------------------------------------------------------
# 鉴权 / 配置项接线
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method,url", [("get", CHECK_URL), ("post", DOWNLOAD_URL), ("post", INSTALL_URL)])
def test_updates_requires_bearer_token(client: Any, method: str, url: str) -> None:
    response = getattr(client, method)(url)

    assert response.status_code == 401, response.text


def test_settings_whitelist_accepts_and_clears_manifest_url(client: Any, home: Path) -> None:
    written = client.put(
        CONFIG_URL, headers=AUTH, json={"key": "updates.manifest_url", "value": MANIFEST_URL}
    )

    assert written.status_code == 200, written.text
    assert written.json()["value"] == MANIFEST_URL
    assert client.get(CONFIG_URL, headers=AUTH).json()["values"]["updates.manifest_url"] == MANIFEST_URL

    cleared = client.put(CONFIG_URL, headers=AUTH, json={"key": "updates.manifest_url", "value": ""})

    assert cleared.status_code == 200, cleared.text
    assert client.get(CONFIG_URL, headers=AUTH).json()["values"]["updates.manifest_url"] == ""
    # 清空后立刻回到「未配置」，不顺手续用旧地址。
    assert _check(client).json()["configured"] is False


@pytest.mark.parametrize(
    "value",
    [
        "http://updates.example.test/manifest.json",
        "ftp://updates.example.test/manifest.json",
        "updates.example.test/manifest.json",
        "https://user:pass@updates.example.test/manifest.json",
        " https://updates.example.test/manifest.json",
        123,
        None,
    ],
)
def test_settings_whitelist_rejects_non_https_manifest_url(client: Any, value: Any) -> None:
    response = client.put(CONFIG_URL, headers=AUTH, json={"key": "updates.manifest_url", "value": value})

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["field"] == "updates.manifest_url"


def test_latest_updates_queries_github_release_and_caches(client: Any) -> None:
    updates_api.clear_latest_cache()
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "tag_name": "v99.1.0",
                "body": "Release notes preview",
                "html_url": "https://github.com/zhic49280-oss/koven/releases/tag/v99.1.0",
                "assets": [
                    {
                        "name": "koven-setup.exe",
                        "browser_download_url": "https://github.com/zhic49280-oss/koven/releases/download/v99.1.0/koven-setup.exe",
                    }
                ],
            },
        )

    _use_transport(handler)
    first = client.get("/api/v1/updates/latest", headers=AUTH)
    assert first.status_code == 200
    body = first.json()
    assert body["configured"] is True
    assert body["latest"] == "99.1.0"
    assert body["update_available"] is True
    assert body["url"].endswith("/koven-setup.exe")
    assert body["notes"] == "Release notes preview"
    assert len(seen) == 1

    second = client.get("/api/v1/updates/latest", headers=AUTH)
    assert second.status_code == 200
    assert len(seen) == 1


def test_latest_updates_handles_offline_gracefully(client: Any) -> None:
    updates_api.clear_latest_cache()

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    _use_transport(handler)
    resp = client.get("/api/v1/updates/latest?refresh=true", headers=AUTH)
    assert resp.status_code == 200
    body = resp.json()
    assert body["configured"] is True
    assert body["latest"] is None
    assert body["update_available"] is None
