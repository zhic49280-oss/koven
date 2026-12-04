"""OAuth 测试支撑：脚本化 Portal、假时钟、隔离的 MemoryVault。

所有用例共享同一套约定：

- ``Portal`` 按 ``(method, path)`` 脚本化响应，并完整记录请求（断言 grant_type、
  form 字段、请求次数）；
- ``MemoryVault`` 单实例注入，保证同一个用例内多次 service 调用看到同一份凭据；
- 假时钟让 ``interval`` 节流 / TTL 可确定推进，测试不真的 sleep。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl

import httpx
import pytest

from dev_swarm.api.app import create_app
from dev_swarm.providers.oauth import service
from dev_swarm.providers.vault import MemoryVault
from dev_swarm.runtime import handshake
from dev_swarm.storage.paths import AppPaths

API_TOKEN = "oauth-tests" * 4
AUTH = {"Authorization": f"Bearer {API_TOKEN}"}

Responder = Callable[[httpx.Request], httpx.Response]


def json_response(payload: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload)


def form_of(request: httpx.Request) -> dict[str, str]:
    return dict(parse_qsl(request.content.decode("utf-8")))


def json_of(request: httpx.Request) -> dict[str, Any]:
    return json.loads(request.content.decode("utf-8") or "{}")


@dataclass
class Portal:
    """按路径脚本化的假 Portal；每次请求都记录。"""

    routes: dict[tuple[str, str], list[Responder]] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)

    def add(self, method: str, path: str, *responders: Responder) -> "Portal":
        self.routes.setdefault((method.upper(), path), []).extend(responders)
        return self

    def add_json(self, method: str, path: str, payload: Any, status: int = 200) -> "Portal":
        return self.add(method, path, lambda _r: json_response(payload, status))

    def add_seq(self, method: str, path: str, payloads: list[tuple[int, Any]]) -> "Portal":
        for status, payload in payloads:
            self.add(method, path, lambda _r, s=status, p=payload: json_response(p, s))
        return self

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.method.upper(), request.url.path)
        queue = self.routes.get(key)
        if not queue:
            return json_response({"error": "unexpected_route", "path": request.url.path}, 599)
        responder = queue.pop(0) if len(queue) > 1 else queue[0]
        return responder(request)

    # ---- 断言辅助 ----------------------------------------------------
    def hits(self, method: str, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method.upper() == method.upper() and r.url.path == path]

    def count(self, method: str, path: str) -> int:
        return len(self.hits(method, path))


class FakeClock:
    """单调时钟：``sleep`` 直接把时间往前推，测试零等待。"""

    def __init__(self, start: float = 1_000.0) -> None:
        self.value = float(start)
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += float(seconds)

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(float(seconds))
        self.value += float(seconds)


@dataclass
class OAuthEnv:
    portal: Portal
    vault: MemoryVault
    clock: FakeClock
    paths: AppPaths
    opened: list[str] = field(default_factory=list)

    @property
    def providers_json(self) -> dict[str, Any]:
        target = self.paths.config_dir / "providers.json"
        if not target.exists():
            return {}
        return json.loads(target.read_text(encoding="utf-8"))


def install(tmp_path, monkeypatch: pytest.MonkeyPatch) -> OAuthEnv:
    """建立隔离环境：临时数据根 + 脚本化 Portal + 单实例 MemoryVault + 假时钟。"""
    home = tmp_path / "home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(home))
    paths = AppPaths(str(home))
    vault = MemoryVault(paths)
    portal = Portal()
    clock = FakeClock()
    opened: list[str] = []

    service.reset_sessions()
    service.set_vault_factory(lambda _paths=None: vault)
    service.set_http_factory(
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(portal), timeout=5.0)
    )
    service.set_clock(clock)
    service.set_browser_opener(lambda url: opened.append(url) or True)
    return OAuthEnv(portal=portal, vault=vault, clock=clock, paths=paths, opened=opened)


def teardown() -> None:
    service.reset_sessions()
    service.set_vault_factory(None)
    service.set_http_factory(None)
    service.set_clock(None)
    service.set_browser_opener(None)
    service.set_loopback_factory(None)


@pytest.fixture()
def oauth_env(tmp_path, monkeypatch) -> Iterator[OAuthEnv]:
    env = install(tmp_path, monkeypatch)
    yield env
    teardown()


@pytest.fixture()
async def api_client(oauth_env: OAuthEnv) -> AsyncIterator[httpx.AsyncClient]:
    """直连 FastAPI app；鉴权走进程内握手 token。"""
    handshake.set_handshake_token(API_TOKEN)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://sidecar.test", headers=AUTH, timeout=30.0
    ) as client:
        yield client
    handshake.clear_handshake_token()


def api_http() -> httpx.AsyncClient:
    """不经过 ASGI 的裸客户端（给 flows 直连测试用）。"""
    return httpx.AsyncClient(transport=httpx.MockTransport(Portal()), timeout=5.0)
