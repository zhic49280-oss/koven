"""循环守卫（规格 §4.4）。

守卫分两类：

- **调用前**（``pre_call``）：危险命令、写越界、同参重复、预算已超。
  返回 ``dict`` 即拦截，``None`` 即放行；执行器按模型给出的调用顺序**串行**
  调用它，保证「连续 3 次」的判定稳定，不受只读工具并行影响。
- **回合后**（``after_turn`` + ``should_stop``）：累计轮次与成本，返回
  ``stop_reason``（``max_turns`` / ``guardrail``），由 ``loop.py`` 收口。

守卫只读 ``RunPolicy``（构造时冻结），不碰数据库/网络，也不导入 runtime 循环。
"""

from __future__ import annotations

import fnmatch
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from dev_swarm.core.guards import is_destructive_command
from dev_swarm.harness.types import RunPolicy, ToolCall, Turn

__all__ = [
    "APPROVAL_MODES",
    "BUDGET_EXCEEDED",
    "DESTRUCTIVE_COMMAND",
    "DESTRUCTIVE_TOOLS",
    "MAX_TURNS",
    "READ_ONLY_MODES",
    "REPEATED_CALL",
    "REPEAT_LIMIT",
    "WRITE_FORBIDDEN",
    "ApprovalHandler",
    "Guardrails",
    "WRITE_TOOL_NAMES",
]

#: 稳定错误码（与规格 §4.4 表格一致，前端按它提示）。
REPEATED_CALL = "REPEATED_CALL"
MAX_TURNS = "MAX_TURNS"
BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
DESTRUCTIVE_COMMAND = "DESTRUCTIVE_COMMAND"
WRITE_FORBIDDEN = "WRITE_FORBIDDEN"

#: 完全相同 ``(name, args)`` 连续多少次后拒绝（第 3 次触发）。
REPEAT_LIMIT = 3

#: 需要做危险命令检查的工具名。
DESTRUCTIVE_TOOLS: frozenset[str] = frozenset({"run_command", "terminal"})

#: 只读模式（与 ``harness/tools.py`` 的 ``READ_ONLY_MODES`` 语义一致）。
READ_ONLY_MODES: frozenset[str] = frozenset({"audit"})

#: 写/执行类工具名；前缀判定兜底别名（与 ``runtime/tool_sandbox.py`` 同语义）。
WRITE_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "write",
        "write_file",
        "write_files",
        "edit",
        "edit_file",
        "apply_patch",
        "patch_file",
        "create_file",
        "delete",
        "delete_file",
        "remove_file",
        "run_command",
        "terminal",
    }
)
_WRITE_NAME_PREFIXES: tuple[str, ...] = (
    "write_",
    "edit_",
    "delete_",
    "remove_",
    "create_file",
    "apply_",
    "run_",
    "exec_",
)

#: 审批策略：``deny`` 直接拒绝；``ask`` 交注入的 handler 决定（无 handler 视为拒绝）；
#: ``allow`` 仅用于测试/受信环境，生产默认 ``deny``。
APPROVAL_MODES: frozenset[str] = frozenset({"deny", "ask", "allow"})


class ApprovalHandler(Protocol):
    """``approvals='ask'`` 时的同步审批回调：返回 True 才放行。"""

    def __call__(self, call: ToolCall, reason: str) -> bool: ...


def _is_write_tool(name: str) -> bool:
    lowered = str(name or "").strip().lower()
    if not lowered:
        return False
    return lowered in WRITE_TOOL_NAMES or lowered.startswith(_WRITE_NAME_PREFIXES)


def _glob_match(path: str, pattern: str) -> bool:
    """段感知 glob（支持 ``**`` 跨目录，单 ``*`` 不跨 ``/``）。

    与 ``runtime/tool_sandbox.py`` 的私有实现语义一致；这里复制一份是为了
    守卫可以独立单测，且不依赖 runtime 层。
    """

    path_parts = [part for part in str(path or "").replace("\\", "/").split("/") if part]
    pat_parts = [part for part in str(pattern or "").replace("\\", "/").split("/") if part]
    if not pat_parts:
        return False

    def match(i: int, j: int) -> bool:
        if j == len(pat_parts):
            return i == len(path_parts)
        segment = pat_parts[j]
        if segment == "**":
            if j == len(pat_parts) - 1:
                return True
            return any(match(k, j + 1) for k in range(i, len(path_parts) + 1))
        if i >= len(path_parts):
            return False
        if not fnmatch.fnmatchcase(path_parts[i], segment):
            return False
        return match(i + 1, j + 1)

    return match(0, 0)


