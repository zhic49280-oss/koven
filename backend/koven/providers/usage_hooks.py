"""provider usage 旁路钩子（第 1 层，纯 stdlib）：把「真实用量」广播给上层。

网关（``providers.gateway``）拿得到 provider 回报的 ``prompt_tokens``，但
**不能** import ``core``（分层门禁：第 1 层不得反向依赖第 2 层）。于是这里只放
一个进程内回调注册表：

- :func:`register_usage_sink` —— 上层（``core.token_meter``）注册「落锚点」实现；
- :func:`emit_provider_usage` —— 网关在**成功的**调用结束后广播一次；
- 任何 sink 抛异常都被吞掉：落锚点是旁路，绝不能因为计量失败打断正文流式输出；
- sink 必须是**同步**可调用（返回值忽略），按注册顺序执行；
- payload 只有标量（session_id / provider / model / purpose / run_id /
  prompt_tokens / completion_tokens / cached_tokens），不含 messages 与密钥。

注册表是进程级的：一个进程只有一个阅读者（CLI 或 sidecar），不做会话级隔离。
"""

from __future__ import annotations

import threading
from typing import Any, Callable

__all__ = [
    "clear_usage_sinks",
    "emit_provider_usage",
    "register_usage_sink",
    "usage_sink_count",
]

#: 注册表（按注册顺序调用；进程内单例）。
_SINKS: list[Callable[..., Any]] = []
_LOCK = threading.RLock()


def register_usage_sink(sink: Callable[..., Any]) -> Callable[[], None]:
    """注册一个 usage 回调，返回「注销」函数（重复注销是幂等的空操作）。"""
    if not callable(sink):
        raise TypeError("usage sink 必须可调用")
    with _LOCK:
        _SINKS.append(sink)

    def _unregister() -> None:
        with _LOCK:
            try:
                _SINKS.remove(sink)
            except ValueError:
                return

    return _unregister


def clear_usage_sinks() -> int:
    """清空注册表（测试用），返回被移除的数量。"""
    with _LOCK:
        removed = len(_SINKS)
        _SINKS.clear()
    return removed


def usage_sink_count() -> int:
    with _LOCK:
        return len(_SINKS)


def emit_provider_usage(**payload: Any) -> int:
    """广播一次真实用量，返回**成功**执行的 sink 数。

    sink 抛错只影响它自己：旁路计量失败必须静默，否则会把一次成功的 LLM 调用
    变成失败（或让流式生成器在 ``return`` 前抛异常）。
    """
    with _LOCK:
        sinks = list(_SINKS)
    delivered = 0
    for sink in sinks:
        try:
            sink(**payload)
        except Exception:  # noqa: BLE001 - 旁路失败必须静默
            continue
        delivered += 1
    return delivered
