"""``koven tools test`` 的后端：直接跑工具注册表，不经过模型。

为什么单独成模块：

- ``tools test`` 是「功能真的能用」的最短证据路径（impl-spec §8），CLI 只负责
  参数解析与输出，装配/分发逻辑放这里，``cli.py`` 不被工具实现细节污染；
- 工具注册表分散在 ``builtin_tools`` / ``web_tools`` / ``swarm_tools`` /
  ``memory_tools`` 四个模块，
  每个模块只对 ``SPECS`` 里的名字负责，所以这里做一次合并 + 重名检测；
- **绝不走** ``LLMGateway``：没有 provider / 没有模型 Key 也必须能验工具本身。

安全边界：``ToolContext`` 以当前工作目录作沙箱根，不注入 ``db`` /
``orchestrator``，因此编排类工具会如实返回 ``ORCHESTRATOR_UNAVAILABLE`` 之类的
结构化错误，而不是替用户打开数据库或写状态。
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any, Mapping

from dev_swarm.runtime.interfaces import ToolExecutionResult
from dev_swarm.tools import builtin_tools, memory_tools, swarm_tools, web_tools
from dev_swarm.tools.base import ToolContext, ToolError, ToolSpec

__all__ = [
    "MODULES",
    "ToolRegistration",
    "available_tools",
    "build_args",
    "build_context",
    "registry",
    "run_tool",
]

#: 装配顺序与 API 组合根的前三个模块保持一致；``memory_tools`` 追加在末尾
#: （worker 的 ``ComposedExecutor`` 尚未挂它，chat/harness 走本注册表）。
MODULES = (builtin_tools, web_tools, swarm_tools, memory_tools)


@dataclass(frozen=True)
class ToolRegistration:
    """一个工具名对应的声明与实现模块。"""

    spec: ToolSpec
    module: Any


def registry() -> dict[str, ToolRegistration]:
    """合并三个模块的 ``SPECS``；重名直接报错（不允许后者静默覆盖）。"""

    found: dict[str, ToolRegistration] = {}
    for module in MODULES:
        for spec in module.SPECS:
            if spec.name in found:
                raise ValueError(f"工具名重复注册：{spec.name}")
            found[spec.name] = ToolRegistration(spec=spec, module=module)
    return found


def available_tools() -> list[str]:
    """已注册工具名（排序后用于 ``--help`` 之外的错误提示）。"""

    return sorted(registry())


def build_args(*, query: str = "", url: str = "") -> dict[str, Any]:
    """把 CLI 选项折成工具参数；空串不写入，交给工具自己判必填。"""

    args: dict[str, Any] = {}
    if query:
        args["query"] = query
    if url:
        args["url"] = url
    return args


def build_context(worktree: str, *, role: str = "", session_id: str = "cli-tools-test") -> ToolContext:
    """构造最小可用的 ``ToolContext``：工作目录即沙箱根，不挂 db/orchestrator。"""

    return ToolContext(
        session_id=session_id,
        worktree_path=str(worktree),
        repo_root=str(worktree),
        role=role,
    )


async def run_tool(
    name: str,
    args: Mapping[str, Any],
    *,
    worktree: str,
    role: str = "",
) -> ToolExecutionResult:
    """按注册表执行一次工具；任何异常都折成结构化结果，不抛给 CLI。"""

    entry = registry().get(name)
    if entry is None:
        return ToolExecutionResult(
            tool_name=name,
            ok=False,
            content=f"[TOOL_NOT_FOUND] 未注册的工具 {name!r}",
            error_code="TOOL_NOT_FOUND",
        )
    try:
        result = entry.module.execute(build_context(worktree, role=role), name, args)
        if inspect.isawaitable(result):
            result = await result
    except ToolError as exc:
        return exc.to_result(name)
    except Exception as exc:  # noqa: BLE001 - 工具层本该兜底；这里兜住 CLI 的最后一层
        return ToolExecutionResult(
            tool_name=name,
            ok=False,
            content=f"[CLI_TOOL_CRASH] {type(exc).__name__}: {exc}",
            error_code="CLI_TOOL_CRASH",
        )
    return result
