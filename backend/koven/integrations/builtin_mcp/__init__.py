"""内置（零第三方依赖）stdio MCP Server 集合。

* ``demo_server``：精选目录 ``python-mcp`` 条目的连通性自检（echo/add/server_info）；
* ``web_search_server``：P5-03 随包 ``web-search`` 条目（web_search/fetch_url），
  复用 REST ``/api/v1/search`` 的同一套 ``WebSearchRouter``；
* ``browser_server``：``browser-builtin`` 条目（Playwright 异步 API，可选依赖），
  单进程内复用同一个浏览器与 page。

三者都只依赖标准库 + 本仓库代码（``browser_server`` 额外需要可选的 playwright），
保证干净 Windows 上没有 Node/uv 时依旧一键可用。
"""

from __future__ import annotations

__all__ = ["browser_server", "demo_server", "web_search_server"]
