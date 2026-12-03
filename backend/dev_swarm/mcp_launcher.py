"""内置 MCP 的 ``--mcp <id>`` 启动器。

冻结后 ``sys.executable`` 是 sidecar.exe，PyInstaller 不支持 ``-m module``，
所以内置 MCP Server 用同一个 exe 加子命令启动；开发环境走同一条代码路径，
保证「打包前后行为一致」。
"""

from __future__ import annotations

import importlib
import sys

__all__ = ["BUILTIN_SERVERS", "main"]

BUILTIN_SERVERS: dict[str, str] = {
    "python-mcp": "dev_swarm.integrations.builtin_mcp.demo_server",
    "web-search": "dev_swarm.integrations.builtin_mcp.web_search_server",
    "browser-builtin": "dev_swarm.integrations.builtin_mcp.browser_server",
}


def main(argv: list[str]) -> int:
    if not argv:
        names = ", ".join(sorted(BUILTIN_SERVERS))
        print(f"用法: --mcp <id>（可选: {names}）", file=sys.stderr)
        return 2
    server_id = argv[0]
    module_name = BUILTIN_SERVERS.get(server_id)
    if module_name is None:
        print(f"未知的内置 MCP：{server_id}（可选: {', '.join(sorted(BUILTIN_SERVERS))}）", file=sys.stderr)
        return 2
    module = importlib.import_module(module_name)
    return int(module.main())
