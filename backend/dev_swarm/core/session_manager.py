"""SwarmSession 生命周期与聚合快照（P2-05）。

本模块把三件事编排在一起，API 层只做 HTTP 映射：

1. **按 ``workspace_mode`` 分流创建**（02 §2.2 会话隔离）：
   - ``readonly_head``：只读 HEAD，无需加锁，可无限并行；
   - ``isolated_worktree``：Git 项目创建短路径 Worktree + junction 复用依赖，
     再加 ``isolated_worktree`` 锁（同 card 双写冲突）；
   - ``direct_workspace``：**仅 plain 项目**，先拿 ``project_exclusive_write``
     全局互斥锁；拿不到抛 :class:`dev_swarm.core.lock_manager.LockConflict`
     （API 映射 409）。
2. **删除会话的固定顺序**：释放该会话全部锁 → 删除 Worktree → 删除 DB 行。
   任一步失败都抛结构化异常并保留会话记录，绝不静默吞掉。
3. **``GET /sessions/{id}/snapshot``**：Project → Session → Run → Wave → Card
   完整树 + ``since_seq`` 之后的 board 消息，供前端校准。

分层：``core`` 同步领域逻辑；API 通过 ``asyncio.to_thread`` 调用。
"""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path
from typing import Any, Iterable, Optional

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.lock_manager import DEFAULT_TTL_SECONDS, LockManager, LockError
from dev_swarm.core.project_manager import probe
from dev_swarm.core.snapshot_backup import SnapshotBackup
from dev_swarm.core.worktree import WorktreeError, WorktreeManager
from dev_swarm.storage.paths import AppPaths

__all__ = [
    "SESSION_STATUSES",
    "SessionError",
    "SessionManager",
]

#: 会话状态徽章集合（03 §2.2 SessionListItem 与 DB status 对齐）。
SESSION_STATUSES: tuple[str, ...] = (
    "active",
    "planning",
    "blocked",
    "paused",
    "done",
    "idle",
    "archived",
)

_WORKSPACE_MODES = {"readonly_head", "isolated_worktree", "direct_workspace"}

#: 快照 / 跨会话摘要的最大字符数（05 P2-07：只给 ≤120 字摘要）。
TURN_EXCERPT_CHARS = 120


