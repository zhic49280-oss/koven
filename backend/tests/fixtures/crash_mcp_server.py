#!/usr/bin/env python3
"""崩溃型 stdio MCP Server（测试夹具，纯标准库）。

与 ``echo_mcp_server.py`` 的差别只有一个：``crash`` 工具在**不返回任何响应**的
情况下直接 ``os._exit(9)``，用于验证「MCP 进程中途退出」时客户端是否返回结构化
错误、是否留下僵尸进程，以及后续调用是明确不可用还是可重新拉起。

stdout 只写协议帧，日志一律走 stderr。
"""

from __future__ import annotations

import json
import os
import sys

PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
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
        "name": "crash",
        "description": "Exit the process without replying (fault injection)",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _write(payload: dict) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    try:
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    except (BrokenPipeError, OSError):
        raise SystemExit(0)


def _result(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": False}


def _handle(tool: str, arguments: dict) -> None:
    if tool == "echo":
        _write(
            {
                "jsonrpc": "2.0",
                "id": _CURRENT_ID,
                "result": _result(f"echo: {arguments.get('text', '')}"),
            }
        )
        return
    if tool == "crash":
        # 关键：不写响应，直接退出，让客户端在等待中收到 EOF。
        sys.stderr.write("crash tool invoked: exiting with code 9\n")
        sys.stderr.flush()
        os._exit(9)
    _write(
        {
            "jsonrpc": "2.0",
            "id": _CURRENT_ID,
            "result": {"content": [{"type": "text", "text": f"unknown tool: {tool}"}], "isError": True},
        }
    )


_CURRENT_ID: object = None


def main() -> None:
    global _CURRENT_ID
    for raw in sys.stdin.buffer:
        try:
            message = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(message, dict):
            continue
        method = message.get("method")
        request_id = message.get("id")
        if method == "initialize":
            _CURRENT_ID = request_id
            _write(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "protocolVersion": PROTOCOL_VERSION,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "crash-mcp", "version": "0.1.0"},
                    },
                }
            )
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            _CURRENT_ID = request_id
            _write({"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            _CURRENT_ID = request_id
            params = message.get("params") or {}
            _handle(str(params.get("name") or ""), dict(params.get("arguments") or {}))
        elif method == "ping":
            _write({"jsonrpc": "2.0", "id": request_id, "result": {}})
        elif request_id is not None:
            _write(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"method not found: {method}"},
                }
            )


if __name__ == "__main__":
    main()
