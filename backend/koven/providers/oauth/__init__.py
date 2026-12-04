"""通用 OAuth 登录引擎（device_code / loopback PKCE / refresh）。

分层：

- :mod:`registry`：provider 数据（client_id / scope / 端点 / 推理 base_url / 刷新提前量）；
- :mod:`flows`：**协议通用**的 HTTP 流程，不出现任何厂商分支；
- :mod:`service`：内存会话、vault 落地、自动建 Provider。

新增一家 provider 只需要在 ``registry.PROVIDER_SPECS`` 加一条 spec；没有官方
端点/文档的一律 ``flow="unsupported"`` 并写清原因（``nous`` 是唯一例外：复用
Hermes 已公开的 client，风险由用户显式确认后自担）。
"""

from __future__ import annotations

from .registry import (
    DEVICE_CODE_GRANT_TYPE,
    MINIMAX_GRANT_TYPE,
    PROVIDER_SPECS,
    SUPPORTED_PROVIDERS,
    ProviderSpec,
    get_spec,
)

__all__ = [
    "DEVICE_CODE_GRANT_TYPE",
    "MINIMAX_GRANT_TYPE",
    "PROVIDER_SPECS",
    "SUPPORTED_PROVIDERS",
    "ProviderSpec",
    "get_spec",
]
