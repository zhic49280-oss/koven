"""会话级并发锁管理器（P2-05）。

三条 scope 语义（05 P2-05 并发兼容性矩阵）：

===================================  ==========================================
``readonly_head``                    只读共用 HEAD，**无限并行**，永不冲突；
                                     仍写入 ``workspace_locks`` 便于 UI 统计。
``isolated_worktree``                同一项目允许多个写会话并行；**同一 card 不能
                                     双写**（``card_id`` 相同即冲突）。
``project_exclusive_write``          非 Git 项目 ``direct_workspace`` 的全局互斥；
                                     同项目任何其他写锁（含 isolated）都会冲突。
``merge_queue``                      P2-06 项目级合并锁：两级 Merge Queue 串行化，
                                     同项目同时只允许一个合并（冲突/失败也必须释放）。
===================================  ==========================================

死锁回收
--------
每次 :meth:`LockManager.acquire` 先在同一 ``BEGIN IMMEDIATE`` 事务内检查项目内所有
活跃锁，满足任一条件即视为僵尸并抢占：

1. ``owner_pid`` 指定的进程不存在（Windows 走 ``OpenProcess`` +
   ``GetExitCodeProcess``，绝不使用会误杀进程的 ``os.kill(pid, 0)``；POSIX 才用
   ``os.kill(pid, 0)``）；
2. ``heartbeat_at + ttl_seconds < now``（进程还活着但心跳停摆）。

抢占会在原锁 ``meta_json`` 写入 ``reclaimed`` 审计，并在事务提交后尽力向原会话
投递一条 ``board_messages(kind='unblock')``，满足「抢占需写审计」红线。

跨会话 ownership 重叠
---------------------
``acquire(..., ownership=[...])`` 会与项目内其他活跃写锁记录的 ownership 比对，
命中重叠时**只返回 ``warnings``，不阻断**——是否继续由上层 Architect 决策。

分层：``core``（第 2 层）同步领域逻辑；API 通过 ``asyncio.to_thread`` 调用。
本模块不执行 subprocess、不读写磁盘，只访问 ``workspace_locks`` / ``board_messages``。
"""

from __future__ import annotations

import ctypes
import json
import os
import time
import uuid
from typing import Any, Iterable, Optional

from dev_swarm.core.db import SwarmDB

__all__ = [
    "DEFAULT_TTL_SECONDS",
    "LOCK_SCOPES",
    "LockConflict",
    "LockError",
    "LockManager",
    "pid_is_alive",
]

#: 未显式传 TTL 时的心跳有效期（秒）。Wave 内 Worker 默认 30s 心跳一次，留 4 倍余量。
DEFAULT_TTL_SECONDS = 120.0

LOCK_SCOPES: tuple[str, ...] = (
    "readonly_head",
    "isolated_worktree",
    "project_exclusive_write",
    "merge_queue",
)

_WRITE_SCOPES = {"isolated_worktree", "project_exclusive_write"}

# Windows OpenProcess 所需最小权限（不请求 VM_WRITE / CREATE_THREAD）。
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5


class LockError(RuntimeError):
    """带结构化错误码的锁异常（API 层映射 HTTP 响应）。"""

    def __init__(
        self,
        code: str,
        message: str,
        hint: str,
        *,
        status_code: int = 400,
        active: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = status_code
        self.active = active

    def to_detail(self) -> dict[str, Any]:
        detail: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "hint": self.hint,
        }
        if self.active:
            detail["active_lock"] = {
                key: self.active.get(key)
                for key in (
                    "id",
                    "project_id",
                    "session_id",
                    "lock_scope",
                    "resource_key",
                    "card_id",
                    "owner_pid",
                    "acquired_at",
                    "heartbeat_at",
                )
            }
        return detail


class LockConflict(LockError):
    """写锁冲突：调用方应返回 409，并展示 ``hint`` 引导用户只读加入/排队。"""

    def __init__(self, message: str, *, active: dict[str, Any]) -> None:
        super().__init__(
            "WORKSPACE_LOCK_CONFLICT",
            message,
            "请以只读模式加入，或等待当前写会话结束",
            status_code=409,
            active=active,
        )


# ---------------------------------------------------------------------------
# 进程存活检查
# ---------------------------------------------------------------------------


