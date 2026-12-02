"""外部服务集成层（ARCHITECTURE §2，层号 1）。

- :mod:`dev_swarm.integrations.web_search`：联网搜索路由（Tavily / Brave / Exa /
  Firecrawl / 零配置 DuckDuckGo Builtin）与正文提取抓取；
- 后续 ``mcp_manager`` / ``curated`` / ``importer`` 也落在本目录。

本层只允许依赖 ``storage`` / ``schemas``（``providers`` 同为第 1 层，脚本门禁
允许同层 import，但本包刻意不直接依赖它以保持 ARCHITECTURE §2.1 的文字契约：
凭据通过 ``has`` / ``get`` 协议注入）。
"""

__all__: list[str] = []
