"""Harness 统一工具注册表（规格 §4.3 的输入面）。

把现有四个工具模块的 ``SPECS`` 合并成一张 ``name -> ToolBinding`` 表：

- ``spec``：模型可见的声明（description / parameters / write / roles）；
- ``handler``：真正的执行函数 ``handler(ctx, args)``，内部转调模块的
  ``execute(ctx, name, args)``；
- ``activity``：前端精灵动画用的 ``activity_kind``（来自 ``tools/base.py``）。
- ``module``：来源模块名，排错与 capabilities 展示用。

``select_tools(role, mode)`` 负责下发给模型的工具集：模式归属（``ToolSpec.modes``）
+ 角色白名单 + 只读模式 + 静态写权限红线（architect / researcher / security
物理拿不到写工具）。
本模块不导入任何 runtime 循环，只依赖工具层的静态声明。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from koven.roles.registry import WRITE_FORBIDDEN_ROLE_IDS
from koven.tools import builtin_tools, image_tools, memory_tools, swarm_tools, web_tools
from koven.tools.base import ToolContext, ToolSpec
from koven.tools.disabled import effective_disabled

__all__ = [
    "MODULES",
    "MODES",
    "READ_ONLY_MODES",
    "REGISTRY",
    "WRITE_FORBIDDEN_ROLES",
    "ToolBinding",
    "all_specs",
    "disabled_tool_names",
    "get_tool",
    "require_tool",
    "select_tool_names",
    "select_tools",
    "to_openai_schema",
    "tool_definitions",
]

#: 参与合并的工具模块；顺序即注册顺序，重复名会直接抛错而不是后者覆盖前者。
MODULES: tuple[Any, ...] = (builtin_tools, web_tools, image_tools, swarm_tools, memory_tools)

#: 规格 §4.1 的 RunPolicy.mode 全集。
MODES: frozenset[str] = frozenset({"chat", "audit", "collab", "goal", "batch"})

#: 只读模式：``audit`` 只做审计，schema 里不下发任何写工具。
READ_ONLY_MODES: frozenset[str] = frozenset({"audit"})

#: 静态写权限红线（与 ``roles/registry.py`` 同源，禁止在这里另抄一份字符串）。
WRITE_FORBIDDEN_ROLES: frozenset[str] = frozenset(WRITE_FORBIDDEN_ROLE_IDS)


@dataclass(frozen=True, slots=True)
class ToolBinding:
    """注册表里的一条工具绑定。"""

    spec: ToolSpec
    module: str
    handler: Callable[[ToolContext, Mapping[str, Any]], Any]
    write: bool
    roles: tuple[str, ...]
    modes: tuple[str, ...]
    activity: str

    @property
    def name(self) -> str:
        return self.spec.name

    def schema(self) -> dict[str, Any]:
        return self.spec.to_schema()


def _module_name(module: Any) -> str:
    raw = str(getattr(module, "__name__", "") or "")
    return raw.rsplit(".", 1)[-1] if raw else "unknown"


def _handler_for(module: Any, name: str) -> Callable[[ToolContext, Mapping[str, Any]], Any]:
    """把模块级 ``execute(ctx, name, args)`` 收敛成两参数 handler。

    用默认参数固化 ``module`` / ``name``，避免闭包晚绑定；返回值可能是
    ``ToolExecutionResult`` 或 awaitable，由执行器统一 ``await``。
    """

    def handler(ctx: ToolContext, args: Mapping[str, Any], _execute: Any = module.execute, _name: str = name) -> Any:
        return _execute(ctx, _name, dict(args or {}))

    return handler


def _build_registry(modules: tuple[Any, ...]) -> dict[str, ToolBinding]:
    registry: dict[str, ToolBinding] = {}
    for module in modules:
        for spec in getattr(module, "SPECS", ()) or ():
            if spec.name in registry:
                raise ValueError(
                    f"工具名重复注册：{spec.name}（{registry[spec.name].module} 与 {_module_name(module)}）"
                )
            registry[spec.name] = ToolBinding(
                spec=spec,
                module=_module_name(module),
                handler=_handler_for(module, spec.name),
                write=bool(spec.write),
                roles=tuple(spec.roles or ()),
                modes=tuple(spec.modes or ()),
                activity=str(spec.activity_kind),
            )
    return registry


#: 全量注册表：``name -> ToolBinding``（模块导入期构造一次）。
REGISTRY: dict[str, ToolBinding] = _build_registry(MODULES)


def get_tool(name: str) -> ToolBinding | None:
    """按名字取绑定；未注册返回 ``None``（调用方决定是否报错）。"""

    return REGISTRY.get(str(name or "").strip())


def require_tool(name: str) -> ToolBinding:
    """按名字取绑定；未注册抛 ``KeyError``（组合根/测试用）。"""

    binding = get_tool(name)
    if binding is None:
        raise KeyError(f"未注册的工具：{name!r}")
    return binding


def all_specs() -> tuple[ToolSpec, ...]:
    """按注册顺序返回全部 ``ToolSpec``。"""

    return tuple(binding.spec for binding in REGISTRY.values())


def disabled_tool_names() -> tuple[str, ...]:
    """``tools.disabled`` 在 harness 注册表里的生效值（未知名字只 warning 一次）。

    模型可见列表与执行器都从这里取同一份集合，避免「schema 里没有、模型硬调
    却仍能执行」这种假禁用。
    """

    return effective_disabled(REGISTRY.keys(), source="harness")


def _normalize_role(role: str) -> str:
    return str(role or "").strip().lower() or "main"


def select_tools(
    role: str,
    mode: str = "chat",
    *,
    allowed: frozenset[str] | tuple[str, ...] | list[str] | None = None,
    disabled: frozenset[str] | tuple[str, ...] | list[str] | None = None,
) -> tuple[ToolSpec, ...]:
    """返回某角色在某模式下可见的工具声明（保持注册顺序）。

    过滤顺序（任一不满足即剔除）：

    0. ``tools.disabled`` 黑名单（``disabled`` 显式给出时不读配置）；
    1. ``spec.modes`` 非空时，当前 ``mode`` 必须在其中（``chat`` 不下发协作编排
       工具；归属写在 spec 上，选择器不按工具名前缀硬编码）；
    2. ``spec.roles`` 非空时，角色必须在其中（如 ``delete_file`` 只给 frontend/backend）；
    3. 静态写权限红线角色（architect/researcher/security）拿不到 ``write=True`` 的工具；
    4. ``mode='audit'`` 时同样剔除写工具（只读审计）；
    5. ``allowed`` 显式给出时再取交集（RunPolicy.tools 用）。

    ``mode`` 非法直接 ``ValueError``，绝不静默回落为 chat。
    """

    normalized_mode = str(mode or "").strip().lower() or "chat"
    if normalized_mode not in MODES:
        raise ValueError(f"未知 mode：{mode!r}（允许：{sorted(MODES)}）")
    normalized_role = _normalize_role(role)
    allow_set = (
        {str(name).strip() for name in allowed if str(name).strip()}
        if allowed is not None
        else None
    )
    disabled_set = (
        {str(name).strip() for name in disabled if str(name).strip()}
        if disabled is not None
        else set(disabled_tool_names())
    )

    selected: list[ToolSpec] = []
    for binding in REGISTRY.values():
        if binding.name in disabled_set:
            continue
        if binding.modes and normalized_mode not in binding.modes:
            continue
        if binding.roles and normalized_role not in binding.roles:
            continue
        if binding.write and normalized_role in WRITE_FORBIDDEN_ROLES:
            continue
        if binding.write and normalized_mode in READ_ONLY_MODES:
            continue
        if allow_set is not None and binding.name not in allow_set:
            continue
        selected.append(binding.spec)
    return tuple(selected)


def select_tool_names(
    role: str,
    mode: str = "chat",
    *,
    allowed: frozenset[str] | tuple[str, ...] | list[str] | None = None,
    disabled: frozenset[str] | tuple[str, ...] | list[str] | None = None,
) -> tuple[str, ...]:
    """``select_tools`` 的名字视图（给 ``policy.tools`` / 事件用）。"""

    return tuple(
        spec.name for spec in select_tools(role, mode, allowed=allowed, disabled=disabled)
    )


def to_openai_schema(name: str) -> dict[str, Any]:
    """转成 OpenAI ``tools`` 数组条目：``{"type": "function", "function": {...}}``。

    未注册工具抛 ``KeyError``——schema 拼错属于编程错误，不允许静默发空声明。
    """

    binding = require_tool(name)
    return {"type": "function", "function": binding.spec.to_schema()}


def tool_definitions(
    role: str = "main",
    mode: str = "chat",
    *,
    allowed: frozenset[str] | tuple[str, ...] | list[str] | None = None,
    disabled: frozenset[str] | tuple[str, ...] | list[str] | None = None,
) -> tuple[dict[str, Any], ...]:
    """批量转 OpenAI schema（``select_tools`` 的顺序）。"""

    return tuple(
        {"type": "function", "function": spec.to_schema()}
        for spec in select_tools(role, mode, allowed=allowed, disabled=disabled)
    )
