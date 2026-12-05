"""桌面壳访问本地 sidecar 的 CORS 契约（回归测试）。

背景（已实测）：桌面渲染进程用浏览器 ``fetch`` 打 ``http://127.0.0.1:<随机端口>``，
而 ``create_app()`` 原先没有 CORS 中间件 —— dev 页面（``http://localhost:5173``）
被浏览器拦成 ``Failed to fetch``，打包态 ``file://`` 页面的 ``Origin: null`` 同样失败，
新 UI 首屏直接显示「连接不上本地服务」。

本文件锁四件事：

1. ``OPTIONS /api/v1/projects``（受 Bearer 保护的路径）在**不带 token** 时，
   来自 localhost / 127.0.0.1 / ``null`` 的预检必须返回 2xx 且带 ACAO；
   —— 同时证明 CORS 在 ``BearerAuthMiddleware`` 之外层（顺序不能反）。
2. 简单请求（``GET /api/v1/health``）同样回 ACAO。
3. 外部 origin（``https://evil.example``）**不**回 ACAO（预检 400 也不回）。
4. 边界：CORS 没有放宽鉴权 —— 允许 origin + 无 token 仍是 401；
   带合法 token 的跨源请求才 200。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from koven.api.app import CORS_ALLOW_ORIGIN_REGEX, create_app
from koven.runtime import handshake

#: dev 页面 origin（electron-vite 默认端口）。
DEV_ORIGIN = "http://localhost:5173"
#: 预检请求必带；缺了它 Starlette 不会走 preflight 分支。
PREFLIGHT_HEADERS = {"Access-Control-Request-Method": "GET"}

#: 32 字节 hex token，与 server_main 的握手格式一致。
TOKEN = "7d1e" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _acao(response) -> str | None:
    return response.headers.get("access-control-allow-origin")


@pytest.mark.parametrize(
    "origin",
    [
        DEV_ORIGIN,
        "http://127.0.0.1:5173",
        "http://localhost:8080",  # 端口可变
        "http://localhost",  # 无端口也合法
        "null",  # 打包态 file:// 页面
    ],
)
def test_preflight_allowed_origins_bypass_bearer(client: TestClient, origin: str) -> None:
    """受保护路径的预检：2xx + 回显 origin（且没被 401 拦）。"""
    response = client.options(
        "/api/v1/projects",
        headers={"Origin": origin, **PREFLIGHT_HEADERS},
    )
    assert response.status_code == 200, response.text
    assert _acao(response) == origin
    assert "GET" in response.headers["access-control-allow-methods"]
    assert response.headers["access-control-max-age"] == "600"


def test_preflight_mirrors_requested_headers(client: TestClient) -> None:
    """``allow_headers=["*"]``：把浏览器请求的头原样回显（Bearer 要走预检）。"""
    requested = "authorization, content-type"
    response = client.options(
        "/api/v1/projects",
        headers={
            "Origin": DEV_ORIGIN,
            **PREFLIGHT_HEADERS,
            "Access-Control-Request-Headers": requested,
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["access-control-allow-headers"] == requested


def test_preflight_external_origin_gets_no_acao(client: TestClient) -> None:
    """外部 origin 预检：明确 400，且**没有** ACAO（浏览器因此不会发真实请求）。"""
    response = client.options(
        "/api/v1/projects",
        headers={"Origin": "https://evil.example", **PREFLIGHT_HEADERS},
    )
    assert response.status_code == 400
    assert _acao(response) is None


def test_simple_request_allowed_origin_gets_acao(client: TestClient) -> None:
    """非预检请求（health 免鉴权）也要回 ACAO，否则 ``fetch`` 读不到响应。"""
    response = client.get("/api/v1/health", headers={"Origin": DEV_ORIGIN})
    assert response.status_code == 200
    assert _acao(response) == DEV_ORIGIN


def test_simple_request_null_origin_gets_acao(client: TestClient) -> None:
    """打包态 ``file://``：Origin 字面量是 ``null``，同样要放行。"""
    response = client.get("/api/v1/health", headers={"Origin": "null"})
    assert response.status_code == 200
    assert _acao(response) == "null"


def test_simple_request_external_origin_gets_no_acao(client: TestClient) -> None:
    """外部 origin 的普通请求：服务照常响应，但不给 ACAO（浏览器侧读不到）。"""
    response = client.get("/api/v1/health", headers={"Origin": "https://evil.example"})
    assert response.status_code == 200
    assert _acao(response) is None


def test_cors_does_not_loosen_bearer_auth(client: TestClient) -> None:
    """安全边界：允许的 origin 也不代表免鉴权 —— 无 token 依旧 401。"""
    response = client.get("/api/v1/projects", headers={"Origin": DEV_ORIGIN})
    assert response.status_code == 401
    assert response.json()["detail"] == "missing or invalid bearer token"


def test_authorized_cross_origin_request_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    """带合法 Bearer 的跨源 POST：放行并回 ACAO（token 校验本身没被改动）。"""
    monkeypatch.setattr(handshake, "_TOKEN", TOKEN)
    try:
        with TestClient(create_app()) as client:
            response = client.post(
                "/api/v1/auth/ws-ticket",
                json={"session_id": "sess-cors"},
                headers={"Origin": DEV_ORIGIN, **AUTH},
            )
    finally:
        handshake.clear_handshake_token()

    assert response.status_code == 200, response.text
    assert response.json()["session_id"] == "sess-cors"
    assert _acao(response) == DEV_ORIGIN


def test_origin_regex_is_anchored() -> None:
    """正则必须整串匹配：防止 ``http://localhost.evil.example`` 之类的后缀绕过。"""
    import re

    pattern = re.compile(CORS_ALLOW_ORIGIN_REGEX)
    assert pattern.fullmatch(DEV_ORIGIN)
    assert pattern.fullmatch("null")
    assert not pattern.fullmatch("http://localhost.evil.example")
    assert not pattern.fullmatch("https://localhost:5173")
    assert not pattern.fullmatch("http://127.0.0.1.evil.example:5173")
