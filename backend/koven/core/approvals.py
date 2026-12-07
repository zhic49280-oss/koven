"""命令审批闸门（v15）：工具执行前真正挂起，等一个人决定。

为什么需要它：``ToolSandbox`` 只硬拒**已知危险**的命令（``is_destructive_command``
命中强推/硬重置/根目录删除/DDL）。但「模型想跑 ``npm publish`` / ``git clean -fdx``
/ 批量删除脚本」这类命令既不在黑名单里、也不该无条件执行——本模块把它们变成一次
**可被 UI 决定**的挂起。

语义（与 ``docs`` 的红线一致）：

- **默认关闭**：``approvals.enabled`` 缺省 ``false``。没有人在看 UI 的环境
  （CI / headless / 普通 CLI 会话）绝不因为审批而卡住——``requires()`` 返回
  ``False``，沙箱直接执行，连一行审批记录都不写。
- **开启后真实挂起**：``request()`` 先落 ``pending`` 行，再 ``await`` 一个
  ``asyncio.Future``；决定来自 :meth:`ApprovalGate.decide`（REST ``POST
  /approvals/{id}/decide``）。**超时 = 拒绝**，返回 ``APPROVAL_TIMEOUT``；
  显式拒绝返回 ``APPROVAL_DENIED``；被取消（Run 停止）返回 ``APPROVAL_CANCELLED``。
- **一次决定只生效一次**：DB 侧 ``UPDATE ... WHERE status='pending'`` 是 CAS，
  重复决定不会改写终态（第二个决定拿到 409 语义）。
- **``scope='session'``**：允许后同一会话对同一工具的后续调用直接放行，不再逐次
  打扰；判定查库（:meth:`SwarmDB.has_session_approval_grant`），重启后仍然有效。
- **跨线程安全**：``decide`` 可能在另一个线程的事件循环（测试用 ``TestClient``）
  里被调用，因此唤醒等待者统一走 ``loop.call_soon_threadsafe``。

分层：``core`` 第 2 层，只依赖 ``core.db`` / ``core.notifications``；不 import
``runtime`` / ``api``。
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Optional

from koven.core import notifications as notifications_module
from koven.core.db import SwarmDB

__all__ = [
    "APPROVAL_DEFAULT_TOOLS",
    "APPROVAL_DECISIONS",
    "APPROVAL_SCOPES",
    "ApprovalGate",
    "ApprovalOutcome",
]

_LOGGER = logging.getLogger(__name__)

#: 默认需要审批的工具：能执行任意命令的两个入口（``terminal`` 是历史别名）。
APPROVAL_DEFAULT_TOOLS: tuple[str, ...] = ("run_command", "terminal")

APPROVAL_DECISIONS: frozenset[str] = frozenset({"allow", "deny"})
APPROVAL_SCOPES: frozenset[str] = frozenset({"once", "session"})

#: 拒绝时的稳定错误码（前端/模型按它分支出「等太久」还是「人拒绝了」）。
CODE_DENIED = "APPROVAL_DENIED"
CODE_TIMEOUT = "APPROVAL_TIMEOUT"
CODE_CANCELLED = "APPROVAL_CANCELLED"


@dataclass(frozen=True)
class ApprovalOutcome:
    """一次审批判定的结果（``allowed`` 为唯一放行条件）。"""

    allowed: bool
    status: str
    approval_id: str = ""
    error_code: str = ""
    message: str = ""
    row: Mapping[str, Any] = field(default_factory=dict)

    @property
    def blocked(self) -> bool:
        return not self.allowed


class ApprovalGate:
    """进程内审批闸门：落库 + 等待决定 + 超时收口。"""

    def __init__(
        self,
        db: SwarmDB,
        *,
        enabled: bool = False,
        timeout_s: float = 300.0,
        tools: Iterable[str] = APPROVAL_DEFAULT_TOOLS,
        on_event: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> None:
        self._db = db
        self._enabled = bool(enabled)
        try:
            self._timeout_s = max(0.05, float(timeout_s))
        except (TypeError, ValueError):
            self._timeout_s = 300.0
        cleaned = tuple(str(item).strip() for item in tools or () if str(item).strip())
        self._tools = frozenset(cleaned) if cleaned else frozenset(APPROVAL_DEFAULT_TOOLS)
        self._on_event = on_event
        #: ``id -> (event_loop, future)``。只在事件循环线程里创建，决定方可能来自别的线程。
        self._waiters: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Future[Any]]] = {}

    def _emit(self, event_type: str, row: Mapping[str, Any]) -> None:
        if self._on_event is None:
            return
        sid = str(row.get("session_id") or "")
        pid = ""
        if sid:
            try:
                session = self._db.get_session(sid)
                if session:
                    pid = str(session.get("project_id") or "")
            except Exception:  # noqa: BLE001 - best-effort project lookup for WS envelope
                pid = ""
        envelope = {
            "type": event_type,
            "project_id": pid,
            "session_id": sid,
            "run_id": str(row.get("run_id") or "") or None,
            "card_id": str(row.get("card_id") or "") or None,
            "actor": str(row.get("decided_by") or row.get("role") or "system")
            if event_type == "approval.decided"
            else (str(row.get("role") or "system")),
            "payload": dict(row),
        }
        try:
            self._on_event(envelope)
        except Exception:  # noqa: BLE001 - WS broadcast failure must not block approvals
            _LOGGER.debug("failed to emit approval event %s", event_type, exc_info=True)

    # ---- 只读属性 -----------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def timeout_s(self) -> float:
        return self._timeout_s

    @property
    def tools(self) -> frozenset[str]:
        return self._tools

    def requires(self, tool_name: str) -> bool:
        """该工具这次调用是否需要审批（关闭时恒 ``False``）。"""

        return self._enabled and str(tool_name or "").strip() in self._tools

    def pending_count(self) -> int:
        """当前进程内还在等待决定的审批数（观测用，不是 DB 的 pending 总数）。"""

        return sum(1 for _, future in self._waiters.values() if not future.done())

    # ---- 请求 ---------------------------------------------------------
    async def request(
        self,
        *,
        session_id: str,
        tool_name: str,
        args: Mapping[str, Any] | None = None,
        run_id: str = "",
        card_id: str = "",
        worker_id: str = "",
        role: str = "",
        reason: str = "",
    ) -> ApprovalOutcome:
        """挂起等待审批；返回的 ``allowed`` 决定工具是否执行。"""

        tool = str(tool_name or "").strip()
        if not self.requires(tool):
            return ApprovalOutcome(allowed=True, status="not_required")

        sid = str(session_id or "").strip()
        if sid and await asyncio.to_thread(self._db.has_session_approval_grant, sid, tool):
            return ApprovalOutcome(allowed=True, status="session_granted")

        row = await asyncio.to_thread(
            self._db.create_tool_approval,
            tool_name=tool,
            args=dict(args or {}),
            session_id=sid,
            run_id=str(run_id or ""),
            card_id=str(card_id or ""),
            worker_id=str(worker_id or ""),
            role=str(role or ""),
            reason=str(reason or ""),
            timeout_s=self._timeout_s,
            requested_at=time.time(),
        )
        approval_id = str(row.get("id") or "")
        await asyncio.to_thread(notifications_module.notify_approval_requested, self._db, row)
        self._emit("approval.requested", row)

        loop = asyncio.get_running_loop()
        future: asyncio.Future[Any] = loop.create_future()
        self._waiters[approval_id] = (loop, future)
        try:
            decided = await asyncio.wait_for(future, timeout=self._timeout_s)
        except asyncio.TimeoutError:
            timed_out = await asyncio.to_thread(
                self._db.decide_tool_approval,
                approval_id,
                status="timeout",
                decided_by="system",
                note=f"审批超时（{self._timeout_s:g}s 内无人决定）",
            )
            # 边界竞态：超时那一刻用户刚好点了「允许」——以落库的终态为准，
            # 不把一个已经批准的调用说成超时（也不改写它）。
            if str((timed_out or {}).get("status") or "") == "allowed":
                return ApprovalOutcome(
                    allowed=True,
                    status="allowed",
                    approval_id=approval_id,
                    message=f"审批通过：{tool}",
                    row=timed_out or row,
                )
            await asyncio.to_thread(
                notifications_module.notify_approval_timeout, self._db, timed_out or row
            )
            self._emit("approval.decided", timed_out or row)
            return ApprovalOutcome(
                allowed=False,
                status="timeout",
                approval_id=approval_id,
                error_code=CODE_TIMEOUT,
                message=(
                    f"[{CODE_TIMEOUT}] 审批超时：{tool} 在 {self._timeout_s:g}s 内没有等到决定，"
                    "本次调用按拒绝处理。"
                ),
                row=timed_out or row,
            )
        except asyncio.CancelledError:
            # Run 被取消：把审批收口成 cancelled，别留一个永远 pending 的幽灵。
            cancelled = await asyncio.to_thread(
                self._db.decide_tool_approval,
                approval_id,
                status="cancelled",
                decided_by="system",
                note="等待审批期间调用被取消",
            )
            if cancelled is not None:
                self._emit("approval.decided", cancelled)
            raise
        finally:
            self._waiters.pop(approval_id, None)

        status = str((decided or {}).get("status") or "")
        if status == "allowed":
            return ApprovalOutcome(
                allowed=True,
                status="allowed",
                approval_id=approval_id,
                message=f"审批通过：{tool}",
                row=decided or row,
            )
        return ApprovalOutcome(
            allowed=False,
            status=status or "denied",
            approval_id=approval_id,
            error_code=CODE_DENIED if status != "timeout" else CODE_TIMEOUT,
            message=(
                f"[{CODE_DENIED}] 审批被拒绝：{tool}。"
                "如需继续请先与用户确认命令内容。"
            ),
            row=decided or row,
        )

    # ---- 决定 ---------------------------------------------------------
    async def decide(
        self,
        approval_id: str,
        *,
        decision: str,
        scope: str = "once",
        decided_by: str = "user",
        note: str = "",
    ) -> dict[str, Any]:
        """决定一次审批并唤醒等待者；未知 id 抛 :class:`KeyError`。

        返回值是落库后的权威行；若该行**已经不是 pending**（别人先决定了），
        返回现状而不改写——调用方按 ``status`` 判断是否冲突。
        """

        choice = str(decision or "").strip().lower()
        if choice not in APPROVAL_DECISIONS:
            raise ValueError(f"未知审批决定：{decision!r}（只接受 allow / deny）")
        target_scope = str(scope or "once").strip().lower()
        if target_scope not in APPROVAL_SCOPES:
            raise ValueError(f"未知审批范围：{scope!r}（只接受 once / session）")
        aid = str(approval_id or "").strip()
        target_status = "allowed" if choice == "allow" else "denied"
        row = await asyncio.to_thread(
            self._db.decide_tool_approval,
            aid,
            status=target_status,
            scope=target_scope,
            decided_by=str(decided_by or "user"),
            note=str(note or ""),
        )
        if row is None:
            raise KeyError(aid)
        if str(row.get("status") or "") == target_status:
            self._emit("approval.decided", row)
        self._wake(aid, row)
        return row

    def resolve(self, approval_id: str, row: Mapping[str, Any]) -> bool:
        """外部已直接改库时（进程重启/另一个进程决定），手动唤醒本进程等待者。"""

        return self._wake(str(approval_id or ""), row)

    def _wake(self, approval_id: str, row: Mapping[str, Any]) -> bool:
        entry = self._waiters.get(approval_id)
        if entry is None:
            return False
        loop, future = entry

        def _settle() -> None:
            if not future.done():
                future.set_result(dict(row))

        try:
            running = asyncio.get_running_loop()
        except RuntimeError:  # pragma: no cover - decide 一定是 async 调用
            running = None
        try:
            if running is loop:
                _settle()
            else:
                loop.call_soon_threadsafe(_settle)
        except RuntimeError:
            # 等待方的 loop 已经关闭（测试收尾/进程退出）：没人等，无需唤醒。
            _LOGGER.debug("审批 %s 的等待 loop 已关闭，跳过唤醒", approval_id)
            return False
        return True


def coerce_tools(raw: Any) -> tuple[str, ...]:
    """把配置里的工具名列表收敛成去空白元组；空/坏值回落默认集合。"""

    items: list[str] = []
    if isinstance(raw, str):
        items = [part for part in raw.replace(",", " ").split() if part]
    elif isinstance(raw, Iterable):
        items = [str(item) for item in raw if str(item).strip()]
    cleaned = tuple(item.strip() for item in items if item.strip())
    return cleaned or APPROVAL_DEFAULT_TOOLS
