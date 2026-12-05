"""工具守卫的结构化拦截信号（core 层，无宿主依赖）。

``ToolSandbox``（runtime）与 ``harness.executor`` 共用同一套拦截语义：
每一道防线都抛 :class:`GuardBlocked`，由调用方转成各自的 ``ToolExecutionResult``
/ ``ToolOutcome``。错误码即防线名，``message`` 必定包含具体路径，方便模型纠正。

防线与错误码：

- **路径围禁** → ``PATH_ESCAPE`` / ``INVALID_ARGUMENT``
- **ownership** → ``NOT_OWNED``
- **Write-Before-Fresh-Read** → ``WRITE_UNREAD_FILE`` / ``WRITE_STALE_ANCHOR``
"""

from __future__ import annotations

__all__ = ["GuardBlocked"]


class GuardBlocked(Exception):
    """一次工具调用被守卫拒绝（带稳定错误码与可读提示）。"""

    def __init__(self, code: str, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.code = str(code or "GUARD_BLOCKED")
        self.message = str(message or "")
        self.hint = str(hint or "")

    def __str__(self) -> str:  # pragma: no cover - 只是日志可读性
        return self.message