class SessionError(RuntimeError):
    """带结构化错误码的会话异常（API 映射 HTTP 状态）。"""

    def __init__(
        self,
        code: str,
        message: str,
        hint: str,
        *,
        status_code: int = 400,
        detail: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = status_code
        self.detail = detail

    def to_detail(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "hint": self.hint,
        }
        if self.detail:
            payload.update(self.detail)
        return payload


class SessionManager:
    """会话 CRUD + Worktree + 锁 + 快照聚合（全部同步方法）。"""

    def __init__(
        self,
        db: Optional[SwarmDB] = None,
        paths: Optional[AppPaths] = None,
        *,
        db_path: str | os.PathLike[str] | None = None,
    ) -> None:
        self._paths = paths or AppPaths()
        if db is not None:
            self._db = db
            self._owns_db = False
        else:
            self._db = SwarmDB(Path(db_path) if db_path is not None else self._paths.db_path)
            self._owns_db = True
        self._locks = LockManager(self._db)
        self._worktrees = WorktreeManager(self._paths)
        self._snapshots = SnapshotBackup(self._paths)

    # ---- 生命周期 -----------------------------------------------------

    def __enter__(self) -> "SessionManager":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_db:
            self._db.close()

    @property
    def db(self) -> SwarmDB:
        return self._db

    @property
    def paths(self) -> AppPaths:
        return self._paths

    @property
    def worktrees(self) -> WorktreeManager:
        return self._worktrees

    # ---- 查询 ---------------------------------------------------------

    def list_sessions(
        self, project_id: str, *, include_archived: bool = True, limit: int = 200
    ) -> list[dict[str, Any]]:
        project = self._require_project(project_id)
        return self._db.list_sessions(
            str(project["id"]), include_archived=include_archived, limit=limit
        )

    def get_session(self, session_id: str) -> dict[str, Any]:
        session = self._db.get_session(session_id)
        if session is None:
            raise SessionError(
                "SESSION_NOT_FOUND",
                f"会话不存在：{session_id}",
                "请刷新左侧会话列表；若已被删除，请新建一个 Swarm 对话。",
                status_code=404,
            )
        return session

    # ---- 创建 ---------------------------------------------------------

    def create_session(
        self,
        project_id: str,
        *,
        title: str = "新 Swarm 对话",
        workspace_mode: str = "isolated_worktree",
        base_branch: str = "",
        session_branch: str = "",
        base_commit: str = "",
        parent_session_id: str = "",
        forked_from_turn_id: str = "",
        forked_from_wave: int | None = None,
        owner_pid: Optional[int] = None,
        ttl_s: float = DEFAULT_TTL_SECONDS,
        ownership: Optional[Iterable[str]] = None,
        run_id: str = "",
        card_id: str = "",
    ) -> dict[str, Any]:
        """按工作模式创建会话；``direct_workspace`` 冲突时抛 ``LockConflict``。"""
        project = self._require_project(project_id)
        mode = str(workspace_mode or "isolated_worktree").strip()
        if mode not in _WORKSPACE_MODES:
            raise SessionError(
                "SESSION_MODE_INVALID",
                f"不支持的 workspace_mode：{mode!r}",
                "请选择 isolated_worktree（推荐）/ readonly_head / direct_workspace。",
            )
        clean_title = str(title or "").strip() or "新 Swarm 对话"
        if len(clean_title) > 200:
            raise SessionError(
                "SESSION_TITLE_TOO_LONG",
                "会话标题超过 200 字符",
                "请把标题控制在 200 字符内，详细需求写进首条消息。",
            )
        if mode == "direct_workspace" and str(project.get("vcs_type")) != "plain":
            raise SessionError(
                "SESSION_MODE_INVALID",
                "direct_workspace 只适用于非 Git 项目",
                "Git 项目请使用 isolated_worktree，以分支隔离避免互相踩踏。",
            )
        if mode == "isolated_worktree" and str(project.get("vcs_type")) != "git":
            raise SessionError(
                "SESSION_MODE_INVALID",
                "非 Git 项目无法创建 Worktree",
                "已有非 Git 项目请使用 direct_workspace（独占写）或 readonly_head（只读）。",
            )

        root = str(project["root_path"])
        status = probe(root) if Path(root).is_dir() else {}
        session_id = f"sess-{uuid.uuid4().hex[:8]}"
        resolved_base = str(base_branch or project.get("default_base_branch") or "").strip()
        base_sha = str(base_commit or status.get("head_sha") or "").strip()
        worktree_created = False
        lock_id = ""
        warnings: list[dict[str, Any]] = []

        record = self._db.create_session(
            project_id=str(project["id"]),
            session_id=session_id,
            title=clean_title,
            workspace_mode=mode,
            worktree_path=root if mode in ("readonly_head", "direct_workspace") else "",
            session_branch="",
            base_branch=resolved_base,
            base_commit_sha=base_sha,
            head_commit_sha=base_sha,
            parent_session_id=str(parent_session_id or ""),
            forked_from_turn_id=str(forked_from_turn_id or ""),
            forked_from_wave=forked_from_wave,
        )
        try:
            if mode == "isolated_worktree":
                info = self._worktrees.create(
                    project, session_id, base_commit or resolved_base, session_branch
                )
                worktree_created = True
                self._worktrees.link_deps(root, info["worktree_path"])
                self._db.update_session(
                    session_id,
                    worktree_path=str(info["worktree_path"]),
                    session_branch=str(info["branch"]),
                    base_branch=resolved_base or str(info["base_branch"]),
                    base_commit_sha=str(info["head_sha"]),
                    head_commit_sha=str(info["head_sha"]),
                )
                lock = self._locks.acquire(
                    session_id,
                    "isolated_worktree",
                    int(owner_pid or os.getpid()),
                    ttl_s,
                    project_id=str(project["id"]),
                    resource_key=str(project["id"]),
                    run_id=run_id,
                    card_id=card_id,
                    ownership=ownership,
                )
                lock_id = str(lock.get("id") or "")
                warnings = list(lock.get("warnings") or [])
            elif mode == "direct_workspace":
                # 05 P2-05 防敷衍红线：非 Git 写会话必须先拿到项目级互斥锁。
                lock = self._locks.acquire(
                    session_id,
                    "project_exclusive_write",
                    int(owner_pid or os.getpid()),
                    ttl_s,
                    project_id=str(project["id"]),
                    resource_key=str(project["id"]),
                    run_id=run_id,
                    card_id=card_id,
                    ownership=ownership,
                )
                lock_id = str(lock.get("id") or "")
                warnings = list(lock.get("warnings") or [])
                self._db.update_session(
                    session_id,
                    worktree_path=root,
                    base_branch=resolved_base,
                    base_commit_sha=base_sha,
                    head_commit_sha=base_sha,
                )
            else:  # readonly_head：只读共享，无需锁
                self._db.update_session(
                    session_id,
                    worktree_path=root,
                    session_branch=str(status.get("current_branch") or ""),
                    base_branch=resolved_base,
                    base_commit_sha=base_sha,
                    head_commit_sha=base_sha,
                )
        except LockError:
            self._rollback_create(project, session_id, worktree_created)
            raise
        except WorktreeError as exc:
            self._rollback_create(project, session_id, worktree_created)
            raise SessionError(
                exc.code,
                exc.message,
                exc.hint,
                status_code=exc.status_code,
                detail={"session_created": False},
            ) from exc
        except Exception:
            self._rollback_create(project, session_id, worktree_created)
            raise

        final = self._db.get_session(session_id) or record
        final["warnings"] = warnings
        final["lock_id"] = lock_id
        return final

    # ---- 更新 / 删除 --------------------------------------------------

    def update_session(
        self,
        session_id: str,
        *,
        title: Optional[str] = None,
        status: Optional[str] = None,
        archived: Optional[bool] = None,
    ) -> dict[str, Any]:
        self.get_session(session_id)
        fields: dict[str, Any] = {}
        if title is not None:
            clean = str(title).strip()
            if not clean:
                raise SessionError(
                    "SESSION_TITLE_INVALID", "会话标题不能为空", "请输入 1~200 字符的标题。"
                )
            if len(clean) > 200:
                raise SessionError(
                    "SESSION_TITLE_TOO_LONG", "会话标题超过 200 字符", "请缩短标题后重试。"
                )
            fields["title"] = clean
        if status is not None:
            clean_status = str(status).strip()
            if clean_status not in SESSION_STATUSES:
                raise SessionError(
                    "SESSION_STATUS_INVALID",
                    f"非法会话状态：{clean_status!r}",
                    f"status 只能是 {', '.join(SESSION_STATUSES)} 之一。",
                )
            fields["status"] = clean_status
        if archived is not None:
            fields["archived_at"] = float(time.time()) if archived else None
        updated = self._db.update_session(session_id, **fields) if fields else self.get_session(session_id)
        if updated is None:
            raise SessionError(
                "SESSION_NOT_FOUND", f"会话不存在：{session_id}", "请刷新会话列表。", status_code=404
            )
        return updated

    def delete_session(self, session_id: str) -> dict[str, Any]:
        """释放锁 → 删除 Worktree → 删除 DB 行；失败保留记录并返回结构化错误。"""
        session = self.get_session(session_id)
        project = self._db.get_project(str(session["project_id"]))
        if project is None:
            raise SessionError(
                "PROJECT_NOT_FOUND",
                f"会话所属项目不存在：{session['project_id']}",
                "项目记录可能已被移除；请刷新列表后重试。",
                status_code=404,
            )

        # 1) 先释放所有锁（即使后续 Worktree 删除失败也不让锁悬挂）。
        locks_released = self._locks.release_all(session_id)

        # 2) 再删 Worktree（仅 isolated_worktree 有真实隔离目录）。
        worktree_removed = False
        worktree_path = str(session.get("worktree_path") or "")
        if str(session.get("workspace_mode")) == "isolated_worktree" and worktree_path:
            try:
                self._worktrees.remove(project, session_id, worktree_path=worktree_path)
                worktree_removed = True
            except WorktreeError as exc:
                raise SessionError(
                    "SESSION_WORKTREE_REMOVE_FAILED",
                    f"Worktree 删除失败，会话记录已保留：{exc.message}",
                    "请关闭占用该目录的终端/编辑器后重试删除；会话与锁状态未被静默丢弃。",
                    status_code=409,
                    detail={
                        "session_id": session_id,
                        "worktree_path": worktree_path,
                        "locks_released": locks_released,
                        "worktree_removed": False,
                    },
                ) from exc

        # 3) 最后删 DB 行（外键级联清理 runs/waves/cards/board/...）。
        deleted = self._db.delete_session(session_id)
        if deleted is None:
            raise SessionError(
                "SESSION_DELETE_FAILED",
                f"会话删除失败：{session_id}",
                "记录可能已被其他操作删除；请刷新列表确认。",
                status_code=409,
                detail={"locks_released": locks_released, "worktree_removed": worktree_removed},
            )
        return {
            "id": session_id,
            "deleted": True,
            "locks_released": locks_released,
            "worktree_removed": worktree_removed,
            "worktree_path": worktree_path,
        }

    # ---- 聚合快照 -----------------------------------------------------

    def snapshot_tree(self, session_id: str, *, since_seq: int = 0) -> dict[str, Any]:
        """Project → Session → Run → Wave → Card 完整树 + 摘要化 turn / 锚点 / 记忆。

        P2-07 硬约束：``turns`` 只给 ``seq`` / 角色 / ≤120 字摘要，**绝不**返回
        ``chat_turns.content`` 正文；前端需要全文时按需拉取单条消息。
        """
        session = self.get_session(session_id)
        project = self._db.get_project(str(session["project_id"]))
        if project is None:
            raise SessionError(
                "PROJECT_NOT_FOUND",
                f"会话所属项目不存在：{session['project_id']}",
                "请刷新项目列表。",
                status_code=404,
            )
        since = max(0, int(since_seq or 0))
        runs: list[dict[str, Any]] = []
        for run in self._db.list_runs(session_id, limit=100):
            cards = self._db.list_cards(session_id, run_id=str(run["id"]), limit=10_000)
            # 看板「依据 N」：一次聚合查询填到每张卡上（原来恒为 0）。
            evidence_counts = self._db.evidence_counts(session_id, run_id=str(run["id"]))
            for card in cards:
                card["evidence_count"] = evidence_counts.get(str(card.get("id")), 0)
            wave_rows = {int(row["wave"]): row for row in self._db.list_waves(session_id, str(run["id"]))}
            by_wave: dict[int, list[dict[str, Any]]] = {}
            for card in cards:
                by_wave.setdefault(int(card["wave"]), []).append(card)
            waves: list[dict[str, Any]] = []
            for wave_no in sorted(set(wave_rows) | set(by_wave)):
                row = wave_rows.get(wave_no)
                waves.append(
                    {
                        "wave": wave_no,
                        "status": str((row or {}).get("status") or "unknown"),
                        "advance_claimed": bool((row or {}).get("advance_claimed") or 0),
                        "created_at": (row or {}).get("created_at"),
                        "updated_at": (row or {}).get("updated_at"),
                        "cards": by_wave.get(wave_no, []),
                    }
                )
            run_payload = dict(run)
            run_payload["waves"] = waves
            runs.append(run_payload)
        messages = self._db.list_messages(session_id, since_seq=since, limit=500)

        turns = [
            self._turn_summary(turn) for turn in self._db.list_recent_turns(session_id, limit=50)
        ]
        anchors = self._anchor_overview(session_id)
        memory = self._memory_partitions(session_id)
        return {
            "project": project,
            "session": session,
            "runs": runs,
            "messages": messages,
            "since_seq": since,
            "snapshot_seq": self._db.max_board_seq(session_id),
            "turns": turns,
            "anchors": anchors,
            "memory": memory,
        }

    @staticmethod
    def _turn_summary(turn: dict[str, Any]) -> dict[str, Any]:
        """只暴露摘要：超过 120 字截断并标记 ``truncated``（P2-07）。"""
        clean = " ".join(str(turn.get("content") or "").split())
        return {
            "seq": int(turn.get("seq") or 0),
            "role": str(turn.get("role") or ""),
            "excerpt": clean[:TURN_EXCERPT_CHARS],
            "truncated": len(clean) > TURN_EXCERPT_CHARS,
        }

    def _anchor_overview(self, session_id: str) -> dict[str, Any]:
        rows = self._db.list_anchors(session_id, limit=5_000)
        counts = {"fresh": 0, "stale": 0, "missing": 0, "unknown": 0}
        items: list[dict[str, Any]] = []
        for row in rows:
            status = str(row.get("status") or "fresh")
            if status in counts:
                counts[status] += 1
            items.append(
                {
                    "target_path": str(row.get("target_path") or ""),
                    "workspace_key": str(row.get("workspace_key") or "session"),
                    "anchor_type": str(row.get("anchor_type") or ""),
                    "status": status,
                    "stale_reason": str(row.get("stale_reason") or ""),
                }
            )
        return {**counts, "total": len(rows), "items": items}

    def _memory_partitions(self, session_id: str) -> dict[str, list[dict[str, Any]]]:
        partitions: dict[str, list[dict[str, Any]]] = {
            "pinned_fact": [],
            "decision": [],
            "open_question": [],
            "evidence_ledger": [],
        }
        for row in self._db.list_memory(session_id, limit=2_000):
            category = str(row.get("category") or "")
            if category not in partitions:
                continue
            partitions[category].append(
                {
                    "id": str(row.get("id") or ""),
                    "title": str(row.get("title") or ""),
                    "content": str(row.get("content") or ""),
                    "status": str(row.get("status") or "active"),
                    "pinned_by_user": bool(row.get("pinned_by_user")),
                    "source_role": str(row.get("source_role") or ""),
                    "created_at": float(row.get("created_at") or 0.0),
                }
            )
        return partitions

    # ---- 内部 ---------------------------------------------------------

    def _require_project(self, project_id: str) -> dict[str, Any]:
        project = self._db.get_project(project_id)
        if project is None:
            raise SessionError(
                "PROJECT_NOT_FOUND",
                f"项目不存在：{project_id}",
                "请刷新左侧项目列表；若项目已被移除，请重新添加文件夹。",
                status_code=404,
            )
        return project

    def _rollback_create(
        self, project: dict[str, Any], session_id: str, worktree_created: bool
    ) -> None:
        """创建失败时逆序清理：锁 → Worktree → DB 行；每步都尽力而为。"""
        try:
            self._locks.release_all(session_id)
        except Exception:  # noqa: BLE001
            pass
        if worktree_created:
            try:
                self._worktrees.remove(project, session_id)
            except Exception:  # noqa: BLE001 - 原异常优先，清理失败留待孤儿扫描
                pass
        try:
            self._db.delete_session(session_id)
        except Exception:  # noqa: BLE001
            pass
