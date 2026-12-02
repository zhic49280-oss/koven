"""内置 Python MCP Server 的通用 stdio 循环（零依赖，仅标准库）。

只实现 ``initialize`` / ``notifications/initialized`` / ``ping`` / ``tools/list`` /
``tools/call``，供 :mod:`dev_swarm.integrations.builtin_mcp.demo_server` 等内置条目复用：
干净 Windows 沙箱里没有 Node/uvx 时，精选目录仍有一条**真实可跑**的 Python 条目。
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Mapping
from typing import Any, Final

__all__ = ["ToolSpec", "serve"]

DEFAULT_PROTOCOL_VERSION: Final[str] = "2024-11-05"

#: ``handler(arguments) -> (text, is_error)``
ToolHandler = Callable[[Mapping[str, Any]], "tuple[str, bool]"]


class ToolSpec:
    """一个工具的注册信息。"""

    __slots__ = ("name", "description", "input_schema", "handler")

    def __init__(
        self,
        name: str,
        description: str,
        input_schema: Mapping[str, Any] | None,
        handler: ToolHandler,
    ) -> None:
        self.name = name
        self.description = description
        self.input_schema = dict(input_schema or {"type": "object", "properties": {}})
        self.handler = handler

    def descriptor(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


def _write(stream: Any, payload: Mapping[str, Any]) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    try:
        stream.write(data)
        stream.flush()
    except (BrokenPipeError, OSError):
        raise SystemExit(0) from None


def _text(text: str, *, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def serve(
    server_name: str,
    version: str,
    tools: list[ToolSpec],
    *,
    stdin: Any = None,
    stdout: Any = None,
) -> int:
    """阻塞读 stdin 直到 EOF；``stdin``/``stdout`` 参数仅用于单测替换。"""
    # 显式使用二进制流，避免 Windows 文本模式把 "\n" 翻成 "\r\n" 破坏协议帧。
    input_stream = stdin if stdin is not None else sys.stdin.buffer
    output_stream = stdout if stdout is not None else sys.stdout.buffer
    registry = {tool.name: tool for tool in tools}
    print(f"[{server_name}] ready pid={os.getpid()}", file=sys.stderr, flush=True)

    def emit(payload: Mapping[str, Any]) -> None:
        _write(output_stream, payload)

    while True:
        line = input_stream.readline()
        if not line:
            return 0
        text = line.decode("utf-8", "replace").strip()
        if not text:
            continue
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            print(f"[{server_name}] bad json: {text[:200]}", file=sys.stderr, flush=True)
            continue
        if not isinstance(message, dict):
            continue
        method = message.get("method")
        request_id = message.get("id")
        params = message.get("params")
        if not isinstance(params, dict):
            params = {}

        if method == "initialize":
            emit(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "protocolVersion": str(
                            params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION
                        ),
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": server_name, "version": version},
                    },
                }
            )
            continue
        if isinstance(method, str) and method.startswith("notifications/"):
            continue
        if method == "ping":
            emit({"jsonrpc": "2.0", "id": request_id, "result": {}})
            continue
        if method == "tools/list":
            emit(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"tools": [tool.descriptor() for tool in tools]},
                }
            )
            continue
        if method == "tools/call":
            name = str(params.get("name") or "")
            arguments = params.get("arguments")
            if not isinstance(arguments, dict):
                arguments = {}
            tool = registry.get(name)
            if tool is None:
                result = _text(f"unknown tool: {name}", is_error=True)
            else:
                try:
                    output, is_error = tool.handler(arguments)
                except Exception as exc:  # noqa: BLE001 - 工具异常必须回给模型而不是崩溃
                    output, is_error = f"{type(exc).__name__}: {exc}", True
                result = _text(output, is_error=is_error)
            emit({"jsonrpc": "2.0", "id": request_id, "result": result})
            continue
        if request_id is not None:
            emit(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            )
