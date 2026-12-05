"""可裁剪工具清单（``POST /sessions/{id}/prune`` 的唯一事实源）。

裁剪是**破坏性**操作，所以「哪些工具的输出可以裁」不能写死在接口里，也不能靠
记忆猜：这里从真实注册表（``tools.cli_probe.registry()``，由
``builtin_tools`` / ``web_tools`` / ``swarm_tools`` / ``memory_tools`` 的
``SPECS`` 合并而成）推导。

规则：

- **可重放 / 可再取**：``activity_kind`` 为 ``reading``（``read_file`` /
  ``list_dir`` / ``search_code`` / ``git_inspect``）或 ``searching``
  （``web_search`` / ``web_extract``）。这些输出随时可以再调一次拿回来。
- **绝不裁**：``writing``（写文件的结果是副作用，不是可重放输出）、
  ``running_cmd``（``run_command`` 是 DoD/证据来源）、``thinking``
  （``memory`` 与全部 ``koven_*`` 协作工具）。
- **别名**：``web_fetch`` 是 ``web_extract`` 的历史入参别名（见
  ``tools/web_tools.py`` 模块说明），历史日志里可能出现该名字，因此登记到
  :data:`TOOL_ALIASES` 后按 ``web_extract`` 处理。别名只登记**代码里真实存在**
  的别名，不为了「看起来完整」凭空补 ``grep`` / ``search_files``——本仓库的
  检索工具注册名是 ``search_code``，MCP 工具不经过本注册表，因此也不在可裁集合里
  （保守：不认识的工具一律不裁）。
"""

from __future__ import annotations

from functools import lru_cache

from koven.tools.cli_probe import registry

__all__ = [
    "PRUNABLE_ACTIVITY_KINDS",
    "TOOL_ALIASES",
    "canonical_tool_name",
    "prunable_tool_names",
]

#: 输出可重放的活动类别（读 / 搜）。
PRUNABLE_ACTIVITY_KINDS: frozenset[str] = frozenset({"reading", "searching"})

#: 历史别名 → 注册名（只登记代码里真实存在的别名）。
TOOL_ALIASES: dict[str, str] = {"web_fetch": "web_extract"}


def canonical_tool_name(name: str) -> str:
    """把历史别名归一到注册名；未登记的名字原样返回。"""

    raw = str(name or "").strip()
    return TOOL_ALIASES.get(raw, raw)


@lru_cache(maxsize=1)
def prunable_tool_names() -> frozenset[str]:
    """从注册表推导可裁工具名集合（读/搜类，且排除一切写入/命令/协作工具）。

    返回值包含注册名；别名由 :func:`canonical_tool_name` 归一后再比对。
    """

    names = {
        spec.name
        for spec in (entry.spec for entry in registry().values())
        if spec.activity_kind in PRUNABLE_ACTIVITY_KINDS
    }
    return frozenset(names)
