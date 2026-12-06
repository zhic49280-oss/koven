"""Codex Responses 供应商（订阅）与原生 ``web_search`` 的验收测试。

覆盖四类边界（全部走 ``httpx.MockTransport``，不连真实 ChatGPT 端点）：

1. **auth 读取**：``$CODEX_HOME``/``~/.codex/auth.json`` 只读解析，令牌不出现在
   ``repr`` / 公开表示 / REST 响应里；文件缺失、JSON 坏、没有令牌都报稳定错误码；
2. **流式**：Responses 事件（``output_text.delta`` / ``output_item.done`` /
   ``response.completed``）→ ``text`` / ``tool_call_delta`` / ``usage`` chunk；
3. **原生搜索开关**：``web.search_backend=openai-native`` 时请求带
   ``{"type":"web_search"}`` 且剥掉客户端同名函数工具；关掉时原样保留客户端工具；
4. **无登录**：网关报 ``AUTH_FAILED``、``POST /providers/codex`` 报
   ``CODEX_NOT_LOGGED_IN``，绝不伪造一个「已登录」的供应商。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from koven.api.app import create_app
from koven.providers import codex as codex_mod
from koven.providers.codex import CodexAuthError, read_auth
from koven.providers.errors import LLMError, LLMErrorCode
from koven.providers.gateway import LLMGateway
from koven.providers.types import NormalizedChunk, ProviderConfig, merge_tool_calls
from koven.runtime import handshake

TOKEN = "codex-token-" + "a1b2" * 8
ACCOUNT_ID = "acct-123456"
CONFIG_MODEL = "gpt-5.1-codex-max"

API = "/api/v1"

REST_TOKEN = "1a57" * 16
REST_HEADERS = {"Authorization": f"Bearer {REST_TOKEN}"}


# ---------------------------------------------------------------------------
# 环境与 HTTP 替身
# ---------------------------------------------------------------------------


@pytest.fixture()
def codex_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """伪造一份 Codex 登录目录：auth.json + config.toml（不含任何真实令牌）。"""

    home = tmp_path / "codex-home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "auth.json").write_text(
        json.dumps(
            {
                "auth_mode": "chatgpt",
                "OPENAI_API_KEY": None,
                "tokens": {
                    "access_token": TOKEN,
                    "refresh_token": "refresh-" + "b2c3" * 8,
                    "account_id": ACCOUNT_ID,
                },
                "last_refresh": "2026-12-06T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    (home / "config.toml").write_text(
        f'model = "{CONFIG_MODEL}"\nmodel_reasoning_effort = "medium"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("KOVEN_CODEX_HOME", str(home))
    monkeypatch.delenv("CODEX_API_KEY", raising=False)
    return home


def sse_body(events: list[dict[str, Any]]) -> bytes:
    frames = "".join(
        "data: " + json.dumps(event, ensure_ascii=False) + "\n\n" for event in events
    )
    return frames.encode("utf-8")


class Recorder:
    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self.requests: list[dict[str, Any]] = []
        self._handler = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = request.content.decode("utf-8") if request.content else ""
        self.requests.append(
            {"url": str(request.url), "body": body, "headers": dict(request.headers)}
        )
        return self._handler(request)


def make_client(
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[httpx.AsyncClient, Recorder]:
    recorder = Recorder(handler)
    return httpx.AsyncClient(transport=httpx.MockTransport(recorder)), recorder


def provider(**extra: Any) -> ProviderConfig:
    payload: dict[str, Any] = {
        "id": "codex",
        "type": "codex_responses",
        "base_url": "https://codex.example/v1",
        "default_model": "gpt-5.1-codex",
        "models": ["gpt-5.1-codex"],
        "timeout_s": 5.0,
        "credential_kind": "oauth_cli_import",
    }
    payload.update(extra)
    return ProviderConfig.from_dict(payload)


async def collect(
    gateway: LLMGateway,
    *,
    messages: list[dict[str, Any]] | None = None,
    tools: list[dict[str, Any]] | None = None,
) -> list[NormalizedChunk]:
    chunks: list[NormalizedChunk] = []
    async for chunk in gateway.stream_chat(
        messages or [{"role": "user", "content": "hi"}],
        tools,
        session_id="sess-codex",
    ):
        chunks.append(chunk)
    return chunks


TEXT_EVENTS = [
    {"type": "response.created", "response": {"id": "resp_1", "model": "gpt-5.1-codex"}},
    {
        "type": "response.output_item.added",
        "output_index": 0,
        "item": {"type": "message", "role": "assistant"},
    },
    {"type": "response.output_text.delta", "delta": "Hel"},
    {"type": "response.output_text.delta", "delta": "lo"},
    {
        "type": "response.completed",
        "response": {
            "id": "resp_1",
            "status": "completed",
            "usage": {
                "input_tokens": 120,
                "output_tokens": 8,
                "input_tokens_details": {"cached_tokens": 64},
            },
        },
    },
]


# ---------------------------------------------------------------------------
# 1. auth 读取
# ---------------------------------------------------------------------------


def test_read_auth_returns_token_and_never_exposes_it(codex_home: Path) -> None:
    auth = read_auth()

    assert auth.access_token == TOKEN
    assert auth.account_id == ACCOUNT_ID
    assert auth.auth_mode == "chatgpt"
    assert auth.path.endswith("auth.json")
    # repr / public() 都不带令牌本体。
    assert TOKEN not in repr(auth)
    public = auth.public()
    assert public["logged_in"] is True
    assert public["account_id"] == ACCOUNT_ID
    assert TOKEN not in json.dumps(public, ensure_ascii=False)


def test_read_auth_missing_file_is_not_logged_in(tmp_path: Path) -> None:
    with pytest.raises(CodexAuthError) as info:
        read_auth(tmp_path / "empty")
    assert info.value.code == "CODEX_NOT_LOGGED_IN"
    assert "codex login" in info.value.message


def test_read_auth_broken_json_is_invalid(tmp_path: Path) -> None:
    home = tmp_path / "broken"
    home.mkdir()
    (home / "auth.json").write_text("{not json", encoding="utf-8")

    with pytest.raises(CodexAuthError) as info:
        read_auth(home)
    assert info.value.code == "CODEX_AUTH_INVALID"


def test_model_catalog_prefers_codex_config_model(codex_home: Path) -> None:
    models = codex_mod.model_catalog()

    assert models[0] == CONFIG_MODEL
    # 只来自本机 config.toml + 显式 catalog：无重复、无空串。
    assert len(models) == len(set(models))
    assert set(models) >= set(codex_mod.CODEX_MODEL_CATALOG)
    assert codex_mod.default_model() == CONFIG_MODEL


# ---------------------------------------------------------------------------
# 2. 流式 + usage
# ---------------------------------------------------------------------------


async def test_stream_text_and_usage(codex_home: Path) -> None:
    client, recorder = make_client(lambda request: httpx.Response(200, content=sse_body(TEXT_EVENTS)))
    gateway = LLMGateway([provider()], http_client=client)
    try:
        chunks = await collect(
            gateway,
            messages=[
                {"role": "system", "content": "be brief"},
                {"role": "user", "content": "hi"},
            ],
        )
    finally:
        await gateway.aclose()

    assert "".join(chunk.text for chunk in chunks if chunk.kind == "text") == "Hello"
    usage = next(chunk.usage for chunk in chunks if chunk.kind == "usage")
    assert usage is not None
    assert usage.prompt_tokens == 120
    assert usage.completion_tokens == 8
    assert usage.cached_tokens == 64
    done = chunks[-1]
    assert done.kind == "done"
    assert done.finish_reason == "stop"

    request = recorder.requests[0]
    assert request["url"] == "https://codex.example/v1/responses"
    assert request["headers"]["authorization"] == f"Bearer {TOKEN}"
    assert request["headers"]["chatgpt-account-id"] == ACCOUNT_ID
    body = json.loads(request["body"])
    assert body["model"] == "gpt-5.1-codex"
    assert body["stream"] is True
    assert body["instructions"] == "be brief"
    assert body["input"][0]["role"] == "user"
    assert body["input"][0]["content"][0] == {"type": "input_text", "text": "hi"}


async def test_function_call_item_becomes_mergeable_tool_call(codex_home: Path) -> None:
    events = [
        {
            "type": "response.output_item.done",
            "output_index": 1,
            "item": {
                "type": "function_call",
                "call_id": "call_1",
                "name": "read_file",
                "arguments": '{"path": "a.py"}',
            },
        },
        {
            "type": "response.completed",
            "response": {"status": "completed", "usage": {"input_tokens": 3, "output_tokens": 2}},
        },
    ]
    client, _ = make_client(lambda request: httpx.Response(200, content=sse_body(events)))
    gateway = LLMGateway([provider()], http_client=client)
    try:
        chunks = await collect(gateway, tools=[{"name": "read_file", "parameters": {"type": "object"}}])
    finally:
        await gateway.aclose()

    calls = merge_tool_calls(chunks)
    assert len(calls) == 1
    assert calls[0].id == "call_1"
    assert calls[0].name == "read_file"
    assert calls[0].parsed == {"path": "a.py"}
    assert chunks[-1].finish_reason == "tool_calls"


# ---------------------------------------------------------------------------
# 3. 原生搜索开关
# ---------------------------------------------------------------------------

CLIENT_WEB_SEARCH = {
    "type": "function",
    "function": {"name": "web_search", "description": "client search", "parameters": {"type": "object"}},
}
READ_FILE_TOOL = {
    "type": "function",
    "function": {"name": "read_file", "description": "read", "parameters": {"type": "object"}},
}


async def test_native_backend_sends_web_search_and_drops_client_duplicate(codex_home: Path) -> None:
    client, recorder = make_client(lambda request: httpx.Response(200, content=sse_body(TEXT_EVENTS)))
    gateway = LLMGateway([provider()], http_client=client, web_search_backend="openai-native")
    try:
        await collect(gateway, tools=[CLIENT_WEB_SEARCH, READ_FILE_TOOL])
    finally:
        await gateway.aclose()

    body = json.loads(recorder.requests[0]["body"])
    tools = body["tools"]
    assert {"type": "web_search"} in tools
    # 客户端同名函数工具必须被剥掉，否则同一轮两套搜索互相打架。
    assert not [item for item in tools if item.get("type") == "function" and item.get("name") == "web_search"]
    assert [item for item in tools if item.get("type") == "function" and item.get("name") == "read_file"]


async def test_without_native_backend_keeps_client_web_search(codex_home: Path) -> None:
    client, recorder = make_client(lambda request: httpx.Response(200, content=sse_body(TEXT_EVENTS)))
    gateway = LLMGateway([provider()], http_client=client)
    try:
        await collect(gateway, tools=[CLIENT_WEB_SEARCH])
    finally:
        await gateway.aclose()

    body = json.loads(recorder.requests[0]["body"])
    tools = body["tools"]
    assert not [item for item in tools if item.get("type") == "web_search"]
    assert [item for item in tools if item.get("name") == "web_search"]


async def test_native_backend_reports_web_search_call(codex_home: Path) -> None:
    """``response.output_item.done`` 里的 ``web_search_call`` 归入 done.meta（不伪造正文）。"""

    events = [
        {
            "type": "response.output_item.done",
            "item": {"type": "web_search_call", "id": "ws_1", "status": "completed"},
        },
        {
            "type": "response.output_text.delta",
            "delta": "found it",
        },
        {"type": "response.completed", "response": {"status": "completed", "usage": {"input_tokens": 1, "output_tokens": 2}}},
    ]
    client, _ = make_client(lambda request: httpx.Response(200, content=sse_body(events)))
    gateway = LLMGateway([provider()], http_client=client, web_search_backend="openai-native")
    try:
        chunks = await collect(gateway, tools=[CLIENT_WEB_SEARCH])
    finally:
        await gateway.aclose()

    assert chunks[-1].meta["native_web_search"] is True


def test_native_search_config_resolution() -> None:
    from koven.providers.native_search import native_search_backend, native_web_search_enabled

    assert native_search_backend({"web": {"search_backend": "openai-native"}}) == "openai-native"
    assert native_search_backend({"web": {"search": {"backend": "openai-native"}}}) == "openai-native"
    assert native_web_search_enabled({"web": {"search_backend": "openai-native"}}) is True
    assert native_web_search_enabled({"web": {"search_backend": ""}}) is False
    assert native_web_search_enabled({"web": {"search_backend": "firecrawl"}}) is False


def test_app_config_exposes_search_backend() -> None:
    """``web.search_backend`` 必须能从真实 config.yaml 读出来（不是只认 dict）。"""

    from koven.providers.native_search import native_search_backend
    from koven.storage import app_config as ac

    assert native_search_backend(ac.AppConfig()) == ""
    data = ac.deep_merge(ac.DEFAULT_CONFIG, {"web": {"search_backend": "openai-native"}})
    text = ac.dump_config_text(data)
    parsed = ac.parse_config_text(text)
    assert parsed["web"]["search_backend"] == "openai-native"
    assert native_search_backend(ac.AppConfig(**parsed)) == "openai-native"


# ---------------------------------------------------------------------------
# 4. 无登录
# ---------------------------------------------------------------------------


async def test_gateway_without_auth_raises_auth_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KOVEN_CODEX_HOME", str(tmp_path / "no-codex"))
    monkeypatch.delenv("CODEX_API_KEY", raising=False)
    client, recorder = make_client(lambda request: httpx.Response(200, content=sse_body(TEXT_EVENTS)))
    gateway = LLMGateway([provider()], http_client=client)
    try:
        with pytest.raises(LLMError) as info:
            await collect(gateway)
    finally:
        await gateway.aclose()

    assert info.value.code is LLMErrorCode.AUTH_FAILED
    assert "codex login" in str(info.value)
    # 没登录就不该发出任何请求。
    assert recorder.requests == []


# ---------------------------------------------------------------------------
# 5. REST：创建 / 列表 / 状态
# ---------------------------------------------------------------------------


@pytest.fixture()
def rest_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home = tmp_path / "koven-home"
    monkeypatch.setenv("KOVEN_HOME", str(home))
    handshake.set_handshake_token(REST_TOKEN)
    try:
        with TestClient(create_app()) as client:
            yield client
    finally:
        handshake.clear_handshake_token()


def test_post_providers_codex_without_login_is_explicit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KOVEN_HOME", str(tmp_path / "koven-home"))
    monkeypatch.setenv("KOVEN_CODEX_HOME", str(tmp_path / "no-codex"))
    handshake.set_handshake_token(REST_TOKEN)
    try:
        with TestClient(create_app()) as client:
            response = client.post(f"{API}/providers/codex", headers=REST_HEADERS)
            status = client.get(f"{API}/providers/codex", headers=REST_HEADERS)
    finally:
        handshake.clear_handshake_token()

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "CODEX_NOT_LOGGED_IN"
    assert "codex login" in detail["message"]

    assert status.status_code == 200
    body = status.json()
    assert body["logged_in"] is False
    assert body["message"]


def test_create_codex_provider_and_list(codex_home: Path, rest_home) -> None:
    created = rest_home.post(f"{API}/providers/codex", headers=REST_HEADERS)
    assert created.status_code == 201, created.text
    record = created.json()
    assert record["id"] == "codex"
    assert record["type"] == "codex_responses"
    assert record["credential_kind"] == "oauth_cli_import"
    assert record["models"][0] == CONFIG_MODEL
    assert record["default_model"] == CONFIG_MODEL
    # 有 codex login 就有可用凭据（key 仍来自 auth.json，不是保险库）。
    assert record["has_key"] is True
    assert TOKEN not in created.text

    listed = rest_home.get(f"{API}/providers", headers=REST_HEADERS)
    assert listed.status_code == 200
    items = listed.json()
    codex_items = [item for item in items if item["id"] == "codex"]
    assert len(codex_items) == 1
    assert codex_items[0]["type"] == "codex_responses"
    assert codex_items[0]["models"] == record["models"]

    status = rest_home.get(f"{API}/providers/codex", headers=REST_HEADERS)
    assert status.status_code == 200
    body = status.json()
    assert body["logged_in"] is True
    assert body["auth_mode"] == "chatgpt"
    assert body["account_id"] == ACCOUNT_ID
    assert TOKEN not in status.text


def test_codex_models_endpoint_uses_catalog_without_network(codex_home: Path, rest_home) -> None:
    created = rest_home.post(f"{API}/providers/codex", headers=REST_HEADERS)
    assert created.status_code == 201, created.text

    response = rest_home.get(f"{API}/providers/codex/models", headers=REST_HEADERS)
    assert response.status_code == 200, response.text
    models = response.json()["models"]
    assert models[0] == CONFIG_MODEL
    assert set(codex_mod.CODEX_MODEL_CATALOG) <= set(models)
