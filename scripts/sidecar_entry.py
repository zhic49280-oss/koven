"""PyInstaller 冻结入口（P5-03）：把 ``dev_swarm.server_main`` 打成独立 sidecar。

为什么需要这个 10 行入口，而不是直接对 ``server_main.py`` 跑 PyInstaller：

* **包上下文**：``server_main.py`` 里全是 ``from dev_swarm.api.app import create_app``
  这类绝对导入；只有以 ``-m dev_swarm.server_main`` 运行时 ``dev_swarm`` 才在
  ``sys.path`` 上。PyInstaller 以「脚本」方式分析时不会自动把 ``backend/`` 加进去，
  入口脚本本身 ``import dev_swarm`` 才能让静态分析把整个包收进来。
* **单一职责**：真实启动逻辑（stdin 握手、Job Object、端口绑定）100% 复用
  ``server_main.main()``，本文件不复制任何业务逻辑，避免产物与源码行为漂移。

构建：``python scripts/build_runtime.py``（内部会用 ``--paths backend`` 调用）。
"""

from __future__ import annotations

import sys

if __name__ == "__main__":
    # 内置 MCP：`sidecar.exe --mcp <id>` 与其他内置 server 共用同一份冻结产物，
    # 这样打包后不再需要用户机器上存在 Python。
    if len(sys.argv) > 1 and sys.argv[1] == "--mcp":
        from dev_swarm.mcp_launcher import main as mcp_main

        raise SystemExit(mcp_main(sys.argv[2:]))

    # 同一个二进制兼作 CLI：`koven status/doctor/config/skills/serve/run` 走 cli，
    # 其余（无参数或内部参数）仍进 server_main（stdin 握手 / 网关模式）。
    CLI_COMMANDS = {"run", "status", "doctor", "config", "skills", "serve"}
    if len(sys.argv) > 1 and sys.argv[1] in CLI_COMMANDS:
        from dev_swarm.cli import main as cli_main

        raise SystemExit(cli_main(sys.argv[1:]))

    from dev_swarm.server_main import main

    raise SystemExit(main(sys.argv))
