"""工具层的公共契约（05 P3-06 / P3-07 的接缝）。

设计目标：让**文件类工具**与**编排/联网类工具**能由两个独立子任务并行实现，
互不改同一文件，最后由 :class:`ComposedExecutor` 统一装配成
``runtime.interfaces.ToolExecutor``。

约定（两个实现模块都必须遵守）：

1. 每个模块暴露 ``SPECS: tuple[ToolSpec, ...]`` —— 模型可见的工具清单；
2. 每个模块暴露 ``async def execute(ctx: ToolContext, name: str, args: Mapping[str, Any])
   -> ToolExecutionResult`` —— 只处理自己 ``SPECS`` 里的名字；
3. 失败只抛 :class:`ToolError`（带 ``code``），不得让 ``KeyError``/``OSError``
   之类漏到循环层；
4. ``activity_kind`` **只能**从 :data:`TOOL_ACTIVITY` 取，禁止各模块自造字符串
   （前端精灵动画按它切换，拼错就是动画不动）。
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any, ClassVar, Iterable, Mapping, Protocol, Sequence

from koven.runtime.interfaces import ToolExecutionResult
from koven.tools.disabled import effective_disabled

__all__ = [
    "ComposedExecutor",
    "TOOL_ACTIVITY",
    "ToolContext",
    "ToolError",
    "ToolModule",
    "ToolSpec",
    "activity_kind_for",
]

#: 工具名 → ``activity_kind``（与 ``schemas.ACTIVITY_KIND_BY_TOOL`` 同源语义）。
#: 新增工具必须在这里登记，否则 :func:`activity_kind_for` 直接报错。
#: 注意：MCP 工具（如 playwright 的 ``browser_navigate``/``browser_snapshot``）
#: **不经过** :class:`ToolSpec` / :class:`ComposedExecutor`（``runtime`` 里没有
#: MCP 分派路径），因此不在此登记；它们没有走这套映射的 ``activity_kind`` 消费者。
TOOL_ACTIVITY: dict[str, str] = {
    "read_file": "reading",
    "list_dir": "reading",
    "git_inspect": "reading",
    "search_code": "searching",
    "web_search": "searching",
    # 联网抓取工具只有 ``web_extract`` 一个注册名。``web_fetch`` 只在
    # ``tools.web_tools.execute`` 的入参分派里作为历史别名接受，不登记进本表；
    # 历史会话的 tool_result 自带 activity_kind，不依赖这里回查。
    "web_extract": "searching",
    # 生图（Nous 订阅托管 FAL 网关）：没有单独的活动语义，归入 thinking。
    "image_generate": "thinking",
    "write_file": "writing",
    "edit_file": "writing",
    "delete_file": "writing",
    "run_command": "running_cmd",
    # 跨会话记忆：写 MEMORY.md / USER.md（见 tools/memory_tools.py）。
    "memory": "thinking",
    "koven_pin_memory": "thinking",
    "koven_submit_card_result": "thinking",
    # ``koven_delegate``（chat 模式的子代理委派）在此**唯一登记**；任何工具模块
    # 都不得在导入期用 ``setdefault``/赋值往本表补名（导入顺序会决定前端动画）。
    "koven_delegate": "thinking",
    "koven_init_run": "thinking",
    "koven_lock_contract": "thinking",
    "koven_dispatch_wave": "thinking",
    "koven_advance": "thinking",
    "koven_card_update": "thinking",
    "koven_post_message": "thinking",
    "koven_status": "thinking",
}


def activity_kind_for(name: str) -> str:
    """取工具的 ``activity_kind``；未登记即抛错（禁止静默回落 ``idle``）。"""
    try:
        return TOOL_ACTIVITY[name]
    except KeyError as exc:  # pragma: no cover - 编程错误
        raise ToolError(
            "TOOL_ACTIVITY_UNKNOWN",
            f"工具 {name!r} 未在 TOOL_ACTIVITY 登记，前端动画会失配",
            "在 tools/base.py 的 TOOL_ACTIVITY 中补登记后再注册该工具。",
        ) from exc


class ToolError(Exception):
    """工具层的**可预期**失败（越界、只读、超时等），带稳定 ``code``。"""

    def __init__(self, code: str, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def to_result(self, tool_name: str = "") -> ToolExecutionResult:
        return ToolExecutionResult(
            tool_name=tool_name,
            ok=False,
            content=f"[{self.code}] {self.message}" + (f"\n提示：{self.hint}" if self.hint else ""),
            error_code=self.code,
            activity_kind=TOOL_ACTIVITY.get(tool_name, ""),
        )


@dataclass(frozen=True)
class ToolSpec:
    """一个模型可见的工具声明。"""

    name: str
    description: str
    parameters: Mapping[str, Any]
    write: bool = False
    roles: tuple[str, ...] = ()  # 空 = 全部角色可用
    #: 该工具可见的 RunPolicy.mode 集合；空 = 所有模式可见。
    #: 取值与 ``koven.harness.tools.MODES`` 同源，但工具层不反向依赖 harness，
    #: 因此这里只存字符串，由 ``select_tools`` 做匹配。
    modes: tuple[str, ...] = ()
    #: ``True`` 表示运行期动态发现的工具（例如已启用的 MCP Server 工具），
    #: 允许跳过静态 ``TOOL_ACTIVITY`` 强制登记校验，按名称前缀安全归类。
    dynamic: bool = False

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("ToolSpec.name 不能为空")
        if not self.dynamic:
            activity_kind_for(self.name)  # 登记校验，导入期就暴露拼写错误

    @property
    def activity_kind(self) -> str:
        if self.dynamic:
            mapped = TOOL_ACTIVITY.get(self.name)
            if mapped:
                return mapped
            lowered = self.name.lower()
            if lowered.startswith(("browser_", "web_")):
                return "searching"
            return "thinking"
        return activity_kind_for(self.name)

    def to_schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": dict(self.parameters),
        }


@dataclass
class ToolContext:
    """一次工具调用的运行期上下文（由 ``LocalWorkerLoop`` 构造）。"""

    session_id: str
    worktree_path: str
    repo_root: str = ""
    project_id: str = ""
    run_id: str = ""
    card_id: str = ""
    role: str = ""
    #: 本卡声明的写入所有权（相对路径）；``write_file``/``edit_file``/``delete_file``
    #: 在 P3-07 沙箱里必须据此拒绝越权写入。空表示未声明（只读安全默认）。
    ownership: tuple[str, ...] = ()
    #: 已有 ``evidence_records`` 写入器（``run_command`` 用它返回 ``ev-*``）。
    evidence_sink: Any = None
    #: 取消信号（与 ``LocalWorkerLoop`` 共享，工具应转发给子进程）。
    cancel_token: Any = None
    extras: dict[str, Any] = field(default_factory=dict)


class ToolModule(Protocol):
    """一个工具实现模块的形状（``builtin_tools`` / ``swarm_tools`` 都满足）。"""

    SPECS: ClassVar[Sequence[ToolSpec]]

    async def execute(
        self, ctx: ToolContext, name: str, args: Mapping[str, Any]
    ) -> ToolExecutionResult:  # pragma: no cover - 协议
        ...


class ComposedExecutor:
    """把多个工具模块合成一个 ``ToolExecutor``（``LocalWorkerLoop`` 只认这个）。

    ``disabled`` 是 ``tools.disabled`` 的生效集合：给了就按它过滤，不给则读
    ``config.yaml``（``koven.tools.disabled``）。被禁工具既不出现在
    ``specs`` / ``tool_definitions()``，``execute`` 也返回结构化
    ``TOOL_DISABLED``——模型看不到，硬调也调不动。拼错的工具名由持有完整
    注册表的 harness 路径统一 warning（这里只挂部分模块，不能把别的合法
    工具名当错别字）。
    """

    def __init__(
        self,
        modules: Iterable[ToolModule],
        *,
        disabled: Iterable[str] | None = None,
    ) -> None:
        self._modules = tuple(modules)
        self._specs: dict[str, ToolSpec] = {}
        for module in self._modules:
            for spec in module.SPECS:
                if spec.name in self._specs:
                    raise ValueError(f"工具名重复注册：{spec.name}")
                self._specs[spec.name] = spec
        self._disabled: frozenset[str] = frozenset(
            disabled
            if disabled is not None
            else effective_disabled(
                self._specs.keys(), source="runtime", warn_unknown=False
            )
        )

    @property
    def disabled(self) -> frozenset[str]:
        """生效的禁用工具集合（启动日志/诊断用）。"""

        return self._disabled

    @property
    def specs(self) -> tuple[ToolSpec, ...]:
        return tuple(
            spec for name, spec in self._specs.items() if name not in self._disabled
        )

    def tool_definitions(self) -> Sequence[Mapping[str, Any]]:
        return tuple(spec.to_schema() for spec in self.specs)

    def allowed_for(self, role: str) -> tuple[ToolSpec, ...]:
        return tuple(
            spec for spec in self.specs if not spec.roles or role in spec.roles
        )

    async def execute(
        self, ctx: ToolContext, name: str, args: Mapping[str, Any]
    ) -> ToolExecutionResult:
        spec = self._specs.get(name)
        if spec is None:
            return ToolExecutionResult(
                tool_name=name, ok=False,
                content=f"[TOOL_NOT_FOUND] 未注册的工具 {name!r}",
                error_code="TOOL_NOT_FOUND",
            )
        if name in self._disabled:
            return ToolExecutionResult(
                tool_name=name, ok=False,
                content=(
                    f"[TOOL_DISABLED] {name} 已被 tools.disabled 禁用（config.yaml）；"
                    "如需使用请从该列表移除后重启。"
                ),
                error_code="TOOL_DISABLED",
            )
        if spec.roles and ctx.role and ctx.role not in spec.roles:
            return ToolExecutionResult(
                tool_name=name, ok=False,
                content=f"[TOOL_FORBIDDEN] 角色 {ctx.role} 无权使用 {name}",
                error_code="TOOL_FORBIDDEN",
            )
        for module in self._modules:
            if any(s.name == name for s in module.SPECS):
                try:
                    result = module.execute(ctx, name, args)
                    if inspect.isawaitable(result):
                        result = await result
                    return result
                except ToolError as exc:
                    return exc.to_result(name)
        return ToolExecutionResult(  # pragma: no cover - 结构性不可达
            tool_name=name, ok=False,
            content=f"[TOOL_NOT_FOUND] {name} 无实现模块",
            error_code="TOOL_NOT_FOUND",
        )
