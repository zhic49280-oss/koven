"""core 层的依赖倒置接口（Protocol）——只声明「需要外部提供什么」，不含任何实现。

分层铁律（docs/ARCHITECTURE.md §2）：`core` / `roles` 不得 import `api` / `runtime` / `tools`。
因此凡是过去依赖外部宿主插件运行时隐式提供的枚举与预算，这里一律改成入参接口，
由上层（`runtime/tool_sandbox.py`、`runtime/worker_loop.py`）实现并注入：

- :class:`ToolsetProvider`：角色可用能力组（toolset）枚举。取代旧插件读宿主
  `enabled_toolsets` + 复合 bundle 展开的隐式行为，core 不再持有任何宿主词典。
- :class:`SkillSource`：私有角色技能正文来源。默认实现读 `roles/role_skills/`，
  可替换为打包资源或数据库，便于测试与后续「精选技能包」安装。
- :class:`ContextBudget`：按角色返回 worker 上下文字符上限。未注入时退回
  :data:`dev_swarm.core.skill_loader.DEFAULT_MAX_CHARS`。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

__all__ = ["ContextBudget", "SkillSource", "ToolsetProvider"]


@runtime_checkable
class ToolsetProvider(Protocol):
    """为指定角色提供当前运行时可用的能力组枚举（由 runtime/tool_sandbox.py 实现）。"""

    def available_toolsets(self, role_id: str) -> tuple[str, ...]:
        """返回 *role_id* 可用的能力组名称；返回空表示无任何可用能力组。"""
        ...


@runtime_checkable
class SkillSource(Protocol):
    """按相对路径（如 ``backend/tdd.md``）读取私有角色技能正文。"""

    def read_text(self, rel_path: str) -> str:
        """返回技能正文；不存在时返回空串，不得抛 ``FileNotFoundError``。"""
        ...


@runtime_checkable
class ContextBudget(Protocol):
    """按角色返回 worker 上下文字符上限（<=0 视为未配置，回退默认值）。"""

    def max_chars(self, role_id: str) -> int:
        ...
