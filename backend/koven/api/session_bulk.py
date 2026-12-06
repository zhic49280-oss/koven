"""会话批量操作 REST 适配层。

``POST /api/v1/sessions/batch``：对多个会话逐条执行 ``delete`` / ``archive``。

语义（前端「多选 → 删除/归档」直接消费）：

- **逐条真实执行**，不是「打个标记就说成功」：``delete`` 走
  :meth:`SessionManager.delete_session`（释放锁 → 删 Worktree → 删 DB 行），
  ``archive`` 走与 ``PATCH /sessions/{id}`` 完全相同的 ``archived=True`` 语义；
- **单条失败不中断整批**：每个 id 都有一条 ``{id, ok, error?, code}`` 结果，
  错误来自真实异常（``SESSION_NOT_FOUND`` / ``SESSION_WORKTREE_REMOVE_FAILED`` …），
  既不吞掉也不把整批打成 500；
- 结果顺序 = 请求顺序（重复 id 只处理一次，保留首次出现的位置），前端据此
  逐行更新列表，不会因为一次失败而整栏回滚。

分层：``api`` 只做映射；所有删除/归档动作在 ``core`` 里，线程隔离用
``asyncio.to_thread``（与单条路由一致）。
"""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from koven.core.session_manager import SessionError, SessionManager

__all__ = ["router", "SessionBatchIn", "SessionBatchOut", "SessionBatchResult"]

router = APIRouter(prefix="/api/v1", tags=["sessions"])

#: 单批上限：删除会牵动 Worktree，太长的批会让一个请求卡几分钟（超时后前端
#: 无法判断哪些已执行）。200 足够覆盖「一屏多选」，超出的请分批复用。
_BATCH_LIMIT = 200


class SessionBatchIn(BaseModel):
    """批量请求体：``ids`` 非空、``action`` 只允许 delete / archive。"""

    model_config = ConfigDict(extra="forbid")

    ids: list[str] = Field(
        min_length=1,
        max_length=_BATCH_LIMIT,
        description=f"会话 ID 列表（1~{_BATCH_LIMIT} 个，重复项只处理一次）",
    )
    action: Literal["delete", "archive"] = Field(
        description="delete = 真实删除（锁/Worktree/DB）；archive = 归档（等同 PATCH archived=true）"
    )


class SessionBatchResult(BaseModel):
    """单条结果：``ok=False`` 时 ``error`` / ``code`` 必填（来自真实异常）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    ok: bool
    error: str | None = Field(default=None, description="失败原因（成功时为 null）")
    code: str = Field(default="", description="结构化错误码，如 SESSION_NOT_FOUND")


class SessionBatchOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    results: list[SessionBatchResult] = Field(default_factory=list)


def _dedupe(ids: list[str]) -> list[str]:
    """去重并保留首次出现顺序：同一会话不会被删两次（第二次必然是假 404）。"""

    seen: set[str] = set()
    ordered: list[str] = []
    for raw in ids:
        sid = str(raw or "").strip()
        if sid in seen:
            continue
        seen.add(sid)
        ordered.append(sid)
    return ordered


def _run_batch(ids: list[str], action: str) -> list[SessionBatchResult]:
    """在一个线程里逐条执行；每条自己兜异常，失败只回填该条结果。"""

    results: list[SessionBatchResult] = []
    with SessionManager() as manager:
        for sid in _dedupe(ids):
            if not sid:
                results.append(
                    SessionBatchResult(
                        id=sid,
                        ok=False,
                        error="会话 ID 不能为空",
                        code="SESSION_ID_REQUIRED",
                    )
                )
                continue
            try:
                if action == "delete":
                    manager.delete_session(sid)
                else:
                    manager.update_session(sid, archived=True)
            except SessionError as exc:
                results.append(
                    SessionBatchResult(id=sid, ok=False, error=exc.message, code=exc.code)
                )
            except Exception as exc:  # noqa: BLE001 - 单条未知异常不能拖垮整批
                results.append(
                    SessionBatchResult(
                        id=sid,
                        ok=False,
                        error=str(exc) or repr(exc),
                        code="INTERNAL",
                    )
                )
            else:
                results.append(SessionBatchResult(id=sid, ok=True))
    return results


@router.post("/sessions/batch", response_model=SessionBatchOut)
async def batch_sessions(payload: SessionBatchIn) -> SessionBatchOut:
    """逐条执行 delete / archive，返回每条的真实结果（单条失败不影响其他）。"""

    results = await asyncio.to_thread(_run_batch, payload.ids, payload.action)
    return SessionBatchOut(results=results)
