#!/usr/bin/env python3
"""最小 stdio MCP Server（测试夹具，纯标准库、零第三方依赖）。

只实现测试需要的协议面：

- ``initialize`` / ``notifications/initialized`` / ``ping``
- ``tools/list``（支持 ``nextCursor`` 分页，分 2 页，带 ``inputSchema``）
- ``tools/call``：``echo`` / ``add`` / ``fail`` / ``sleep`` / ``server_stats``

``server_stats`` 返回进程内的 ``tools_list_calls`` / ``tools_call_count``，用于证明
客户端确实做了缓存（第二次 ``tools_list`` 不再打到 server）。``sleep`` 用于制造
客户端超时；``fail`` 返回 ``isError=true``。所有 stdout 只写协议帧，日志一律走
stderr（客户端会排空并用尾部做诊断）。
"""

from __future__ import annotations

import json
import os
import sys
import time

PROTOCOL_VERSION = "2024-11-05"
PAGE_SIZE = 2

TOOLS: list[dict[str, object]] = [
    {
        "name": "echo",
        "description": "Echo the given text back",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
    {
        "name": "add",
        "description": "Add two numbers",
        "inputSchema": {
            "type": "object",
            "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
            "required": ["a", "b"],
        },
    },
    {
        "name": "fail",
        "description": "Always returns isError=true",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "sleep",
        "description": "Sleep for N seconds then reply",
        "inputSchema": {
            "type": "object",
            "properties": {"seconds": {"type": "number"}},
            "required": ["seconds"],
        },
    },
    {
        "name": "server_stats",
        "description": "Return per-process request counters",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

_CALLS = {"tools_list": 0, "tools_call": 0}


def _write(payload: dict[str, object]) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    try:
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    except (BrokenPipeError, OSError):
        # 客户端已超时/关闭：安静退出，由 OS 回收。
        raise SystemExit(0)


def _text_result(text: str, *, is_error: bool = False) -> dict[str, object]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _as_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _handle_tool(name: str, arguments: dict[str, object]) -> dict[str, object]:
    _CALLS["tools_call"] += 1
    if name == "echo":
        return _text_result(f"echo: {arguments.get('text', '')}")
    if name == "add":
        total = _as_float(arguments.get("a")) + _as_float(arguments.get("b"))
        if total.is_integer():
            total = int(total)
        return _text_result(f"sum: {total}")
    if name == "fail":
        return _text_result("boom: intentional failure", is_error=True)
    if name == "sleep":
        seconds = max(_as_float(arguments.get("seconds")), 0.0)
        time.sleep(seconds)
        return _text_result(f"slept: {seconds}")
    if name == "server_stats":
        return _text_result(json.dumps(_CALLS, sort_keys=True))
    return _text_result(f"unknown tool: {name}", is_error=True)


def _tools_page(cursor: str | None) -> dict[str, object]:
    _CALLS["tools_list"] += 1
    try:
        start = int(cursor) if cursor else 0
    except ValueError:
        start = 0
    page = TOOLS[start : start + PAGE_SIZE]
    result: dict[str, object] = {"tools": page}
    next_index = start + PAGE_SIZE
    if next_index < len(TOOLS):
        result["nextCursor"] = str(next_index)
    return result


def main() -> int:
    print(f"[echo-mcp] ready pid={os.getpid()}", file=sys.stderr, flush=True)
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return 0
        text = line.decode("utf-8", "replace").strip()
        if not text:
            continue
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            print(f"[echo-mcp] bad json: {text[:200]}", file=sys.stderr, flush=True)
            continue
        if not isinstance(message, dict):
            continue

        method = message.get("method")
        request_id = message.get("id")
        params = message.get("params")
        if not isinstance(params, dict):
            params = {}

        if method == "initialize":
            _write(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "protocolVersion": str(params.get("protocolVersion") or PROTOCOL_VERSION),
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": "echo-mcp", "version": "0.1.0"},
                    },
                }
            )
            continue
        if method == "notifications/initialized" or method == "notifications/cancelled":
            continue
        if method == "ping":
            _write({"jsonrpc": "2.0", "id": request_id, "result": {}})
            continue
        if method == "tools/list":
            _write({"jsonrpc": "2.0", "id": request_id, "result": _tools_page(params.get("cursor"))})
            continue
        if method == "tools/call":
            name = str(params.get("name") or "")
            arguments = params.get("arguments")
            if not isinstance(arguments, dict):
                arguments = {}
            _write(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": _handle_tool(name, arguments),
                }
            )
            continue
        if request_id is not None:
            _write(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            )


if __name__ == "__main__":
    raise SystemExit(main())
