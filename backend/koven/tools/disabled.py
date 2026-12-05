"""``tools.disabled`` 的生效值解析（唯一读取口径，harness / runtime 共用）。

为什么单独一层：黑名单要同时作用于两条工具暴露路径——

* harness 路径：``koven.harness.tools.select_tools`` 决定下发给模型的 schema；
* runtime 路径：``koven.tools.base.ComposedExecutor`` 决定 WorkerLoop 能用哪些工具。

两条路径都必须「看不见 + 调不动」同一个工具，规则只能有一份。本模块属
``tools``（第 3 层），依赖 ``storage.runtime_settings``（第 1 层）读配置，
不 import harness/runtime，避免反向依赖。

未知工具名（拼错、已删除的工具）**不静默接受**：一律忽略并 warning 一次，
否则用户会以为禁用了某个工具，实际模型照常还在调用它。
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any, Final

from ..storage.runtime_settings import disabled_tools as configured_disabled_tools

__all__ = [
    "configured_disabled",
    "effective_disabled",
    "is_disabled",
    "reset_warning_cache",
]

_LOGGER: Final = logging.getLogger("koven.tools.disabled")

#: 已经警告过的 (操作者, 工具名)：同一进程只刷一次，避免每轮对话刷屏。
_WARNED: set[tuple[str, str]] = set()


def reset_warning_cache() -> None:
    """清空「已警告」缓存（测试用，保证每个用例都能看到自己的 warning）。"""

    _WARNED.clear()


def configured_disabled(config: Any = None) -> tuple[str, ...]:
    """``config.yaml`` 里 ``tools.disabled`` 的原始清单（已去空白/去重）。

    ``config`` 为 ``None`` 时读当前数据根的 ``config.yaml``（工具层的默认行为）；
    配置读不了/类型坏了 → 返回空元组（不抛异常，与 runtime_settings 的约定一致）。
    """

    try:
        resolved = config
        if resolved is None:
            from ..storage.runtime_settings import load_runtime_config

            resolved = load_runtime_config()
        return configured_disabled_tools(resolved)
    except Exception as exc:  # noqa: BLE001 - 配置对象损坏不能拖垮工具层
        _LOGGER.warning("tools.disabled unreadable (%s), no tool disabled", exc)
        return ()


def effective_disabled(
    known: Iterable[str],
    config: Any = None,
    *,
    source: str = "tools",
    warn_unknown: bool = True,
) -> tuple[str, ...]:
    """把配置清单收敛成「注册表里真实存在」的禁用集合。

    ``known`` 是当前路径能看到的工具名全集；不在其中的条目按配置错误处理：
    忽略 + ``warning``（``source`` 标明是 harness 还是 runtime 路径，便于定位
    是哪个入口报的）。返回值保持配置里的顺序，便于日志与测试断言。

    ``warn_unknown=False`` 用于**只挂了一部分工具模块**的执行器（例如只读
    verifier 只装 ``builtin_tools``）：那里 ``web_search`` 之类的名字本来就
    不在 ``known`` 里，不是拼错。拼错的统一由持有完整注册表的 harness 路径
    报告，避免同一个错别字在每个子执行器上各刷一条。
    """

    names = configured_disabled(config)
    if not names:
        return ()
    known_set = {str(item) for item in known}
    accepted: list[str] = []
    for name in names:
        if name in known_set:
            accepted.append(name)
            continue
        if not warn_unknown:
            continue
        key = (source, name)
        if key not in _WARNED:
            _WARNED.add(key)
            _LOGGER.warning(
                "tools.disabled → unknown tool %r ignored (%s path); 请检查拼写或工具是否已删除",
                name,
                source,
            )
    return tuple(accepted)


def is_disabled(name: str, disabled: Iterable[str]) -> bool:
    """``name`` 是否在生效禁用集合里（大小写敏感：工具名就是小写下划线）。"""

    return str(name or "").strip() in {str(item) for item in disabled}
