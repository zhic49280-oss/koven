"""工具层入口（05 P3-06）。

实现模块各自暴露 ``SPECS`` 与 ``execute(ctx, name, args)``，由
:class:`dev_swarm.tools.base.ComposedExecutor` 统一装配。
"""

from dev_swarm.tools.base import (
    TOOL_ACTIVITY,
    ComposedExecutor,
    ToolContext,
    ToolError,
    ToolSpec,
    activity_kind_for,
)

__all__ = [
    "TOOL_ACTIVITY",
    "ComposedExecutor",
    "ToolContext",
    "ToolError",
    "ToolSpec",
    "activity_kind_for",
]
