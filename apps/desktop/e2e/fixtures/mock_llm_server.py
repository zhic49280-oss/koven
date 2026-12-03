#!/usr/bin/env python3
"""确定性 mock LLM HTTP 服务（P5-02 E2E 固件）。

只用 Python 标准库，提供 OpenAI 兼容的 ``POST /v1/chat/completions``：

- ``stream=true`` 时按真实 SSE 语义回放 ``delta.content`` 与
  ``delta.tool_calls`` **分片**（首片带 id/name，后续片只带 arguments 片段），
  让后端 ``OpenAICompatAdapter`` + ``merge_tool_calls`` 走完整解析路径；
- 决策逻辑按 system prompt 区分角色（架构师 / verifier / 开发成员），
  与 ``scripts/e2e_real_llm.py`` 的闭环节拍一致：init_run → lock_contract →
  dispatch_wave；成员 read_file → write_file + run_command → submit_card_result；
- 端口默认 ``0``（系统分配），启动后向 stdout 打一行
  ``MOCK_LLM_READY {"port": <n>, "model": "<name>"}`` 供 Playwright 读取；
- ``--selftest`` 自己起服务、发一次流式请求并断言分片能被 OpenAI 兼容规则
  重新组装成合法 tool_call，退出码 0/1。

不要把这个服务当真实模型：它只回放脚本，不做任何网络访问。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Mapping, Sequence

DEFAULT_MODEL = "devswarm-mock"
DOD_COMMAND = "python -m pytest -q"

ARCHITECT_MARK = "架构师"
VERIFIER_MARKS = ("你是 verifier", "(verifier)", "[verifier]")

WRITE_SENTINEL = ""  # 占位（保留以兼容增量写入）


class MockLLM:
    """按角色脚本推进的确定性决策器（复用 e2e_real_llm.py 的语义）。"""

    def __init__(self) -> None:
        self.calls = 0
        self._lock = threading.Lock()

    @staticmethod
    def _tool_calls(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for message in messages:
            if str(message.get("role")) != "assistant":
                continue
            for call in message.get("tool_calls") or []:
                if not isinstance(call, Mapping):
                    continue
                function = call.get("function") if isinstance(call.get("function"), Mapping) else {}
                out.append(
                    {
                        "id": str(call.get("id") or ""),
                        "name": str((function or {}).get("name") or call.get("name") or ""),
                        "arguments": str(
                            (function or {}).get("arguments", call.get("arguments", "{}"))
                        ),
                    }
                )
        return out

    @staticmethod
    def _tool_text(messages: Sequence[Mapping[str, Any]]) -> str:
        return "\n".join(
            str(message.get("content") or "")
            for message in messages
            if str(message.get("role")) == "tool"
        )

    def decide(self, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        with self._lock:
            self.calls += 1
        system = " ".join(
            str(m.get("content") or "") for m in messages if str(m.get("role")) == "system"
        )
        names = [str(call.get("name") or "") for call in self._tool_calls(messages)]
        if ARCHITECT_MARK in system:
            return self._architect(messages, names)
        if any(mark in system for mark in VERIFIER_MARKS):
            return self._verifier(messages, names)
        return self._developer(messages, names)

    def _architect(self, messages, names) -> dict[str, Any]:
        if "devswarm_init_run" not in names:
            return self._call(
                "devswarm_init_run",
                {
                    "goal": "把 greet.py 的 greet() 返回值改成 hello world 并让 tests/test_greet.py 通过",
                    "title": "greet hello world",
                    "mode": "collab",
                },
            )
        if "devswarm_lock_contract" not in names:
            return self._call(
                "devswarm_lock_contract",
                {
                    "contract_md": (
                        "## Contract\n"
                        "- 只改 greet.py 与 tests/test_greet.py\n"
                        f"- DoD: {DOD_COMMAND}"
                    ),
                    "cards": [
                        {
                            "role": "backend",
                            "title": "greet returns hello world",
                            "goal": "把 greet.py 的 greet() 返回值改成 hello world，并让 tests/test_greet.py 通过",
                            "ownership": ["greet.py", "tests/**"],
                        }
                    ],
                },
            )
        if "devswarm_dispatch_wave" not in names:
            return self._call("devswarm_dispatch_wave", {})
        return {"content": "已派发第 1 轮，等待子成员。（mock）"}

    def _developer(self, messages, names) -> dict[str, Any]:
        if "read_file" not in names:
            return self._call("read_file", {"path": "greet.py"})
        if "write_file" not in names:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_write",
                        "name": "write_file",
                        "arguments": json.dumps(
                            {
                                "path": "greet.py",
                                "content": (
                                    "def greet():\n"
                                    '    """Return the greeting used by the app."""\n'
                                    '    return "hello world"\n'
                                ),
                            },
                            ensure_ascii=False,
                        ),
                    },
                    {
                        "id": "call_test",
                        "name": "run_command",
                        "arguments": json.dumps({"command": DOD_COMMAND}),
                    },
                ],
            }
        if "devswarm_submit_card_result" not in names:
            evidence = sorted(set(re.findall(r"(?<![A-Za-z0-9_-])ev-[0-9a-f]{6,8}", self._tool_text(messages))))
            return self._call(
                "devswarm_submit_card_result",
                {
                    "status": "done",
                    "summary": "greet() 已返回 hello world；python -m pytest -q 通过。",
                    "evidence_ids": evidence[:4],
                },
            )
        return {"content": "开发完成：greet() 返回 hello world，测试通过。（mock）"}

    def _verifier(self, messages, names) -> dict[str, Any]:
        if "run_command" not in names:
            return self._call("run_command", {"command": DOD_COMMAND})
        if "devswarm_submit_card_result" not in names:
            evidence = sorted(set(re.findall(r"(?<![A-Za-z0-9_-])ev-[0-9a-f]{6,8}", self._tool_text(messages))))
            return self._call(
                "devswarm_submit_card_result",
                {
                    "status": "done",
                    "summary": "白纸重跑 python -m pytest -q 通过。",
                    "evidence_ids": evidence[:4],
                },
            )
        return {"content": "APPROVE"}

    @staticmethod
    def _call(name: str, args: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "content": "",
            "tool_calls": [
                {
                    "id": f"call_{name}",
                    "name": name,
                    "arguments": json.dumps(args, ensure_ascii=False),
                }
            ],
        }


def _sse_frame(payload: Mapping[str, Any]) -> bytes:
    """单个 SSE 数据帧（OpenAI 兼容：`data: {json}\n\n`）。"""

    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


def _chunk_text(text: str, size: int = 12) -> list[str]:
    return [text[index : index + size] for index in range(0, len(text), size)] or [""]


def build_sse_frames(decision: Mapping[str, Any], model: str) -> list[dict[str, Any]]:
    """把一个决策展开成 OpenAI 流式 chunk 列表（纯函数，selftest 直接断言）。

    tool_call 分片顺序（后端按 index 拼接，不修补）：
    1. 首片：``{index, id, type:"function", function:{name, arguments:""}}``；
    2. 中间片：每片只带 ``function.arguments`` 的一个子串；
    3. 收尾片：``finish_reason="tool_calls"``；
    4. 最后一片 ``usage``（choices 为空），与 ``stream_options.include_usage`` 对齐。
    """

    frames: list[dict[str, Any]] = []
    base = {"id": "chatcmpl-mock", "object": "chat.completion.chunk", "model": model}

    def choice(delta: Mapping[str, Any], finish: str | None = None) -> dict[str, Any]:
        return {**base, "choices": [{"index": 0, "delta": dict(delta), "finish_reason": finish}]}

    frames.append(choice({"role": "assistant", "content": ""}))

    content = str(decision.get("content") or "")
    for piece in _chunk_text(content):
        if piece:
            frames.append(choice({"content": piece}))

    calls = decision.get("tool_calls") or []
    for index, call in enumerate(calls):
        name = str(call.get("name") or "")
        arguments = str(call.get("arguments") or "")
        call_id = str(call.get("id") or f"call_{index}")
        frames.append(
            choice(
                {
                    "tool_calls": [
                        {
                            "index": index,
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": ""},
                        }
                    ]
                }
            )
        )
        for piece in _chunk_text(arguments, size=17):
            if piece:
                frames.append(
                    choice(
                        {
                            "tool_calls": [
                                {
                                    "index": index,
                                    "function": {"arguments": piece},
                                }
                            ]
                        }
                    )
                )

    frames.append(choice({}, "tool_calls" if calls else "stop"))
    frames.append(
        {
            **base,
            "choices": [],
            "usage": {
                "prompt_tokens": 1,
                "completion_tokens": 1,
                "total_tokens": 2,
                "prompt_tokens_details": {"cached_tokens": 0},
            },
        }
    )
    return frames




class _Handler(BaseHTTPRequestHandler):
    """OpenAI 兼容端点；每个请求只做决策 + 回放，不落盘。"""

    protocol_version = "HTTP/1.0"
    server_version = "MockLLM/1.0"

    # 由 serve_forever 的父进程注入
    llm: MockLLM

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003 - 覆盖基类
        sys.stderr.write("[mock-llm] " + (fmt % args) + "\n")
        sys.stderr.flush()

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
        if self.path.rstrip("/").endswith("/models"):
            self._send_json(
                200,
                {
                    "object": "list",
                    "data": [
                        {"id": DEFAULT_MODEL, "object": "model", "owned_by": "devswarm-e2e"}
                    ],
                },
            )
            return
        self._send_json(404, {"error": {"message": f"unknown path {self.path}"}})

    def _send_json(self, status: int, payload: Mapping[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._send_json(404, {"error": {"message": "unknown path " + self.path}})
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            self._send_json(400, {"error": {"message": "bad json: " + str(exc)}})
            return
        messages = payload.get("messages") or []
        if not isinstance(messages, list):
            messages = []
        decision = self.llm.decide(messages)
        model = str(payload.get("model") or DEFAULT_MODEL)
        if not payload.get("stream"):
            self._send_json(200, {
                "id": "chatcmpl-mock",
                "object": "chat.completion",
                "model": model,
                "choices": [{
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": decision.get("content") or "",
                        "tool_calls": [
                            {"id": c.get("id"), "type": "function",
                             "function": {"name": c.get("name"), "arguments": c.get("arguments")}}
                            for c in (decision.get("tool_calls") or [])
                        ],
                    },
                    "finish_reason": "tool_calls" if decision.get("tool_calls") else "stop",
                }],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            })
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        for frame in build_sse_frames(decision, model):
            self.wfile.write(_sse_frame(frame))
            self.wfile.flush()
        self.wfile.flush()
        return


def make_server(host, port):
    handler = type("MockHandler", (_Handler,), {"llm": MockLLM()})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def parse_stream(raw):
    calls = {}
    text = []
    prefix = "data:"
    for line in raw.decode("utf-8").split(chr(10)):
        if not line.startswith(prefix):
            continue


        data = line[5:].strip()
        if len(data) == 0:
            continue
        event = json.loads(data)
        for choice in event.get("choices") or ():
            delta = choice.get("delta") or {}
            if delta.get("content"):
                text.append(delta["content"])


            for call in delta.get("tool_calls") or ():
                idx = int(call.get("index", 0))
                bucket = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if call.get("id"):
                    bucket["id"] = call["id"]
                fn = call.get("function") or {}
                if fn.get("name"):
                    bucket["name"] = fn["name"]
                bucket["arguments"] += fn.get("arguments") or ""
    return "".join(text), [calls[i] for i in sorted(calls)]


def selftest():
    server = make_server("127.0.0.1", 0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        payload = {
            "model": DEFAULT_MODEL,
            "stream": True,
            "messages": [
                {"role": "system", "content": "你是架构师"},
                {"role": "user", "content": "go"},
            ],
        }
        body = json.dumps(payload).encode("utf-8")
        url = "http://127.0.0.1:%d/v1/chat/completions" % port
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
        _, calls = parse_stream(raw)
        assert len(calls) == 1, calls
        call = calls[0]
        assert call["name"] == "devswarm_init_run", call
        args = json.loads(call["arguments"])
        assert args["mode"] == "collab", args
    finally:
        server.shutdown()
    print("SELFTEST_OK")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="deterministic mock LLM for dev-swarm E2E")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    server = make_server(args.host, args.port)
    port = server.server_address[1]
    print("MOCK_LLM_READY " + json.dumps({"port": port, "model": DEFAULT_MODEL}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0




if __name__ == "__main__":
    raise SystemExit(main())
