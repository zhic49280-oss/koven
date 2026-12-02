"""精选目录内置条目 ``python-mcp`` 背后的真实 stdio Server（纯标准库）。

干净 Windows 沙箱没有 Node/uvx 时，这条条目依然能一键安装并列出工具；它同时也是
[`tests/fixtures/echo_mcp_server.py`] 之外的第二条真实协议实现（供一键安装端到端实测）。

运行：``python -m dev_swarm.integrations.builtin_mcp.demo_server``
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ._stdio import ToolSpec, serve

__all__ = ["build_tools", "main"]

VERSION = "0.1.0"


def _echo(arguments: Mapping[str, Any]) -> tuple[str, bool]:
    return f"echo: {arguments.get('text', '')}", False


def _add(arguments: Mapping[str, Any]) -> tuple[str, bool]:
    try:
        total = float(arguments.get("a", 0)) + float(arguments.get("b", 0))
    except (TypeError, ValueError):
        return "a/b must be numbers", True
    return f"sum: {int(total) if total.is_integer() else total}", False


def _server_info(_arguments: Mapping[str, Any]) -> tuple[str, bool]:
    return "dev-swarm builtin python-mcp (stdio, zero-dependency)", False


def build_tools() -> list[ToolSpec]:
    """返回内置工具集（每次调用新建，避免测试间共享状态）。"""
    return [
        ToolSpec(
            "echo",
            "Echo text back (smoke-test the transport)",
            {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
            _echo,
        ),
        ToolSpec(
            "add",
            "Add two numbers",
            {
                "type": "object",
                "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
                "required": ["a", "b"],
            },
            _add,
        ),
        ToolSpec(
            "server_info",
            "Describe this builtin MCP server",
            {"type": "object", "properties": {}},
            _server_info,
        ),
    ]


def main() -> int:
    return serve("dev-swarm-python-mcp", VERSION, build_tools())


if __name__ == "__main__":
    raise SystemExit(main())
