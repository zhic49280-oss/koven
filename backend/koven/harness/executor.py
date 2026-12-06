"""工具执行器（规格 §4.3）。

职责边界：

- **只读并行、写串行**：只读工具用 ``asyncio.Semaphore`` 控制并发（默认 4），
  写工具按模型给出的顺序逐个执行，避免同文件互相覆盖；
- **单次超时 120s**；输出体积防爆**只在这一处收口**：
  单条默认 100,000 字符、单轮合计 200,000 字符，按模型窗口的 15% / 30%
  （4 字符/token）缩放并设 8,000 / 16,000 下限；超限不硬截断，全文落
  ``<home>/cache/spillover/<sha1>.txt``，回填头尾预览 + ``read_file`` 续读提示；
  ``read_file`` 自身豁免（避免「落盘→读→落盘」死循环）；
- **异常一律结构化**：``dispatch`` 抛任何异常都转成 ``ToolOutcome(ok=False)``，
  绝不让循环层崩；
- **依赖注入**：``dispatch=`` 可整体替换执行函数（测试/沙箱），默认走
  ``harness.tools.REGISTRY``；``events=`` 接受任意符合 ``EventSink`` 的对象。

本模块不导入 ``runtime.controller_loop`` / ``runtime.worker_loop``，也不依赖
具体 provider；``ToolExecutionResult`` 只作为工具层的既有数据契约复用。
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol

import koven.harness.tools as tool_registry
from koven.core.guard_errors import GuardBlocked
from koven.core.tool_guard import EXEC_TOOLS, WRITE_PATH_TOOLS, ToolGuard
from koven.harness.types import EventSink, RunPolicy, ToolCall, ToolOutcome
from koven.runtime.interfaces import ToolExecutionResult
from koven.storage import model_catalog
from koven.storage.paths import AppPaths, default_home
from koven.tools.base import ToolContext, ToolError

__all__ = [
    "DEFAULT_MAX_CHARS",
    "DEFAULT_MAX_PARALLEL",
    "DEFAULT_PREVIEW_CHARS",
    "DEFAULT_TIMEOUT_S",
    "DEFAULT_TURN_BUDGET_CHARS",
    "SPILLOVER_DIRNAME",
    "ToolBudget",
    "ToolDispatch",
    "ToolExecutor",
]

#: 单个工具调用的默认超时（规格 §4.3）。
DEFAULT_TIMEOUT_S = 120.0

#: 单条工具结果回填给模型的默认字符预算（超出落盘）。
DEFAULT_MAX_CHARS = 100_000

#: 单轮全部工具结果合计的默认字符预算（超出时从最大的开始落盘）。
DEFAULT_TURN_BUDGET_CHARS = 200_000

#: 落盘后回填的头+尾预览总字符数（各一半）。
DEFAULT_PREVIEW_CHARS = 1_500

#: 只读工具默认并发度。
DEFAULT_MAX_PARALLEL = 4

#: 落盘文件名：``<home>/cache/spillover/<sha1>.txt``。
SPILLOVER_DIRNAME = "spillover"

#: 估算字符/token（与 ``core.token_meter`` 的 ASCII 定价一致：4 chars ≈ 1 token）。
_CHARS_PER_TOKEN = 4
#: 单条 / 单轮可占用模型窗口的比例（system prompt、历史与回复还要抢空间）。
_PER_RESULT_WINDOW_FRACTION = 0.15
_PER_TURN_WINDOW_FRACTION = 0.30
#: 下限：再小的模型也要留一段能用的结果，而不是 0 字符预算。
_MIN_RESULT_SIZE_CHARS = 8_000
_MIN_TURN_BUDGET_CHARS = 16_000

#: 落盘机制豁免的工具：``read_file`` 会读回落盘文件，若再落盘就死循环。
_SPILLOVER_EXEMPT_TOOLS = frozenset({"read_file"})

#: 窗口来源标记（与 ``core.session_usage`` 同语义；本模块只读目录，不编默认值）。
WINDOW_SOURCE_CATALOG = "model_catalog"
WINDOW_SOURCE_EXPLICIT = "explicit"
WINDOW_SOURCE_UNAVAILABLE = "unavailable"


def _positive_int(value: Any) -> int:
    """把目录里的窗口值收敛成正整数；坏值/``None`` → 0（不补默认值）。"""

    if value is None or isinstance(value, bool):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


@dataclass(frozen=True)
class ToolBudget:
    """一次 Run 生效的字符预算（单条 / 单轮 / 窗口来源）。"""

    per_result: int
    per_turn: int
    window: int = 0
    window_source: str = WINDOW_SOURCE_UNAVAILABLE


class ToolDispatch(Protocol):
    """一次工具调用的执行函数（测试注入点）。

    返回 :class:`ToolExecutionResult` 或 awaitable；异常由执行器统一兜底。
    """

    def __call__(
        self, call: ToolCall, *, session_id: str, policy: RunPolicy
    ) -> Any: ...


def _blocked(call: ToolCall, code: str, reason: str, hint: str = "", **meta: Any) -> ToolOutcome:
    content = f"[{code}] {reason}" + (f"\n提示：{hint}" if hint else "")
    return ToolOutcome(
        call=call,
        ok=False,
        content=content,
        error_code=code,
        meta={"blocked": True, **meta},
    )


class ToolExecutor:
    """harness 的工具执行器（``run_all`` 是唯一入口）。"""

    def __init__(
        self,
        *,
        dispatch: ToolDispatch | None = None,
        registry: Mapping[str, tool_registry.ToolBinding] | None = None,
        events: EventSink | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        max_parallel: int = DEFAULT_MAX_PARALLEL,
        max_chars: int = DEFAULT_MAX_CHARS,
        turn_budget: int | None = None,
        preview_chars: int = DEFAULT_PREVIEW_CHARS,
        context_window: int | None = None,
        cache_dir: str | os.PathLike[str] | None = None,
        spillover_dir: str | os.PathLike[str] | None = None,
        worktree_path: str = "",
        context_extras: Mapping[str, Any] | None = None,
        disabled: frozenset[str] | tuple[str, ...] | list[str] | None = None,
        approval_gate: Any = None,
    ) -> None:
        if float(timeout_s) <= 0:
            raise ValueError("timeout_s 必须 > 0")
        if int(max_parallel) < 1:
            raise ValueError("max_parallel 必须 >= 1")
        if int(max_chars) < 0:
            raise ValueError("max_chars 不能为负（0 表示不启用落盘/截断）")
        if turn_budget is not None and int(turn_budget) < 0:
            raise ValueError("turn_budget 不能为负")
        if int(preview_chars) < 0:
            raise ValueError("preview_chars 不能为负")
        if context_window is not None and int(context_window) < 0:
            raise ValueError("context_window 不能为负")
        self._dispatch_impl = dispatch
        self._registry: Mapping[str, tool_registry.ToolBinding] = (
            registry if registry is not None else tool_registry.REGISTRY
        )
        # ``tools.disabled``：schema 层已经不展示，这里再兜一层执行面——模型
        # 硬调被禁工具时返回结构化 ``TOOL_DISABLED``，而不是照常执行。
        self._disabled: frozenset[str] = frozenset(
            disabled
            if disabled is not None
            else tool_registry.disabled_tool_names()
        )
        self._events = events
        self.timeout_s = float(timeout_s)
        self.max_parallel = int(max_parallel)
        self.max_chars = int(max_chars)
        #: ``None`` = 按窗口缩放；显式给值 = 固定上限（不再缩放）。
        self.turn_budget = None if turn_budget is None else int(turn_budget)
        self.preview_chars = int(preview_chars)
        self._context_window = int(context_window or 0)
        self._cache_dir = (
            Path(cache_dir) if cache_dir is not None else None
        )
        self._spillover_dir = (
            Path(spillover_dir) if spillover_dir is not None else None
        )
        self._worktree_path = str(worktree_path or "")
        self._context_extras = dict(context_extras or {})
        #: v15 命令审批闸门（chat/harness 路径）；``None`` = 不审批直执行。
        self._approval_gate = approval_gate

    def extra_tool_schemas(self, policy: RunPolicy) -> list[dict[str, Any]]:
        """返回挂在本执行器上、但不在静态 ``tool_registry.REGISTRY`` 中的动态工具 schema（如 MCP）。"""
        if self._registry is tool_registry.REGISTRY:
            return []
        read_only = policy.mode in tool_registry.READ_ONLY_MODES
        allowed = set(policy.tools) if policy.tools else None
        schemas: list[dict[str, Any]] = []
        for name, binding in self._registry.items():
            if name in tool_registry.REGISTRY or name in self._disabled:
                continue
            if allowed is not None and name not in allowed:
                continue
            if read_only and binding.write:
                continue
            schema = binding.schema()
            schemas.append(
                {
                    "type": "function",
                    "function": {
                        "name": schema["name"],
                        "description": schema["description"],
                        "parameters": schema["parameters"],
                    },
                }
            )
        return schemas

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------
    async def run_all(
        self,
        session_id: str,
        calls: list[ToolCall] | tuple[ToolCall, ...],
        policy: RunPolicy,
        events: EventSink | None = None,
        guard: Any = None,
    ) -> list[dict[str, Any]]:
        """执行一轮全部工具调用，返回 ``role=tool`` 消息（与 ``calls`` 同序）。

        ``guard`` 只需提供同步 ``pre_call(call) -> Mapping|None``；按调用顺序
        串行判定，保证重复调用守卫的结果稳定。
        """

        sink = events if events is not None else self._events
        call_list = list(calls or ())
        outcomes: list[ToolOutcome | None] = [None] * len(call_list)
        runnable: list[tuple[int, ToolCall, bool]] = []

        # 四道防线（路径围禁 / ownership / Write-Before-Fresh-Read）在每次执行前
        # 强制生效；worktree 根冻结在构造参数，调用方无法用 args 改执行面。
        tool_guard = self._tool_guard(session_id, policy)
        targets: dict[int, tuple[str, Path | None]] = {}

        for index, call in enumerate(call_list):
            blocked, rel, target = self._prepare(call, policy, tool_guard)
            targets[index] = (rel, target)
            if blocked is None and guard is not None:
                blocked = self._guard_pre_call(guard, call)
            outcomes[index] = blocked
            if blocked is None:
                binding = self._registry.get(call.name)
                runnable.append((index, call, bool(binding.write) if binding else False))

        # 只读并行（保持顺序无关），写工具严格串行且保序。
        read_jobs = [item for item in runnable if not item[2]]
        write_jobs = [item for item in runnable if item[2]]

        semaphore = asyncio.Semaphore(self.max_parallel)

        async def _run_read(index: int, call: ToolCall) -> tuple[int, ToolOutcome]:
            async with semaphore:
                rel, target = targets[index]
                return index, await self._one(
                    call, session_id, policy, sink, guard, tool_guard, rel, target
                )

        if read_jobs:
            results = await asyncio.gather(
                *(_run_read(index, call) for index, call, _ in read_jobs)
            )
            for index, outcome in results:
                outcomes[index] = outcome

        for index, call, _ in write_jobs:
            rel, target = targets[index]
            outcomes[index] = await self._one(
                call, session_id, policy, sink, guard, tool_guard, rel, target
            )

        # 体积防爆在**收口处一次性完成**：先逐条（单条上限 / read_file 豁免），
        # 再整轮（从最大的未落盘结果开始），最后才发 tool.result——前端与
        # 模型看到的是同一份已收口文本。
        budget = self.resolve_budget(policy)
        for index, outcome in enumerate(outcomes):
            if outcome is not None:
                outcomes[index] = self._finalize_outcome(call_list[index], outcome, budget)
        if budget.per_turn > 0:
            self._enforce_turn_budget(
                [outcome for outcome in outcomes if outcome is not None], budget
            )

        for index, outcome in enumerate(outcomes):
            if outcome is not None:
                await self._emit(sink, "tool_result", session_id, outcome)

        return [
            outcome.as_message()
            for outcome in outcomes
            if outcome is not None  # 结构上不会为 None，防御性过滤
        ]

    # ------------------------------------------------------------------
    # 四道防线（core.tool_guard 唯一实现，与 runtime.tool_sandbox 共用）
    # ------------------------------------------------------------------
    def _tool_guard(self, session_id: str, policy: RunPolicy) -> ToolGuard:
        """按本次 Run 的策略构造门面；根目录只认构造期 ``worktree_path``。"""

        db = self._context_extras.get("db")
        run_id = str(self._context_extras.get("run_id") or "")
        return ToolGuard(
            self._worktree_path or os.getcwd(),
            ownership=policy.ownership,
            db=db,
            session_id=session_id,
            run_id=run_id,
        )

    # ------------------------------------------------------------------
    # 调用前校验（权限 / 存在性 / 参数）
    # ------------------------------------------------------------------
    def _prepare(
        self,
        call: ToolCall,
        policy: RunPolicy,
        tool_guard: ToolGuard,
    ) -> tuple[ToolOutcome | None, str, Path | None]:
        """策略校验 + 四道防线；返回 ``(blocked_or_None, rel, target)``。"""

        blocked = self._check_policy(call, policy)
        if blocked is not None:
            return blocked, "", None
        try:
            rel, target = tool_guard.check_target(call.name, call.args)
        except GuardBlocked as exc:
            return _blocked(call, exc.code, exc.message, exc.hint), "", None
        return None, rel, target

    def _check_policy(self, call: ToolCall, policy: RunPolicy) -> ToolOutcome | None:
        binding = self._registry.get(call.name)
        if binding is None:
            return _blocked(call, "TOOL_NOT_FOUND", f"未注册的工具 {call.name!r}")

        if binding.roles and policy.role not in binding.roles:
            return _blocked(
                call,
                "TOOL_FORBIDDEN",
                f"角色 {policy.role} 无权使用 {call.name}（仅限 {', '.join(binding.roles)}）",
            )

        if binding.write and policy.role in tool_registry.WRITE_FORBIDDEN_ROLES:
            return _blocked(
                call,
                "WRITE_FORBIDDEN",
                f"角色 {policy.role} 是只读角色，禁止调用写/执行工具 {call.name}",
            )

        if binding.write and not policy.allow_writes:
            return _blocked(
                call,
                "WRITE_FORBIDDEN",
                f"当前策略 allow_writes=False，禁止调用 {call.name}",
            )

        if binding.write and policy.mode in tool_registry.READ_ONLY_MODES:
            return _blocked(
                call,
                "WRITE_FORBIDDEN",
                f"{policy.mode} 模式为只读，禁止调用 {call.name}",
            )

        if not policy.allows_tool(call.name):
            return _blocked(
                call, "TOOL_FORBIDDEN", f"本次 Run 的工具白名单不含 {call.name}"
            )

        # 参数校验：必填缺失 / 未声明参数（schema 标了 additionalProperties=false）。
        parameters = binding.spec.parameters or {}
        required = parameters.get("required") or ()
        missing = [str(key) for key in required if key not in call.args]
        if missing:
            return _blocked(
                call,
                "INVALID_ARGUMENT",
                f"{call.name} 缺少必填参数：{', '.join(missing)}",
            )
        if parameters.get("additionalProperties") is False:
            declared = set((parameters.get("properties") or {}).keys())
            unexpected = sorted(set(call.args) - declared)
            if unexpected:
                return _blocked(
                    call,
                    "INVALID_ARGUMENT",
                    f"{call.name} 不接受参数：{', '.join(unexpected)}",
                )
        return None

    async def _approval_block(
        self, call: ToolCall, session_id: str, policy: RunPolicy
    ) -> ToolOutcome | None:
        """v15：需要审批就在执行前挂起；拒绝/超时/闸门故障都返回结构化失败。"""

        gate = self._approval_gate
        if gate is None:
            return None
        requires = getattr(gate, "requires", None)
        if not callable(requires) or not requires(call.name):
            return None
        extras = self._context_extras
        command = str(dict(call.args).get("command") or "").strip()
        reason = f"{call.name}: {command[:300]}" if command else f"{call.name} 需要审批后执行"
        try:
            outcome = await gate.request(
                session_id=session_id,
                tool_name=call.name,
                args=dict(call.args),
                run_id=str(extras.get("run_id") or ""),
                card_id=str(extras.get("card_id") or ""),
                worker_id=str(extras.get("worker_id") or ""),
                role=str(getattr(policy, "role", "") or ""),
                reason=reason,
            )
        except Exception as exc:  # noqa: BLE001 - 闸门故障 fail closed
            return ToolOutcome(
                call=call,
                ok=False,
                content=(
                    "[APPROVAL_UNAVAILABLE] 审批闸门异常，未获批准的命令不会执行："
                    f"{type(exc).__name__}: {exc}"
                ),
                error_code="APPROVAL_UNAVAILABLE",
                meta={"blocked": True},
            )
        if bool(getattr(outcome, "allowed", False)):
            return None
        code = str(getattr(outcome, "error_code", "") or "APPROVAL_DENIED")
        return ToolOutcome(
            call=call,
            ok=False,
            content=str(getattr(outcome, "message", "") or "工具调用未获批准"),
            error_code=code,
            meta={
                "blocked": True,
                "approval_id": str(getattr(outcome, "approval_id", "") or ""),
            },
        )

    @staticmethod
    def _guard_pre_call(guard: Any, call: ToolCall) -> ToolOutcome | None:
        """守卫异常也不能拖垮循环：异常按 ``GUARDRAIL_ERROR`` 拒绝本次调用。"""

        pre_call = getattr(guard, "pre_call", None)
        if not callable(pre_call):
            return None
        try:
            verdict = pre_call(call)
        except Exception as exc:  # noqa: BLE001 - 守卫自身故障
            return _blocked(
                call,
                "GUARDRAIL_ERROR",
                f"守卫判定异常：{type(exc).__name__}: {exc}",
            )
        if verdict is None:
            return None
        if not isinstance(verdict, Mapping):
            return _blocked(call, "GUARDRAIL_BLOCKED", str(verdict))
        code = str(verdict.get("code") or "GUARDRAIL_BLOCKED")
        reason = str(verdict.get("reason") or "被循环守卫拒绝")
        meta = {key: value for key, value in verdict.items() if key not in {"code", "reason"}}
        return _blocked(call, code, reason, **meta)

    # ------------------------------------------------------------------
    # 单次执行
    # ------------------------------------------------------------------
    async def _one(
        self,
        call: ToolCall,
        session_id: str,
        policy: RunPolicy,
        sink: EventSink | None,
        guard: Any,  # noqa: ARG002 - 预留给未来的执行后守卫
        tool_guard: ToolGuard,
        rel: str,
        target: Path | None,
    ) -> ToolOutcome:
        await self._emit(sink, "tool_start", session_id, call)
        # v15：命令审批在执行前挂起；拒绝/超时直接作为结构化失败返回。
        approval = await self._approval_block(call, session_id, policy)
        if approval is not None:
            return approval
        # 防线 4：执行类工具在执行前后各拍一次快照（只信真实文件系统）。
        before = tool_guard.snapshot() if call.name in EXEC_TOOLS else None
        started = time.perf_counter()
        try:
            result = await asyncio.wait_for(
                self._invoke_dispatch(
                    call, session_id=session_id, policy=policy, tool_guard=tool_guard
                ),
                timeout=self.timeout_s,
            )
        except asyncio.TimeoutError:
            outcome = ToolOutcome(
                call=call,
                ok=False,
                content=f"[TIMEOUT] {call.name} 超过 {self.timeout_s:g}s",
                error_code="TIMEOUT",
                meta={"timeout_s": self.timeout_s},
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 工具异常必须结构化
            outcome = ToolOutcome(
                call=call,
                ok=False,
                content=(
                    f"[TOOL_EXECUTION_FAILED] {type(exc).__name__}: {exc}"
                ),
                error_code="TOOL_EXECUTION_FAILED",
                meta={"exception": type(exc).__name__},
            )
        else:
            if not isinstance(result, ToolExecutionResult):
                outcome = ToolOutcome(
                    call=call,
                    ok=False,
                    content=(
                        "[TOOL_EXECUTION_FAILED] dispatcher 返回了 "
                        f"{type(result).__name__}，期望 ToolExecutionResult"
                    ),
                    error_code="TOOL_EXECUTION_FAILED",
                )
            else:
                if result.ok and call.name in WRITE_PATH_TOOLS and target is not None:
                    tool_guard.sync_after_write(call.name, rel, target)
                if before is not None and result.ok:
                    changes = tool_guard.scan_changes(before)
                    if changes["files"]:
                        merged = dict(result.meta or {})
                        merged["workspace_changes"] = changes
                        result = replace(result, meta=merged)
                outcome = ToolOutcome(
                    call=call,
                    ok=bool(result.ok),
                    content=str(result.content or ""),
                    error_code=str(result.error_code or ""),
                    meta=dict(result.meta or {}),
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
        # ``tool.result`` 在 run_all 收口（单条 + 单轮预算）之后统一发，
        # 这里只负责执行与结构化失败，避免前端看到未截断的原文。
        return outcome

    async def _invoke_dispatch(
        self,
        call: ToolCall,
        *,
        session_id: str,
        policy: RunPolicy,
        tool_guard: ToolGuard,
    ) -> Any:
        # 被禁工具在任何 dispatch 实现（含测试注入）下都不执行：schema 层已经
        # 不展示，这里保证「模型硬调」也拿不到结果。
        if call.name in self._disabled:
            return ToolExecutionResult(
                tool_name=call.name,
                ok=False,
                content=(
                    f"[TOOL_DISABLED] {call.name} 已被 tools.disabled 禁用"
                    "（config.yaml）；如需使用请从该列表移除后重启。"
                ),
                error_code="TOOL_DISABLED",
            )
        if self._dispatch_impl is not None:
            value = self._dispatch_impl(call, session_id=session_id, policy=policy)
        else:
            value = await self._default_dispatch(
                call, session_id=session_id, policy=policy, tool_guard=tool_guard
            )
        if inspect.isawaitable(value):
            value = await value
        return value

    async def _default_dispatch(
        self,
        call: ToolCall,
        *,
        session_id: str,
        policy: RunPolicy,
        tool_guard: ToolGuard,
    ) -> ToolExecutionResult:
        """默认执行路径：查注册表 → 构造 ToolContext → 调 handler。"""

        binding = self._registry.get(call.name)
        if binding is None:
            return ToolExecutionResult(
                tool_name=call.name,
                ok=False,
                content=f"[TOOL_NOT_FOUND] 未注册的工具 {call.name!r}",
                error_code="TOOL_NOT_FOUND",
            )

        extras = dict(self._context_extras)
        # read_file 通过 extras['anchor_writer'] 建立 fresh 锚点；与 sandbox 同一实现。
        extras.setdefault("anchor_writer", tool_guard.anchor_writer)
        context = ToolContext(
            session_id=session_id,
            worktree_path=str(tool_guard.paths.root),
            repo_root=str(tool_guard.paths.root),
            role=policy.role,
            ownership=policy.ownership,
            extras=extras,
        )
        try:
            outcome = binding.handler(context, dict(call.args))
            if inspect.isawaitable(outcome):
                outcome = await outcome
        except ToolError as exc:
            return exc.to_result(call.name)
        except Exception as exc:  # noqa: BLE001 - 结构化失败，循环不崩
            return ToolExecutionResult(
                tool_name=call.name,
                ok=False,
                content=f"[TOOL_EXECUTION_FAILED] {type(exc).__name__}: {exc}",
                error_code="TOOL_EXECUTION_FAILED",
            )
        if not isinstance(outcome, ToolExecutionResult):
            return ToolExecutionResult(
                tool_name=call.name,
                ok=False,
                content=(
                    f"[TOOL_EXECUTION_FAILED] {call.name} 的 handler 返回 "
                    f"{type(outcome).__name__}，期望 ToolExecutionResult"
                ),
                error_code="TOOL_EXECUTION_FAILED",
            )
        return outcome

    # ------------------------------------------------------------------
    # 体积防爆（单条 / 单轮，唯一收口）/ 事件 / 目录
    # ------------------------------------------------------------------
    def resolve_budget(self, policy: RunPolicy) -> ToolBudget:
        """本次 Run 生效的字符预算（窗口来自 ``model_catalog``，查不到就默认值）。

        - 单条 = ``min(max_chars, max(8_000, window*4*0.15))``；
        - 单轮 = ``min(200_000, max(16_000, window*4*0.30))``（显式 ``turn_budget`` 时不缩放）；
        - 窗口查不到：``window_source=unavailable``，用 100,000 / 200,000 默认值。
        """

        if self.max_chars <= 0:
            return ToolBudget(0, 0, 0, WINDOW_SOURCE_UNAVAILABLE)

        window, source = self._resolve_window(policy)
        if window <= 0:
            per_turn = (
                self.turn_budget
                if self.turn_budget is not None
                else DEFAULT_TURN_BUDGET_CHARS
            )
            return ToolBudget(self.max_chars, per_turn, 0, source)

        window_chars = window * _CHARS_PER_TOKEN
        per_result = min(
            self.max_chars,
            max(_MIN_RESULT_SIZE_CHARS, int(window_chars * _PER_RESULT_WINDOW_FRACTION)),
        )
        if self.turn_budget is None:
            per_turn = min(
                DEFAULT_TURN_BUDGET_CHARS,
                max(_MIN_TURN_BUDGET_CHARS, int(window_chars * _PER_TURN_WINDOW_FRACTION)),
            )
        else:
            per_turn = self.turn_budget
        return ToolBudget(per_result, per_turn, window, source)

    def _resolve_window(self, policy: RunPolicy) -> tuple[int, str]:
        """窗口来源：构造期显式值 → ``model_catalog`` → unavailable（不编数字）。"""

        if self._context_window > 0:
            return self._context_window, WINDOW_SOURCE_EXPLICIT
        model = str(getattr(policy, "model", "") or "").strip()
        if not model:
            return 0, WINDOW_SOURCE_UNAVAILABLE
        window = self._catalog_window(model)
        if window > 0:
            return window, WINDOW_SOURCE_CATALOG
        return 0, WINDOW_SOURCE_UNAVAILABLE

    def _catalog_window(self, model: str) -> int:
        """按 model 查目录：有 provider 精确查，没 provider 扫描 ``/<model>@`` 后缀。"""

        paths = self._paths_hint()
        provider = str(self._context_extras.get("provider_id") or "").strip()
        base_url = str(self._context_extras.get("base_url") or "").strip()
        try:
            if provider:
                record = model_catalog.lookup(provider, model, base_url, paths=paths)
                if record is not None:
                    window = _positive_int(record.get("context_window"))
                    if window > 0:
                        return window
            needle = f"/{model}@"
            matches = [
                item
                for key, item in model_catalog.load(paths).items()
                if needle in key
            ]
            if matches:
                latest = max(
                    matches, key=lambda item: str(item.get("verified_at") or "")
                )
                return _positive_int(latest.get("context_window"))
        except (OSError, ValueError):
            return 0
        return 0

    def _paths_hint(self) -> AppPaths | str | None:
        """``context_extras['paths']`` 是组合根注入的数据根；缺省走 ``AppPaths()``。"""

        raw = self._context_extras.get("paths")
        if isinstance(raw, AppPaths):
            return raw
        if isinstance(raw, (str, os.PathLike)):
            return str(raw)
        return None

    def _finalize_outcome(
        self, call: ToolCall, outcome: ToolOutcome, budget: ToolBudget
    ) -> ToolOutcome:
        """单条收口：超限落盘 + 头尾预览；``read_file`` 豁免。"""

        text = outcome.content
        meta = dict(outcome.meta)
        meta["chars"] = len(text)
        meta["window_source"] = budget.window_source
        meta["spillover"] = False
        meta["truncated"] = False

        if (
            budget.per_result > 0
            and call.name not in _SPILLOVER_EXEMPT_TOOLS
            and len(text) > budget.per_result
        ):
            new_text, spill_meta = self._spill_or_truncate(text)
            text = new_text
            meta.update(spill_meta)
        outcome.content = text
        outcome.meta = meta
        return outcome

    def _enforce_turn_budget(
        self, outcomes: list[ToolOutcome], budget: ToolBudget
    ) -> None:
        """整轮合计超限时，从**最大的未落盘结果**开始落盘，直到回到预算内。"""

        if not outcomes or budget.per_turn <= 0:
            return
        sizes = [len(outcome.content) for outcome in outcomes]
        total = sum(sizes)
        if total <= budget.per_turn:
            return
        candidates = [
            (index, size)
            for index, size in enumerate(sizes)
            if size > 0
            and outcomes[index].call.name not in _SPILLOVER_EXEMPT_TOOLS
            and not outcomes[index].meta.get("spillover")
        ]
        for index, size in sorted(candidates, key=lambda item: item[1], reverse=True):
            if total <= budget.per_turn:
                break
            outcome = outcomes[index]
            text = outcome.content
            new_text, spill_meta = self._spill_or_truncate(text)
            if len(new_text) >= size:  # 没有变小就不算进展，避免预算反而被撑大
                continue
            meta = dict(outcome.meta)
            meta.update(spill_meta)
            outcome.content = new_text
            outcome.meta = meta
            total += len(new_text) - size

    def _spill_or_truncate(self, text: str) -> tuple[str, dict[str, Any]]:
        """落盘成功 → 占位 + 头尾预览；写盘失败才退回内联截断并标原因。"""

        path, reason = self._write_spill(text)
        if path is not None:
            return (
                f"[已落盘 {len(text)} 字符：{path}；用 read_file 的 start_line/end_line 续读]\n\n"
                + self._preview(text)
            ), {"spillover": True, "truncated": True, "path": str(path)}
        return (
            self._preview(text)
            + f"\n\n[TRUNCATED] 原文 {len(text)} 字符：全文落盘失败，已在当前消息内截断。"
        ), {
            "spillover": False,
            "truncated": True,
            "reason": f"spillover_write_failed: {reason}",
        }

    def _write_spill(self, text: str) -> tuple[Path | None, str]:
        """把全文写到 ``<home>/cache/spillover/<sha1>.txt``；回读大小校验不过即失败。"""

        data = text.encode("utf-8", errors="replace")
        digest = hashlib.sha1(data).hexdigest()
        path = self._spillover_root() / f"{digest}.txt"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            if path.stat().st_size != len(data):
                raise OSError("落盘字节数与原文不一致")
        except OSError as exc:
            try:
                path.unlink()
            except OSError:
                pass
            return None, f"{type(exc).__name__}: {exc}"
        return path, ""

    def _preview(self, text: str) -> str:
        """头尾各半的预览（默认合计 1,500 字符），中间标出省略量。"""

        budget = max(0, self.preview_chars)
        if len(text) <= budget:
            return text
        head_chars = budget // 2
        tail_chars = budget - head_chars
        omitted = len(text) - head_chars - tail_chars
        return (
            f"{text[:head_chars]}\n\n[... 省略 {omitted} 字符 ...]\n\n{text[-tail_chars:]}"
        )

    def _spillover_root(self) -> Path:
        if self._spillover_dir is not None:
            return self._spillover_dir
        if self._cache_dir is not None:
            return self._cache_dir / SPILLOVER_DIRNAME
        hints = self._context_extras.get("paths")
        if isinstance(hints, AppPaths):
            return hints.cache_dir / SPILLOVER_DIRNAME
        if isinstance(hints, (str, os.PathLike)):
            return Path(hints) / "cache" / SPILLOVER_DIRNAME
        return default_home() / "cache" / SPILLOVER_DIRNAME

    @staticmethod
    async def _emit(sink: EventSink | None, method: str, *args: Any) -> None:
        """事件出口失败不影响工具执行（前端断开不能打断回合）。"""

        if sink is None:
            return
        target = getattr(sink, method, None)
        if not callable(target):
            return
        try:
            value = target(*args)
            if inspect.isawaitable(value):
                await value
        except Exception:  # noqa: BLE001 - 事件失败降级为静默
            return
