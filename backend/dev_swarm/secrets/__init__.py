"""密钥中心：目录、DPAPI 读写、真实连通测试、CLI 登录态只读导入（P6-01）。

本包只做「密钥的事」，与 ``providers``（模型网关/供应商元数据）、
``integrations.web_search``（搜索源）解耦：

- :mod:`dev_swarm.secrets.catalog` —— ``config/secrets_catalog.json`` 的只读加载；
- :mod:`dev_swarm.secrets.service` —— 目录 + 保险库 + 掩码状态；
- :mod:`dev_swarm.secrets.probe`   —— 发真实请求的「测试连接」；
- :mod:`dev_swarm.secrets.cli_import` —— 只读扫描 Codex/Qwen/gh/Hermes 登录态。

**明文永不进响应、日志或项目目录**；保险库实现复用 :mod:`dev_swarm.providers.vault`。
"""

from __future__ import annotations

from .catalog import CatalogEntry, CatalogError, catalog_path, get_entry, load_catalog
from .cli_import import CLI_SOURCES, RISK_NOTE, CliImportError, import_source, scan_sources
from .probe import ProbeOutcome, probe_secret
from .service import SecretService, SecretServiceError

__all__ = [
    "CLI_SOURCES",
    "CatalogEntry",
    "CatalogError",
    "CliImportError",
    "ProbeOutcome",
    "RISK_NOTE",
    "SecretService",
    "SecretServiceError",
    "catalog_path",
    "get_entry",
    "import_source",
    "load_catalog",
    "probe_secret",
    "scan_sources",
]
