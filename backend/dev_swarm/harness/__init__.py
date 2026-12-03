"""Agent harness 基础包（P1 内核）。

本包只放「与具体运行时解耦」的循环内核：数据结构、工具注册表、执行器与守卫。
**不导入** ``runtime.controller_loop`` / ``runtime.worker_loop``，依赖一律用
Protocol 或回调注入，避免形成循环依赖；下一批 ``harness/loop.py`` 可以直接
复用这些接口组装主循环。
"""

from dev_swarm.harness.executor import ToolExecutor
from dev_swarm.harness.guardrails import Guardrails
from dev_swarm.harness.types import (
    EventSink,
    NullEvents,
    RunPolicy,
    ToolCall,
    ToolOutcome,
    Turn,
)

__all__ = [
    "EventSink",
    "Guardrails",
    "NullEvents",
    "RunPolicy",
    "ToolCall",
    "ToolExecutor",
    "ToolOutcome",
    "Turn",
]
