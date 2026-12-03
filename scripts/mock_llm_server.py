#!/usr/bin/env python3
"""确定性 OpenAI 兼容 mock LLM（stdlib），供 P5-02 的 mock 预演与 Playwright E2E 使用。

复用 scripts/e2e_real_llm.py 里的 MockLLM 决策器，外面套一层 HTTP/SSE，
让真实 Sidecar 通过 base_url 指向本机端口即可跑完整条链路（0 额度）。
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from e2e_real_llm import MockLLM  # noqa: E402

MODEL_NAME = "mock-swarm-1"

DECIDER = MockLLM()


def completion_body(decision: dict, model: str) -> dict:
    calls = decision.get("tool_calls") or []
    message = {"role": "assistant", "content": decision.get("content") or ""}
    if calls:
        message["tool_calls"] = [
            {
                "id": call.get("id") or f"call_{call.get('name')}",
                "type": "function",
                "function": {
                    "name": call.get("name") or "",
                    "arguments": call.get("arguments") or "{}",
                },
            }
            for call in calls
        ]
    return {
        "id": "chatcmpl-mock",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if calls else "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def sse_frames(decision: dict, model: str) -> list[str]:
    calls = decision.get("tool_calls") or []
    frames = []
    text = decision.get("content") or ""
    if text:
        frames.append(json.dumps({"choices": [{"index": 0, "delta": {"content": text}}]}, ensure_ascii=False))
    for index, call in enumerate(calls):
        delta = {
            "index": index,
            "id": call.get("id") or f"call_{call.get('name')}",
            "type": "function",
            "function": {"name": call.get("name") or "", "arguments": call.get("arguments") or "{}"},
        }
        frames.append(json.dumps({"choices": [{"index": 0, "delta": {"tool_calls": [delta]}}]}, ensure_ascii=False))
    frames.append(json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls" if calls else "stop"}]}))
    return frames


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 安静
        return

    def _json(self, payload: dict, code: int = 200) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.rstrip("/") in ("/v1/models", "/models"):
            self._json({"object": "list", "data": [{"id": MODEL_NAME, "object": "model"}]})
            return
        if self.path.rstrip("/") in ("/healthz", "/v1/healthz"):
            self._json({"ok": True})
            return
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            self._json({"error": {"message": "bad json"}}, 400)
            return
        messages = body.get("messages") or []
        model = str(body.get("model") or MODEL_NAME)
        decision = DECIDER.decide([m for m in messages if isinstance(m, dict)])
        if body.get("stream"):
            self._stream(decision, model)
            return
        self._json(completion_body(decision, model))

    def _stream(self, decision, model):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('Connection', 'close')
        self.end_headers()
        frames = sse_frames(decision, model)
