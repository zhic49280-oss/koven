"""Krea / Nous Portal 生图网关验收（FAL 作对照），**全部 HTTP 走 ``MockTransport``**。

覆盖任务要求的口径：

* 三个后端成功路径（FAL 队列 / Krea 作业 / Portal chat-completions）；
* 401 → ``MANAGED_AUTH_FAILED``、402/403（权益）→ ``MANAGED_NOT_ENTITLED``；
* 轮询超时 → ``MANAGED_IMAGE_TIMEOUT``（504），与 FAL 同口径；
* 网关成功但没有图片 URL → ``MANAGED_IMAGE_EMPTY``，绝不回占位图；
* 目录外模型 → ``IMAGE_MODEL_UNSUPPORTED``（501）；无 token → ``MANAGED_NO_TOKEN``。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from koven.api import images as images_api
from koven.api import search as search_api
from koven.api.app import create_app
from koven.integrations import managed_tools
from koven.integrations.managed_tools import ManagedToolError, NousManagedTools
from koven.providers.vault import MemoryVault
from koven.runtime import handshake
from koven.tools import image_tools
from koven.tools.base import ToolContext

TOKEN = "p6s2" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOUS_TOKEN = "nous-access-token"

FAL_GATEWAY = "fal-gateway.nousresearch.com"
KREA_GATEWAY = "krea-gateway.nousresearch.com"
PORTAL_HOST = "inference-api.nousresearch.com"


# ---------------------------------------------------------------------------
# fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture()
def data_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "image-home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(home))
    return home


@pytest.fixture()
def vault(monkeypatch: pytest.MonkeyPatch) -> MemoryVault:
    store = MemoryVault()
    monkeypatch.setattr(search_api, "_VAULT_FACTORY", lambda: store)
    return store


@pytest.fixture()
def client(data_home: Path):
    handshake.set_handshake_token(TOKEN)
    with TestClient(create_app()) as test_client:
        yield test_client
    handshake.clear_handshake_token()


def gateway(**kwargs: Any) -> NousManagedTools:
    """带 mock sleep 的托管客户端（轮询不真等）。"""

    async def no_sleep(_: float) -> None:
        return None

    kwargs.setdefault("token_reader", lambda: NOUS_TOKEN)
    kwargs.setdefault("sleep", no_sleep)
    return NousManagedTools(**kwargs)


def _json(request: httpx.Request) -> dict[str, Any]:
    body = json.loads(request.content.decode("utf-8") or "{}")
    assert isinstance(body, dict)
    return body


# ---------------------------------------------------------------------------
# FAL（对照组，口径基准）
# ---------------------------------------------------------------------------


async def test_fal_success_submits_polls_and_reads_result() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.host}{request.url.path}")
        if request.method == "POST":
            body = _json(request)
            assert body["prompt"] == "a cat"
            assert body["image_size"] == "landscape_16_9"
            return httpx.Response(
                200,
                json={
                    "request_id": "req-1",
                    "status_url": f"https://{FAL_GATEWAY}/status/req-1",
                    "response_url": f"https://{FAL_GATEWAY}/result/req-1",
                },
            )
        if request.url.path.startswith("/status/"):
            return httpx.Response(200, json={"status": "COMPLETED"})
        return httpx.Response(200, json={"images": [{"url": "https://cdn.example/cat.png"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        result = await gateway().generate_image(
            "a cat", model="fal-ai/flux-2-pro", aspect_ratio="landscape", client=http
        )

    assert seen[0] == f"POST {FAL_GATEWAY}/fal-ai/flux-2-pro"
    assert result["backend"] == "fal"
    assert result["images"] == ["https://cdn.example/cat.png"]


async def test_fal_401_is_auth_failed_and_402_is_not_entitled() -> None:
    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "token expired"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(unauthorized)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway().generate_image("a cat", model="fal-ai/flux-2-pro", client=http)
    assert excinfo.value.code == "MANAGED_AUTH_FAILED"
    assert excinfo.value.api_status == 401

    def forbidden(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "no entitlement for fal"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway().generate_image("a cat", model="fal-ai/flux-2-pro", client=http)
    assert excinfo.value.code == "MANAGED_NOT_ENTITLED"
    assert excinfo.value.api_status == 403


async def test_fal_poll_timeout_is_504() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(
                200,
                json={
                    "request_id": "req-1",
                    "status_url": f"https://{FAL_GATEWAY}/status/req-1",
                    "response_url": f"https://{FAL_GATEWAY}/result/req-1",
                },
            )
        return httpx.Response(200, json={"status": "IN_PROGRESS"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway(max_polls=3).generate_image(
                "a cat", model="fal-ai/flux-2-pro", client=http
            )
    assert excinfo.value.code == "MANAGED_IMAGE_TIMEOUT"
    assert excinfo.value.api_status == 504


# ---------------------------------------------------------------------------
# Krea 网关
# ---------------------------------------------------------------------------


def _krea_handler(
    seen: list[str],
    bodies: list[dict[str, Any]],
    *,
    job_states: list[dict[str, Any]] | None = None,
    submit_status: int = 200,
    submit_body: dict[str, Any] | None = None,
) -> Any:
    states = list(job_states or [{"status": "completed", "result": {"urls": ["https://cdn.example/krea.png"]}}])

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.host}{request.url.path}")
        if request.method == "POST":
            bodies.append(_json(request))
            if submit_status >= 400:
                return httpx.Response(submit_status, json={"error": "boom"})
            return httpx.Response(200, json=submit_body or {"job_id": "job-1"})
        if request.url.path.startswith("/jobs/"):
            state = states.pop(0) if len(states) > 1 else states[0]
            return httpx.Response(200, json=state)
        return httpx.Response(404, json={"error": "unexpected"})

    return handler


async def test_krea_success_submit_poll_and_result_urls() -> None:
    seen: list[str] = []
    bodies: list[dict[str, Any]] = []
    handler = _krea_handler(
        seen,
        bodies,
        job_states=[
            {"status": "sampling"},
            {"status": "completed", "result": {"urls": ["https://cdn.example/krea.png"]}},
        ],
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        result = await gateway().generate_image(
            "a cat", model="krea-2-medium", aspect_ratio="landscape", client=http
        )

    assert seen[0] == f"POST {KREA_GATEWAY}/generate/image/krea/krea-2/medium"
    assert seen[1] == f"GET {KREA_GATEWAY}/jobs/job-1"
    assert bodies[0] == {
        "prompt": "a cat",
        "resolution": "1K",
        "creativity": "medium",
        "aspect_ratio": "16:9",
    }
    assert result["backend"] == "krea"
    assert result["request_id"] == "job-1"
    assert result["images"] == ["https://cdn.example/krea.png"]
    assert result["aspect_ratio"] == "landscape"


async def test_krea_submit_sends_bearer_and_idempotency_key() -> None:
    captured: dict[str, str] = {}
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            captured["auth"] = request.headers.get("authorization", "")
            captured["idem"] = request.headers.get("x-idempotency-key", "")
            bodies.append(_json(request))
            return httpx.Response(200, json={"job_id": "job-9"})
        return httpx.Response(200, json={"status": "completed", "result": {"url": "https://cdn.example/k.png"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        result = await gateway().generate_image("a cat", model="krea-3", client=http)

    assert captured["auth"] == f"Bearer {NOUS_TOKEN}"
    assert captured["idem"]  # 网关按 idempotency key 计费，必须每次提交一个新 key
    # Krea 3 走 thinking_mode，不发 creativity。
    assert bodies[0]["thinking_mode"] == "fast"
    assert "creativity" not in bodies[0]
    assert result["images"] == ["https://cdn.example/k.png"]


async def test_krea_401_is_auth_failed() -> None:
    seen: list[str] = []
    handler = _krea_handler(seen, [], submit_status=401)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway().generate_image("a cat", model="krea-2-medium", client=http)
    assert excinfo.value.code == "MANAGED_AUTH_FAILED"
    assert excinfo.value.http_status == 401


async def test_krea_403_not_entitled() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "subscription does not include krea"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway().generate_image("a cat", model="krea-2-medium", client=http)
    assert excinfo.value.code == "MANAGED_NOT_ENTITLED"
    assert excinfo.value.api_status == 403


async def test_krea_poll_timeout_is_504() -> None:
    seen: list[str] = []
    handler = _krea_handler(seen, [], job_states=[{"status": "backlogged"}])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway(max_polls=3).generate_image("a cat", model="krea-2-large", client=http)
    assert excinfo.value.code == "MANAGED_IMAGE_TIMEOUT"
    assert excinfo.value.api_status == 504


async def test_krea_completed_without_urls_never_fabricates() -> None:
    seen: list[str] = []
    handler = _krea_handler(seen, [], job_states=[{"status": "completed", "result": {"urls": []}}])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway().generate_image("a cat", model="krea-2-medium-turbo", client=http)
    assert excinfo.value.code == "MANAGED_IMAGE_EMPTY"


async def test_krea_failed_job_is_image_failed() -> None:
    seen: list[str] = []
    handler = _krea_handler(
        seen, [], job_states=[{"status": "failed", "result": {"error": "nsfw blocked"}}]
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway().generate_image("a cat", model="krea-2-medium", client=http)
    assert excinfo.value.code == "MANAGED_IMAGE_FAILED"
    assert "nsfw blocked" in excinfo.value.message


# ---------------------------------------------------------------------------
# Nous Portal（chat-completions）
# ---------------------------------------------------------------------------

PORTAL_OK = {
    "id": "chatcmpl-1",
    "choices": [
        {"message": {"images": [{"image_url": {"url": "https://cdn.example/portal.png"}}]}}
    ],
}


async def test_portal_success_uses_chat_completions() -> None:
    seen: list[str] = []
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.host}{request.url.path}")
        bodies.append(_json(request))
        assert request.headers.get("authorization") == f"Bearer {NOUS_TOKEN}"
        return httpx.Response(200, json=PORTAL_OK)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        result = await gateway().generate_image(
            "a cat", model="openai/gpt-5.4-image-2", aspect_ratio="portrait", client=http
        )

    assert seen == [f"POST {PORTAL_HOST}/v1/chat/completions"]
    assert bodies[0]["model"] == "openai/gpt-5.4-image-2"
    assert bodies[0]["modalities"] == ["image", "text"]
    assert bodies[0]["image_config"] == {"aspect_ratio": "9:16"}
    assert bodies[0]["messages"][0]["content"] == [{"type": "text", "text": "a cat"}]
    assert result["backend"] == "portal"
    assert result["request_id"] == "chatcmpl-1"
    assert result["images"] == ["https://cdn.example/portal.png"]


async def test_portal_401_and_403() -> None:
    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "invalid token"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(unauthorized)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway().generate_image("a cat", model="google/gemini-3-pro-image", client=http)
    assert excinfo.value.code == "MANAGED_AUTH_FAILED"

    def gated(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"detail": "insufficient credits for this model"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(gated)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway().generate_image("a cat", model="google/gemini-3-pro-image", client=http)
    assert excinfo.value.code == "MANAGED_NOT_ENTITLED"
    assert excinfo.value.api_status == 403


async def test_portal_empty_images_is_managed_image_empty() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        # 200 但只有文本：绝不当成功，也不补占位图。
        return httpx.Response(200, json={"choices": [{"message": {"content": "cannot draw"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway().generate_image(
                "a cat", model="google/gemini-3.1-flash-image", client=http
            )
    assert excinfo.value.code == "MANAGED_IMAGE_EMPTY"
    assert excinfo.value.api_status == 502


async def test_portal_unknown_model_404_maps_to_model_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "model not found"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway().generate_image("a cat", model="openai/gpt-5.4-image-2", client=http)
    assert excinfo.value.code == "MANAGED_MODEL_UNAVAILABLE"
    assert excinfo.value.api_status == 501


@pytest.mark.parametrize("model", ["krea-2-medium", "openai/gpt-5.4-image-2"])
async def test_managed_backends_without_token_are_explicit(model: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - 不该发请求
        raise AssertionError(f"没有 token 不该请求 {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await NousManagedTools(token_reader=lambda: None).generate_image(
                "a cat", model=model, client=http
            )
    assert excinfo.value.code == "MANAGED_NO_TOKEN"
    assert excinfo.value.hint


async def test_unknown_model_is_501_before_any_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - 不该发请求
        raise AssertionError(f"目录外模型不该请求 {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(ManagedToolError) as excinfo:
            await gateway().generate_image("a cat", model="dall-e-3", client=http)
    assert excinfo.value.code == "IMAGE_MODEL_UNSUPPORTED"
    assert excinfo.value.api_status == 501


# ---------------------------------------------------------------------------
# REST：/image/models 真目录 + /image/config 切后端 + /image/generate 路由
# ---------------------------------------------------------------------------


def test_models_endpoint_lists_every_wired_backend(client: TestClient) -> None:
    body = client.get("/api/v1/image/models", headers=AUTH).json()
    backends = {item["backend"] for item in body["models"]}
    assert backends == {"fal", "krea", "portal"}
    assert body["supported_backends"] == ["fal", "krea", "portal"]
    assert body["default_models"] == {
        "fal": "fal-ai/flux-2/klein/9b",
        "krea": "krea-2-medium",
        "portal": "openai/gpt-5.4-image-2",
    }
    for item in body["models"]:
        assert item["sizes"], f"{item['id']} 缺尺寸映射"


def test_config_switches_backend_and_rejects_unknown(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        images_api, "build_managed_client", lambda vault=None: gateway(token_reader=lambda: NOUS_TOKEN)
    )
    portal = client.put("/api/v1/image/config", json={"backend": "portal"}, headers=AUTH)
    assert portal.status_code == 200, portal.text
    body = portal.json()
    assert body["backend"] == "portal"
    assert body["model"] == "openai/gpt-5.4-image-2"
    assert body["ready"] is True

    bad_backend = client.put("/api/v1/image/config", json={"backend": "midjourney"}, headers=AUTH)
    assert bad_backend.status_code == 501
    assert bad_backend.json()["detail"]["code"] == "MANAGED_BACKEND_UNSUPPORTED"

    bad_model = client.put("/api/v1/image/config", json={"model": "dall-e-3"}, headers=AUTH)
    assert bad_model.status_code == 501
    assert bad_model.json()["detail"]["code"] == "IMAGE_MODEL_UNSUPPORTED"

    mismatch = client.put(
        "/api/v1/image/config", json={"backend": "fal", "model": "krea-2-medium"}, headers=AUTH
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["detail"]["code"] == "IMAGE_BACKEND_MISMATCH"

    # 失败的选择不落配置：仍是上一次成功的 portal。
    assert client.get("/api/v1/image/config", headers=AUTH).json()["backend"] == "portal"


def test_generate_endpoint_routes_krea_through_krea_gateway(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []
    handler = _krea_handler(
        seen, [], job_states=[{"status": "completed", "result": {"urls": ["https://cdn.example/k.png"]}}]
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(images_api, "build_managed_client", lambda vault=None: gateway(client=http))
    try:
        response = client.post(
            "/api/v1/image/generate",
            json={"prompt": "a cat", "model": "krea-2-medium"},
            headers=AUTH,
        )
    finally:
        import asyncio

        asyncio.run(http.aclose())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["backend"] == "krea"
    assert body["images"] == ["https://cdn.example/k.png"]
    assert seen[0].startswith(f"POST {KREA_GATEWAY}/generate/image/krea/krea-2/medium")


def test_generate_endpoint_reports_empty_images_as_502(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "no image"}}]})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(images_api, "build_managed_client", lambda vault=None: gateway(client=http))
    try:
        response = client.post(
            "/api/v1/image/generate",
            json={"prompt": "a cat", "model": "google/gemini-3-pro-image"},
            headers=AUTH,
        )
    finally:
        import asyncio

        asyncio.run(http.aclose())
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "MANAGED_IMAGE_EMPTY"


# ---------------------------------------------------------------------------
# 工具层：krea 模型真的走 Krea 网关
# ---------------------------------------------------------------------------


async def test_image_tool_generates_via_krea(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    handler = _krea_handler(
        seen, [], job_states=[{"status": "completed", "result": {"urls": ["https://cdn.example/k.png"]}}]
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        ctx = ToolContext(
            session_id="s", worktree_path=".", extras={"managed_tools": gateway(client=http)}
        )
        result = await image_tools.execute(
            ctx, "image_generate", {"prompt": "a cat", "model": "krea-2-medium"}
        )
    assert result.ok is True, result.content
    assert result.meta["backend"] == "krea"
    assert result.meta["images"] == ["https://cdn.example/k.png"]


def test_image_backends_all_supported_and_catalog_consistent() -> None:
    for name, meta in managed_tools.IMAGE_BACKENDS.items():
        assert meta["supported"] is True, f"{name} 未接线"
        assert meta["protocol"]
        assert managed_tools.image_default_model(name)
        assert managed_tools.image_models_for(name)
    # 目录里每个 id 都能反查回自己的后端，且 Krea 项都必须带提交路径。
    for item in managed_tools.IMAGE_MODELS:
        assert NousManagedTools.image_model_backend(item["id"]) == item["backend"]
        assert item["sizes"], f"{item['id']} 缺尺寸映射"
        if item["backend"] == "krea":
            assert str(item.get("submit_path") or "").startswith("/generate/image/krea/")