def pid_is_alive(pid: int) -> bool:
    """判断 pid 是否仍存活（跨平台，仅标准库）。

    Windows 的 ``os.kill(pid, 0)`` 会把信号 0 交给 ``TerminateProcess``，**可能真的
    杀掉目标进程**，因此这里必须用 ``OpenProcess``。无查询权限（ERROR_ACCESS_DENIED）
    说明进程存在，按存活处理，避免误抢占受保护进程的锁。
    """
    try:
        value = int(pid)
    except (TypeError, ValueError):
        return False
    if value <= 0:
        return False
    if os.name == "nt":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, value)
        if not handle:
            return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
        try:
            exit_code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return True  # 打不开退出码时保守视为存活，宁可不抢占
            return exit_code.value == _STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(value, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------


def _loads(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(str(raw))
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _normalize_ownership(items: Optional[Iterable[str]]) -> set[str]:
    normalized: set[str] = set()
    for item in items or ():
        text = str(item or "").strip().replace("\\", "/").lower().strip("/")
        if text:
            normalized.add(text)
    return normalized


def _now() -> float:
    return time.time()


# ---------------------------------------------------------------------------
# LockManager
# ---------------------------------------------------------------------------


class LockManager:
    """基于 ``workspace_locks`` 的会话锁门面（全部同步方法）。"""

    def __init__(self, db: SwarmDB) -> None:
        self._db = db

    # ---- 获取 ---------------------------------------------------------

    def acquire(
        self,
        session_id: str,
        scope: str,
        owner_pid: int,
        ttl_s: float = DEFAULT_TTL_SECONDS,
        *,
        project_id: str = "",
        resource_key: str = "",
        run_id: str = "",
        card_id: str = "",
        ownership: Optional[Iterable[str]] = None,
        meta: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """获取一把锁；冲突时抛 :class:`LockConflict`（409）。

        ``readonly_head`` 永不冲突；``isolated_worktree`` 仅在同一 ``card_id`` 被
        另一会话持有时冲突；``project_exclusive_write`` 与同项目任何其他写锁冲突。
        返回锁行（含 ``warnings`` / ``reclaimed`` / ``reused``）。
        """
        clean_scope = str(scope or "").strip()
        if clean_scope not in LOCK_SCOPES:
            raise LockError(
                "LOCK_SCOPE_INVALID",
                f"未知锁作用域：{clean_scope!r}",
                f"scope 只能是 {', '.join(LOCK_SCOPES)} 之一。",
            )
        session = self._db.get_session(session_id)
        if session is None:
            raise LockError(
                "SESSION_NOT_FOUND",
                f"会话不存在：{session_id}",
                "请先创建 SwarmSession，再申请工作区锁。",
                status_code=404,
            )
        resolved_project = str(project_id or session["project_id"])
        if resolved_project != str(session["project_id"]):
            raise LockError(
                "LOCK_PROJECT_MISMATCH",
                f"锁项目与会话项目不一致：{resolved_project} != {session['project_id']}",
                "请刷新会话状态后重试。",
            )
        ttl = max(0.0, float(ttl_s))
        key = str(resource_key or card_id or resolved_project).strip() or resolved_project
        timestamp = _now()
        new_meta: dict[str, Any] = dict(meta or {})
        own = _normalize_ownership(ownership)
        if own:
            new_meta["ownership"] = sorted(own)

        conflict_holder: Optional[dict[str, Any]] = None
        lock_id: str = ""
        reused = False
        reclaimed: list[dict[str, Any]] = []

        with self._db.tx() as conn:
            rows = conn.execute(
                "SELECT * FROM workspace_locks WHERE project_id = ? AND released_at IS NULL "
                "ORDER BY acquired_at ASC",
                (resolved_project,),
            ).fetchall()
            active: list[dict[str, Any]] = []
            for raw in rows:
                row = dict(raw)
                reason = self._expiry_reason(row, timestamp)
                if reason:
                    reclaimed_meta = _loads(row.get("meta_json"))
                    reclaimed_meta["reclaimed"] = {
                        "reason": reason,
                        "at": timestamp,
                        "by_session_id": session_id,
                    }
                    conn.execute(
                        "UPDATE workspace_locks SET released_at = ?, meta_json = ? WHERE id = ?",
                        (
                            timestamp,
                            json.dumps(reclaimed_meta, ensure_ascii=False, separators=(",", ":")),
                            row["id"],
                        ),
                    )
                    row["released_at"] = timestamp
                    row["meta_json"] = reclaimed_meta
                    reclaimed.append(row)
                    continue
                active.append(row)

            # 同会话同作用域同 card/resource 的重复 acquire 幂等复用。
            existing_id = ""
            for row in active:
                if (
                    str(row["session_id"]) == session_id
                    and str(row["lock_scope"]) == clean_scope
                    and str(row["resource_key"]) == key
                    and str(row.get("card_id") or "") == str(card_id or "")
                ):
                    existing_id = str(row["id"])
                    reused = True
                    break

            if not existing_id:
                conflict_holder = self._find_conflict(
                    active, clean_scope, session_id, card_id
                )
            if existing_id:
                lock_id = existing_id
            elif conflict_holder is None:
                lock_id = f"lock-{uuid.uuid4().hex[:8]}"
                conn.execute(
                    """
                    INSERT INTO workspace_locks (
                        id, project_id, session_id, run_id, card_id, lock_scope,
                        resource_key, acquired_at, heartbeat_at, owner_pid, ttl_seconds, meta_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        lock_id,
                        resolved_project,
                        session_id,
                        run_id,
                        card_id,
                        clean_scope,
                        key,
                        timestamp,
                        timestamp,
                        int(owner_pid),
                        ttl,
                        json.dumps(new_meta, ensure_ascii=False, separators=(",", ":")),
                    ),
                )
            else:
                lock_id = ""

        if conflict_holder is not None:
            raise LockConflict(
                "项目已有其他写会话持有互斥锁；本次未创建会话",
                active=conflict_holder,
            )

        # 审计在事务外投递：即使 board 写入失败也不回滚已生效的抢占（meta 已留痕）。
        for row in reclaimed:
            self._audit_reclaim(row, session_id)

        lock_row = self._get_lock(lock_id) if lock_id else None
        warnings = self._ownership_warnings(
            project_id=resolved_project,
            session_id=session_id,
            ownership=own,
            lock_id=lock_id,
        )
        return {
            **(lock_row or {}),
            "warnings": warnings,
            "reclaimed": [
                {"id": row["id"], "session_id": row["session_id"], "reason": "expired"}
                for row in reclaimed
            ],
            "reused": reused,
        }

    # ---- 续约 / 释放 / 查询 -------------------------------------------

    def heartbeat(
        self,
        session_id: str,
        lock_id: str = "",
        *,
        ttl_s: Optional[float] = None,
    ) -> int:
        """刷新心跳（可按 ``lock_id`` 或整个会话）；返回受影响行数。"""
        timestamp = _now()
        clauses = ["session_id = ?", "released_at IS NULL"]
        params: list[Any] = [session_id]
        if lock_id:
            clauses.append("id = ?")
            params.append(lock_id)
        sets = ["heartbeat_at = ?"]
        values: list[Any] = [timestamp]
        if ttl_s is not None:
            sets.append("ttl_seconds = ?")
            values.append(max(0.0, float(ttl_s)))
        with self._db.tx() as conn:
            cur = conn.execute(
                f"UPDATE workspace_locks SET {', '.join(sets)} WHERE {' AND '.join(clauses)}",
                values + params,
            )
            return int(cur.rowcount)

    def release(self, session_id: str, lock_id: str = "") -> int:
        """释放会话的锁；``lock_id`` 为空时释放该会话全部活跃锁（删除会话前调用）。"""
        clauses = ["session_id = ?", "released_at IS NULL"]
        params: list[Any] = [session_id]
        if lock_id:
            clauses.append("id = ?")
            params.append(lock_id)
        with self._db.tx() as conn:
            cur = conn.execute(
                f"UPDATE workspace_locks SET released_at = ? WHERE {' AND '.join(clauses)}",
                [_now(), *params],
            )
            return int(cur.rowcount)

    def release_all(self, session_id: str) -> int:
        """语义化别名：删除会话前必须调用。"""
        return self.release(session_id)

    def list(
        self,
        *,
        project_id: str = "",
        session_id: str = "",
        scope: str = "",
        active_only: bool = True,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if scope:
            clauses.append("lock_scope = ?")
            params.append(scope)
        if active_only:
            clauses.append("released_at IS NULL")
        sql = "SELECT * FROM workspace_locks"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY acquired_at ASC LIMIT ?"
        params.append(int(limit))
        with self._db._lock:  # 只读快照，与 DAL 共用连接锁
            rows = self._db._get_conn().execute(sql, params).fetchall()
        parsed: list[dict[str, Any]] = []
        for raw in rows:
            row = dict(raw)
            row["meta"] = _loads(row.pop("meta_json", "{}"))
            parsed.append(row)
        return parsed

    # ---- 内部 ---------------------------------------------------------

    @staticmethod
    def _expiry_reason(row: dict[str, Any], now: float) -> str:
        owner = int(row.get("owner_pid") or 0)
        if owner > 0 and not pid_is_alive(owner):
            return "owner_pid_dead"
        ttl = float(row.get("ttl_seconds") or 0.0)
        if ttl > 0:
            heartbeat = float(row.get("heartbeat_at") or 0.0)
            if now - heartbeat > ttl:
                return "heartbeat_expired"
        return ""

    @staticmethod
    def _find_conflict(
        active: list[dict[str, Any]],
        scope: str,
        session_id: str,
        card_id: str,
    ) -> Optional[dict[str, Any]]:
        for row in active:
            if str(row["session_id"]) == session_id:
                continue
            locked_scope = str(row["lock_scope"])
            if scope == "merge_queue" and locked_scope in ("merge_queue", "project_exclusive_write"):
                # 合并需要独占 base_branch；与另一个合并或直写会话互斥。
                return row
            if scope == "project_exclusive_write" and locked_scope in (
                _WRITE_SCOPES | {"merge_queue"}
            ):
                # SQL 已按 project_id 过滤，同项目任何其他写锁都阻断全局独占写。
                return row
            if (
                scope == "isolated_worktree"
                and locked_scope == "isolated_worktree"
                and card_id
                and str(row.get("card_id") or "") == card_id
            ):
                return row
        return None

    def _get_lock(self, lock_id: str) -> Optional[dict[str, Any]]:
        if not lock_id:
            return None
        with self._db._lock:
            row = (
                self._db._get_conn()
                .execute("SELECT * FROM workspace_locks WHERE id = ?", (lock_id,))
                .fetchone()
            )
        if row is None:
            return None
        data = dict(row)
        data["meta"] = _loads(data.pop("meta_json", "{}"))
        return data

    def _ownership_warnings(
        self,
        *,
        project_id: str,
        session_id: str,
        ownership: set[str],
        lock_id: str,
    ) -> list[dict[str, Any]]:
        if not ownership:
            return []
        warnings: list[dict[str, Any]] = []
        for row in self.list(project_id=project_id, active_only=True):
            if str(row["session_id"]) == session_id or str(row["id"]) == lock_id:
                continue
            if str(row["lock_scope"]) not in _WRITE_SCOPES:
                continue
            other = _normalize_ownership(row.get("meta", {}).get("ownership") or [])
            overlap = sorted(ownership & other)
            if overlap:
                warnings.append(
                    {
                        "code": "OWNERSHIP_OVERLAP",
                        "lock_id": row["id"],
                        "session_id": row["session_id"],
                        "lock_scope": row["lock_scope"],
                        "resource_key": row["resource_key"],
                        "overlapping": overlap,
                    }
                )
        return warnings

    def _audit_reclaim(self, row: dict[str, Any], by_session: str) -> None:
        """向原会话投递 unblock 审计；失败不让锁操作回滚。"""
        target_session = str(row.get("session_id") or "")
        if not target_session:
            return
        try:
            self._db.post_message(
                session_id=target_session,
                author="system",
                kind="unblock",
                body=(
                    f"检测到僵尸锁 {row['id']}（{row['lock_scope']}）已被会话 "
                    f"{by_session} 安全抢占，请重新评估当前工作区状态。"
                ),
                run_id=str(row.get("run_id") or ""),
                card_id=str(row.get("card_id") or ""),
                thread_id=str(row.get("card_id") or "session"),
                meta={
                    "event": "workspace_lock.reclaimed",
                    "lock_id": row["id"],
                    "reclaimed_by": by_session,
                    "reason": _loads(row.get("meta_json")).get("reclaimed", {}).get("reason", ""),
                },
            )
        except Exception:  # noqa: BLE001 - 审计失败不能破坏锁语义
            return
