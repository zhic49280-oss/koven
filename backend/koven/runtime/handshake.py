"""进程内握手秘密（Bearer token）的唯一存放点。

P1-01 的 ``server_main`` 从 ``stdin`` 读到 token 后写入这里；``api/auth.py`` 的
中间件只读这里做**常量时间**比对，避免把秘密复制到第二个全局变量。

安全边界（与 01 §4.7 一致）：

- 只存在内存：不写盘、不进环境变量、不出现在 argv；
- 未完成握手时 ``get_handshake_token()`` 返回 ``None``，此时所有受保护请求
  一律拒绝（fail closed），而不是“没有 token 就放行”。

本模块位于 ``runtime`` 层（第 3 层），只依赖 stdlib，可被 ``api``/``server_main``
安全引用，不会引入反向依赖。
"""

from __future__ import annotations

import hmac

_TOKEN: str | None = None


def set_handshake_token(token: str) -> None:
    """记录本次进程的握手 token（只应在 ``server_main`` 握手的单点调用）。"""
    if not token:
        raise ValueError("handshake token must be a non-empty string")
    global _TOKEN
    _TOKEN = token


def get_handshake_token() -> str | None:
    """返回进程内握手 token；未握手时为 ``None``。"""
    return _TOKEN


def clear_handshake_token() -> None:
    """清空 token（测试隔离用；生产进程生命周期内不会调用）。"""
    global _TOKEN
    _TOKEN = None


def token_matches(candidate: str | None) -> bool:
    """常量时间比对候选 Bearer token。

    ``hmac.compare_digest`` 对 ``str`` 只接受 ASCII；这里统一编码为 UTF-8
    ``bytes``，任何非 ASCII 输入都只会判为不匹配，不会抛异常。
    """
    if not candidate:
        return False
    expected = _TOKEN
    if not expected:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))
