"""模型/搜索/MCP 供应商层（第 1 层）：凭据保险库与后续 gateway/adapters。

分层约束（ARCHITECTURE §2.1）：只允许依赖 ``storage`` 与 ``schemas``；
凭据明文只在本层与调用方内存中出现，绝不写进 JSON 配置或日志。
"""

from __future__ import annotations

from .cli_agent import (
    CLI_ALIASES,
    CLI_IDS,
    CLI_SPECS,
    CliAgent,
    CliSpec,
    CliStatus,
    CliTurnResult,
    scan_cli,
    scan_clis,
)
from .vault import (
    CRYPTPROTECT_UI_FORBIDDEN,
    SECRETS_FILENAME,
    DpapiVault,
    InvalidCredentialRef,
    MemoryVault,
    SecretVault,
    VaultDecryptError,
    VaultError,
    VaultUnsupportedError,
    create_default_vault,
    mask_secret,
    validate_ref,
)

__all__ = [
    "SecretVault",
    "DpapiVault",
    "MemoryVault",
    "create_default_vault",
    "mask_secret",
    "validate_ref",
    "VaultError",
    "VaultUnsupportedError",
    "VaultDecryptError",
    "InvalidCredentialRef",
    "CRYPTPROTECT_UI_FORBIDDEN",
    "SECRETS_FILENAME",
    #: B-D8a：本机 CLI 单轮推理后端（无工具；``native_search`` 恒 False）
    "CLI_ALIASES",
    "CLI_IDS",
    "CLI_SPECS",
    "CliAgent",
    "CliSpec",
    "CliStatus",
    "CliTurnResult",
    "scan_cli",
    "scan_clis",
]
