"""工具执行器（规格 §4.3）。

职责边界：

- **只读并行、写串行**：只读工具用 ``asyncio.Semaphore`` 控制并发（默认 4），
  写工具按模型给出的顺序逐个执行，避免同文件互相覆盖；
- **单次超时 120s**、**结果截断 4000 字符**（全文落 ``<home>/cache/tool/<id>.txt``）；
- **异常一律结构化**：``dispatch`` 抛任何异常都转成 ``ToolOutcome(ok=False)``，
  绝不让循环层崩；
- **依赖注入**：``dispatch=`` 可整体替换执行函数（测试/沙箱），默认走
  ``harness.tools.REGISTRY``；``events=`` 接受任意符合 ``EventSink`` 的对象。

本模块不导入 ``runtime.controller_loop`` / ``runtime.worker_loop``，也不依赖
具体 provider；``ToolExecutionResult`` 只作为工具层的既有数据契约复用。
"""

from __future__ import annotations

import asyncio
import inspect
import os
import re
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Protocol

import koven.harness.tools as tool_registry
from koven.core.guard_errors import GuardBlocked
from koven.core.tool_guard import EXEC_TOOLS, WRITE_PATH_TOOLS, ToolGuard
from koven.harness.types import EventSink, RunPolicy, ToolCall, ToolOutcome
from koven.runtime.interfaces import ToolExecutionResult
from koven.tools.base import ToolContext, ToolError

__all__ = [
    "DEFAULT_MAX_CHARS",
    "DEFAULT_MAX_PARALLEL",
    "DEFAULT_TIMEOUT_S",
    "ToolDispatch",
    "ToolExecutor",
]

#: 单个工具调用的默认超时（规格 §4.3）。
DEFAULT_TIMEOUT_S = 120.0

#: 结果回填给模型的默认字符预算（超出落盘）。
DEFAULT_MAX_CHARS = 4_000

#: 只读工具默认并发度。
DEFAULT_MAX_PARALLEL = 4

_UNSAFE_FILENAME = re.compile(r"[^A-Za-z0-9_.-]+")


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
        cache_dir: str | os.PathLike[str] | None = None,
        worktree_path: str = "",
        context_extras: Mapping[str, Any] | None = None,
        disabled: frozenset[str] | tuple[str, ...] | list[str] | None = None,
    ) -> None:
        if float(timeout_s) <= 0:
            raise ValueError("timeout_s 必须 > 0")
        if int(max_parallel) < 1:
            raise ValueError("max_parallel 必须 >= 1")
        if int(max_chars) < 0:
            raise ValueError("max_chars 不能为负（0 表示不截断）")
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
        self._cache_dir = (
            Path(cache_dir) if cache_dir is not None else self._default_cache_dir()
        )
        self._worktree_path = str(worktree_path or "")
        self._context_extras = dict(context_extras or {})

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
        executed: set[int] = set()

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
                executed.add(index)

        for index, call, _ in write_jobs:
            rel, target = targets[index]
            outcomes[index] = await self._one(
                call, session_id, policy, sink, guard, tool_guard, rel, target
            )
            executed.add(index)

        # 被权限/守卫提前拒绝的调用没有 tool_start，但仍要给前端一个 tool.result。
        for index, outcome in enumerate(outcomes):
            if outcome is not None and index not in executed:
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
                content, meta = self._truncate(call, result.content, result.meta)
                outcome = ToolOutcome(
                    call=call,
                    ok=bool(result.ok),
                    content=content,
                    error_code=str(result.error_code or ""),
                    meta=meta,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
        await self._emit(sink, "tool_result", session_id, outcome)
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
    # 截断 / 事件 / 目录
    # ------------------------------------------------------------------
    def _truncate(
        self, call: ToolCall, content: Any, meta: Mapping[str, Any] | None
    ) -> tuple[str, dict[str, Any]]:
        text = str(content or "")
        merged = dict(meta or {})
        if self.max_chars <= 0 or len(text) <= self.max_chars:
            return text, merged

        path = self._save_full_text(call, text)
        merged["truncated"] = True
        merged["original_chars"] = len(text)
        if path is not None:
            merged["full_text_path"] = str(path)
            suffix = f"\n\n[TRUNCATED] 原文 {len(text)} 字符，完整内容已保存：{path}"
        else:  # pragma: no cover - 落盘失败只影响提示文案
            suffix = f"\n\n[TRUNCATED] 原文 {len(text)} 字符（全文落盘失败）"
        return text[: self.max_chars] + suffix, merged

    def _save_full_text(self, call: ToolCall, text: str) -> Path | None:
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            safe_id = _UNSAFE_FILENAME.sub("_", str(call.id or "")).strip("._") or "call"
            path = self._cache_dir / f"{safe_id}.txt"
            path.write_text(text, encoding="utf-8")
            return path
        except OSError:
            return None

    @staticmethod
    def _default_cache_dir() -> Path:
        home = os.environ.get("KOVEN_HOME") or str(Path.home() / ".koven")
        return Path(home) / "cache" / "tool"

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