def _relative_write_path(raw: Any) -> str | None:
    """把写工具参数里的 ``path`` 归一化为相对路径；绝对路径返回 None（越界）。"""

    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip().replace("\\", "/")
    # Windows 盘符绝对路径 / UNC / POSIX 绝对路径一律视为越界。
    if text.startswith("/") or text.startswith("//"):
        return None
    if len(text) >= 2 and text[1] == ":" and text[0].isalpha():
        return None
    while text.startswith("./"):
        text = text[2:]
    return text or "."


def _ownership_matches(path: str, ownership: Sequence[str]) -> bool:
    """空 ownership 表示「本策略不额外限制文件范围」，由沙箱兜底围禁。"""

    if not ownership:
        return True
    target = str(path or "").strip("/") or "."
    for raw in ownership:
        glob = str(raw or "").replace("\\", "/").strip()
        if not glob:
            continue
        if glob in {"*", "**", ".", "/"}:
            return True
        if glob.endswith("/"):
            glob += "**"
        if _glob_match(target, glob):
            return True
    return False


def _block(code: str, reason: str, **meta: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": code, "reason": reason}
    payload.update(meta)
    return payload


class Guardrails:
    """一次 Run 的守卫状态机；每次 ``reset()`` 后重新计数。"""

    def __init__(
        self,
        policy: RunPolicy,
        *,
        approvals: str = "deny",
        approval_handler: ApprovalHandler | None = None,
        destructive_matcher: Callable[[str], tuple[bool, str]] | None = None,
        repeat_limit: int = REPEAT_LIMIT,
    ) -> None:
        mode = str(approvals or "deny").strip().lower()
        if mode not in APPROVAL_MODES:
            raise ValueError(f"未知审批策略：{approvals!r}（允许：{sorted(APPROVAL_MODES)}）")
        if int(repeat_limit) < 1:
            raise ValueError("repeat_limit 必须 >= 1")
        self._policy = policy
        self._approvals = mode
        self._approval_handler = approval_handler
        self._destructive_matcher = destructive_matcher or is_destructive_command
        self._repeat_limit = int(repeat_limit)
        self.reset()

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def reset(self) -> None:
        """清空计数（每次 ``run_turn`` 开头调用）。"""

        self._repeat_signature = ""
        self._repeat_count = 0
        self._turns = 0
        self._total_cost_usd = 0.0
        self._budget_exceeded = False
        self._stopped: str | None = None

    @property
    def policy(self) -> RunPolicy:
        return self._policy

    @property
    def turns(self) -> int:
        return self._turns

    @property
    def total_cost_usd(self) -> float:
        return self._total_cost_usd

    @property
    def budget_exceeded(self) -> bool:
        return self._budget_exceeded

    @property
    def stop_code(self) -> str:
        """``should_stop()`` 对应错误码（``max_turns`` / ``guardrail`` → 稳定码）。"""

        if self._stopped == "max_turns":
            return MAX_TURNS
        if self._stopped == "guardrail" and self._budget_exceeded:
            return BUDGET_EXCEEDED
        return ""

    # ------------------------------------------------------------------
    # 调用前守卫
    # ------------------------------------------------------------------
    def pre_call(self, call: ToolCall) -> dict[str, Any] | None:
        """返回拦截信息（``code`` / ``reason`` / meta）或 ``None`` 放行。"""

        if self._budget_exceeded:
            return _block(
                BUDGET_EXCEEDED,
                f"本次 Run 已花费 ${self._total_cost_usd:.4f}，达到上限 "
                f"${self._policy.max_cost_usd:.2f}；停止调用工具并汇报已有结果。",
                spent_usd=round(self._total_cost_usd, 6),
                cap_usd=self._policy.max_cost_usd,
            )

        write = _is_write_tool(call.name)

        # 写权限：策略关闭 或 只读模式。
        if write and not self._policy.allow_writes:
            return _block(
                WRITE_FORBIDDEN,
                f"当前策略 allow_writes=False，禁止调用 {call.name}",
                tool=call.name,
            )
        if write and self._policy.mode in READ_ONLY_MODES:
            return _block(
                WRITE_FORBIDDEN,
                f"{self._policy.mode} 模式为只读审计，禁止调用 {call.name}",
                tool=call.name,
                mode=self._policy.mode,
            )

        # 写越界：带 path 的写工具必须命中 ownership glob。
        if write and "path" in call.args:
            rel = _relative_write_path(call.args.get("path"))
            if rel is None:
                return _block(
                    WRITE_FORBIDDEN,
                    f"写路径不是工作区相对路径：{call.args.get('path')!r}",
                    tool=call.name,
                )
            if not _ownership_matches(rel, self._policy.ownership):
                return _block(
                    WRITE_FORBIDDEN,
                    f"{rel} 不在本角色 ownership 范围内（{', '.join(self._policy.ownership)}）",
                    tool=call.name,
                    path=rel,
                    ownership=list(self._policy.ownership),
                )

        # 危险命令：按 approvals 策略放行 / 拒绝。
        if call.name in DESTRUCTIVE_TOOLS:
            command = call.args.get("command")
            if command is None:
                command = call.args.get("cmd")
            text = str(command or "").strip()
            if text:
                try:
                    destructive, why = self._destructive_matcher(text)
                except Exception:  # noqa: BLE001 - 判定器异常按危险处理（fail closed）
                    destructive, why = True, "危险命令判定器异常"
                if destructive:
                    verdict = self._approve(call, why)
                    if verdict is not None:
                        return _block(
                            DESTRUCTIVE_COMMAND,
                            f"危险命令被拦截：{why}",
                            tool=call.name,
                            **verdict,
                        )

        # 同参重复：连续 REPEAT_LIMIT 次即拒绝（第 3 次开始）。
        signature = call.signature()
        if signature == self._repeat_signature:
            self._repeat_count += 1
        else:
            self._repeat_signature = signature
            self._repeat_count = 1
        if self._repeat_count >= self._repeat_limit:
            return _block(
                REPEATED_CALL,
                f"完全相同的调用（{call.name}）已连续 {self._repeat_count} 次；"
                "换一个方法，或直接说明结论。",
                tool=call.name,
                repeats=self._repeat_count,
            )
        return None

    def _approve(self, call: ToolCall, reason: str) -> dict[str, Any] | None:
        """返回 ``None`` 表示放行；否则返回追加到拦截 meta 的字段。"""

        if self._approvals == "allow":
            return None
        if self._approvals == "ask" and self._approval_handler is not None:
            try:
                approved = bool(self._approval_handler(call, reason))
            except Exception:  # noqa: BLE001 - 审批回调异常按拒绝处理
                approved = False
            if approved:
                return None
        return {"needs_approval": self._approvals == "ask", "approvals": self._approvals}

    # ------------------------------------------------------------------
    # 回合后守卫
    # ------------------------------------------------------------------
    def after_turn(self, turn: Turn, total_cost_usd: float = 0.0) -> None:
        """累计轮次与成本；``total_cost_usd`` 由网关的累计值传入（权威值）。"""

        self._turns += 1
        try:
            self._total_cost_usd = max(0.0, float(total_cost_usd))
        except (TypeError, ValueError):
            self._total_cost_usd = 0.0

        if self._policy.max_cost_usd > 0 and self._total_cost_usd >= self._policy.max_cost_usd:
            self._budget_exceeded = True
            self._stopped = "guardrail"
        if self._turns >= self._policy.max_turns and not self._budget_exceeded:
            self._stopped = "max_turns"

    def should_stop(self) -> str | None:
        """返回 ``Turn.stop_reason``（``max_turns`` / ``guardrail``）或 ``None``。"""

        return self._stopped
