"""会话 Fork、显式跨会话只读引用与全量 Snapshot 的领域逻辑（P2-07）。

本模块只做两件「恢复原语」，都遵守 05 P2-07 的两条防敷衍红线：

1. **Fork 是干净起点，不是对话复制**
   :meth:`SessionForker.fork` 只继承检查点（``from_turn_id`` / ``from_wave``）
   **之前**的 ``Pinned Facts`` / ``Active Decisions`` / ``Open Questions``；
   ``chat_turns`` 一条都不复制（新会话必须从 0 轮开始）。新会话在源会话
   当前真实 ``HEAD`` 上创建 ``swarm/<new_sess_8>`` 分支与新 Worktree。
   继承的 ``context_anchors`` 立即按**最新文件状态**重算 sha256：
   未变 → ``fresh``，变了 → ``stale`` + ``fork: file changed since checkpoint``，
   已删除 → ``missing``，源锚点**没有基线哈希** → ``unknown``
   （``stale_reason='no baseline hash'``，并把 grounding 拖成 ``degraded``）。
   绝不把旧快照伪装成新鲜事实。

2. **跨会话读取必须显式声明引用**
   :meth:`SessionForker.create_reference` 在 ``session_references`` 落一条
   **摘要快照**（相对路径 + sha256 + 前 40 行片段 + 生成时间），不复制消息流；
   :meth:`SessionForker.list_references` 每次 GET 都做惰性校验，源文件变化即
   ``status='stale'``。跨项目引用一律 ``403 CROSS_PROJECT_REFERENCE_DENIED``；
   未声明引用就读他会话消息一律 ``403 REFERENCE_NOT_DECLARED``
   （见 :meth:`SessionForker.read_external_turns`），不存在隐式读取路径。

字段语义（与 ``session_references`` 表一致）：

- ``target_session_id`` = **被引用**的会话（外部事实来源）；
- ``source_session_id`` = **声明引用**的会话（读取方 / consumer）。

分层：``core`` 同步领域逻辑，不 ``await``、不碰 ``api``；git 调用统一走
:class:`dev_swarm.core.worktree.WorktreeManager`。
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.session_manager import (
    TURN_EXCERPT_CHARS,
    SessionError,
    SessionManager,
)
from dev_swarm.core.worktree import WorktreeError

__all__ = [
    "FORK_STALE_REASON_CHANGED",
    "FORK_STALE_REASON_MISSING",
    "FORK_STALE_REASON_NO_BASELINE",
    "INHERITED_MEMORY_CATEGORIES",
    "ReferenceError",
    "SessionForker",
    "TURN_EXCERPT_CHARS",
]

#: 继承的记忆分区：只要这三类；``evidence_ledger`` 是证据台账，不跨会话搬运。
INHERITED_MEMORY_CATEGORIES: tuple[str, ...] = ("pinned_fact", "decision", "open_question")

#: Fork 重锚的固定原因串（测试与前端都按此断言，不要改写）。
FORK_STALE_REASON_CHANGED = "fork: file changed since checkpoint"
FORK_STALE_REASON_MISSING = "fork: file missing at fork"
#: 源锚点没有基线 ``content_sha256``：无从判断新鲜度，只能 ``unknown``（拖累 grounding）。
FORK_STALE_REASON_NO_BASELINE = "no baseline hash"

_REF_TYPE_FILE_SNAPSHOT = "file_snapshot"
_MAX_REFERENCE_PATHS = 100
_EXCERPT_LINES = 40
_EXCERPT_MAX_CHARS = 4_000
_CHUNK = 1024 * 1024


class ReferenceError(SessionError):
    """引用相关错误（沿用 ``SessionError`` 的 HTTP 映射）。"""


@dataclass(frozen=True)
class _Checkpoint:
    """检查点：时间水位 + （可选）turn 序号。"""

    from_turn_id: str = ""
    from_wave: Optional[int] = None
    cutoff_ts: Optional[float] = None
    turn_seq: Optional[int] = None

    def accept_created_at(self, created_at: Any) -> bool:
        if self.cutoff_ts is None:
            return True
        try:
            value = float(created_at)
        except (TypeError, ValueError):
            return False
        return value <= self.cutoff_ts + 1e-9

    def accept_memory(self, item: dict[str, Any]) -> bool:
        """记忆条目是否「在检查点之前」。

        **主路径**用单调序号（``source_turn_seq`` = 写入时该会话的
        ``MAX(chat_turns.seq)``）：

        - ``seq < checkpoint.turn_seq`` → 属于更早的 turn 窗口，继承；
        - ``seq > checkpoint.turn_seq`` → 属于检查点之后的 turn，**拒绝**
          （Windows 上 ``time.time()`` 粒度约 15.6ms，同一时钟 tick 内这些条目
          的 ``created_at`` 会与检查点完全相等，旧 ``created_at <= cutoff``
          会把它们错误继承——这正是本列存在的原因）；
        - ``seq == checkpoint.turn_seq`` → 同一个 turn 窗口，用时间戳 tie-break
          （``<= cutoff``）：窗口内晚于检查点写的条目仍按旧规则排除；
        - ``seq`` 为 NULL 的旧数据 → 回落时间戳，且**严格小于**（相等不算）。
        """
        raw_seq = item.get("source_turn_seq")
        if self.turn_seq is not None and raw_seq is not None:
            try:
                seq = int(raw_seq)
            except (TypeError, ValueError):
                return False
            if seq < int(self.turn_seq):
                return True
            if seq > int(self.turn_seq):
                return False
            # 同一 turn 窗口：时间戳相等视为「不晚于检查点」，可继承。
            return self.accept_created_at(item.get("created_at"))
        if self.cutoff_ts is None:
            return True
        raw_created = item.get("created_at")
        if raw_created is None:
            return False
        try:
            value = float(raw_created)
        except (TypeError, ValueError):
            return False
        return value < self.cutoff_ts


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _excerpt(path: Path, lines: int = _EXCERPT_LINES) -> str:
    """读取前 ``lines`` 行作为只读摘要（不复制整文件）。"""
    collected: list[str] = []
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for index, line in enumerate(handle):
            if index >= lines:
                break
            collected.append(line.rstrip("\r\n"))
    text = "\n".join(collected)
    if len(text) > _EXCERPT_MAX_CHARS:
        text = text[:_EXCERPT_MAX_CHARS]
    return text


def _summarize(text: Any, limit: int = TURN_EXCERPT_CHARS) -> str:
    clean = " ".join(str(text or "").split())
    return clean[:limit]


def _relativize(raw: Any, *roots: str) -> str:
    """把锚点/引用路径归一成相对某工作区根的 POSIX 路径；无法归属返回空串。"""
    text = str(raw or "").strip().replace("\\", "/")
    if not text:
        return ""
    candidate = Path(text)
    if candidate.is_absolute():
        for root in roots:
            if not str(root or "").strip():
                continue
            try:
                return candidate.resolve().relative_to(Path(root).resolve()).as_posix()
            except (ValueError, OSError):
                continue
        return ""
    while text.startswith("./"):
        text = text[2:]
    return text


def _safe_join(root: Any, relative: str) -> Path:
    if not str(root or "").strip():
        raise ReferenceError(
            "REFERENCE_WORKSPACE_MISSING",
            "引用目标工作区为空",
            "请确认被引用会话的项目根/Worktree 仍然存在后重试。",
            status_code=409,
        )
    base = Path(str(root or "")).resolve()
    target = (base / relative).resolve()
    if target != base and not target.is_relative_to(base):
        raise ReferenceError(
            "REFERENCE_PATH_INVALID",
            f"引用路径逃逸出工作区：{relative}",
            "paths 只能是项目/会话工作区内的相对路径，禁止 ../ 或绝对路径越界。",
            status_code=400,
        )
    return target


class SessionForker:
    """Fork + 跨会话引用的唯一门面（同步，供 API 用 ``asyncio.to_thread`` 调用）。"""

    def __init__(self, manager: SessionManager) -> None:
        self._manager = manager
        self._db: SwarmDB = manager.db
        self._worktrees = manager.worktrees

    # ------------------------------------------------------------------
    # Fork
    # ------------------------------------------------------------------

    def fork(
        self,
        source_session_id: str,
        *,
        from_turn_id: Optional[str] = None,
        from_wave: Optional[int] = None,
        title: Optional[str] = None,
        inherit_memory: bool = True,
    ) -> dict[str, Any]:
        """从检查点派生新会话；返回新会话记录 + ``fork`` 统计。"""
        source = self._manager.get_session(source_session_id)
        project = self._db.get_project(str(source["project_id"]))
        if project is None:
            raise SessionError(
                "PROJECT_NOT_FOUND",
                f"会话所属项目不存在：{source['project_id']}",
                "请刷新项目列表后重试。",
                status_code=404,
            )

        checkpoint = self._resolve_checkpoint(source, from_turn_id, from_wave)
        source_root = self._workspace_root(source, project)

        # ---- 1) 新工作区：基于源会话**当前真实 HEAD** -----------------
        source_mode = str(source.get("workspace_mode") or "")
        head_sha = ""
        workspace_mode = "readonly_head"
        base_commit = ""
        if source_mode == "isolated_worktree":
            source_wt = str(source.get("worktree_path") or "")
            if not source_wt or not Path(source_wt).is_dir():
                raise SessionError(
                    "FORK_SOURCE_WORKSPACE_MISSING",
                    f"源会话 Worktree 不存在，无法基于其 HEAD 派生：{source_wt or '(空)'}",
                    "请先在源会话重新打开/重建 Worktree，或新建干净会话。",
                    status_code=409,
                )
            try:
                head_sha = self._worktrees.head_sha(source_wt)
            except WorktreeError as exc:
                raise SessionError(
                    exc.code, exc.message, exc.hint, status_code=exc.status_code
                ) from exc
            workspace_mode = "isolated_worktree"
            base_commit = head_sha

        clean_title = str(title or "").strip()
        if not clean_title:
            clean_title = f"{source['title']} · Fork"[:200]

        try:
            created = self._manager.create_session(
                str(project["id"]),
                title=clean_title,
                workspace_mode=workspace_mode,
                base_branch=str(source.get("base_branch") or ""),
                base_commit=base_commit,
                parent_session_id=str(source["id"]),
                forked_from_turn_id=checkpoint.from_turn_id,
                forked_from_wave=checkpoint.from_wave,
            )
        except (SessionError, WorktreeError):
            raise
        new_session_id = str(created["id"])

        try:
            memory_counts = (
                self._inherit_memory(source, new_session_id, checkpoint)
                if inherit_memory
                else {category: 0 for category in INHERITED_MEMORY_CATEGORIES}
            )
            anchor_stats = self._inherit_anchors(
                source, project, new_session_id, checkpoint, source_root
            )
            self._db.refresh_session_grounding(new_session_id)
        except Exception:
            # 任何继承步骤失败都回滚新会话（含 Worktree / 锁），不留半成品。
            try:
                self._manager.delete_session(new_session_id)
            except Exception:  # noqa: BLE001 - 原异常优先
                pass
            raise

        record = self._manager.get_session(new_session_id)
        if record is None:  # pragma: no cover - 刚创建即消失属于严重故障
            raise SessionError(
                "FORK_SESSION_LOST",
                f"Fork 后新会话记录丢失：{new_session_id}",
                "数据库可能被外部清理；请重试并检查数据目录完整性。",
                status_code=500,
            )
        record["fork"] = {
            "source_session_id": str(source["id"]),
            "checkpoint": {
                "from_turn_id": checkpoint.from_turn_id,
                "from_wave": checkpoint.from_wave,
                "cutoff_ts": checkpoint.cutoff_ts,
                "turn_seq": checkpoint.turn_seq,
            },
            "source_head_sha": head_sha,
            "new_branch": str(record.get("session_branch") or ""),
            "workspace_mode": workspace_mode,
            "memory": memory_counts,
            "anchors": anchor_stats,
            "chat_turns": 0,
        }
        return record

    def _resolve_checkpoint(
        self,
        source: dict[str, Any],
        from_turn_id: Optional[str],
        from_wave: Optional[int],
    ) -> _Checkpoint:
        turn_id = str(from_turn_id or "").strip()
        if turn_id and from_wave is not None:
            raise SessionError(
                "FORK_CHECKPOINT_CONFLICT",
                "from_turn_id 与 from_wave 只能二选一",
                "请选择「从此消息 Fork」或「从此 Wave 结算点 Fork」其中一个检查点。",
                status_code=400,
            )
        if turn_id:
            turn = self._db.get_turn(str(source["id"]), turn_id)
            if turn is None:
                raise SessionError(
                    "FORK_TURN_NOT_FOUND",
                    f"检查点 turn 不属于该会话：{turn_id}",
                    "请刷新对话流，确认该消息仍在当前会话中，再重新 Fork。",
                    status_code=404,
                )
            return _Checkpoint(
                from_turn_id=turn_id,
                cutoff_ts=float(turn["created_at"]),
                turn_seq=int(turn["seq"]),
            )
        if from_wave is not None:
            try:
                wave_no = int(from_wave)
            except (TypeError, ValueError) as exc:
                raise SessionError(
                    "FORK_WAVE_INVALID",
                    f"非法的 from_wave：{from_wave!r}",
                    "from_wave 必须是正整数 Wave 序号。",
                    status_code=400,
                ) from exc
            if wave_no < 1:
                raise SessionError(
                    "FORK_WAVE_INVALID",
                    f"非法的 from_wave：{wave_no}",
                    "from_wave 必须是正整数 Wave 序号。",
                    status_code=400,
                )
            for run in self._db.list_runs(str(source["id"]), limit=100):
                for row in self._db.list_waves(str(source["id"]), str(run["id"])):
                    if int(row["wave"]) == wave_no:
                        # Wave 结算点用「该 Wave 最后一次状态更新时间」作为水位。
                        cutoff = row.get("updated_at") or row.get("created_at")
                        return _Checkpoint(
                            from_wave=wave_no,
                            cutoff_ts=float(cutoff) if cutoff is not None else None,
                        )
            raise SessionError(
                "FORK_WAVE_NOT_FOUND",
                f"检查点 Wave 不属于该会话：wave {wave_no}",
                "请刷新 Wave 时间线，选择该会话真实存在的 Wave 结算点。",
                status_code=404,
            )
        return _Checkpoint()

    def _inherit_memory(
        self, source: dict[str, Any], new_session_id: str, checkpoint: _Checkpoint
    ) -> dict[str, int]:
        """只复制检查点之前的三类结构化记忆；新会话 ``chat_turns`` 保持 0。"""
        excluded_turns: set[str] = set()
        if checkpoint.turn_seq is not None:
            excluded_turns = self._db.list_turn_ids_after_seq(
                str(source["id"]), checkpoint.turn_seq
            )
        counts = {category: 0 for category in INHERITED_MEMORY_CATEGORIES}
        for item in self._db.list_memory(str(source["id"]), limit=5_000):
            category = str(item.get("category") or "")
            if category not in INHERITED_MEMORY_CATEGORIES:
                continue
            if str(item.get("status") or "") != "active":
                continue
            if not checkpoint.accept_memory(item):
                continue
            source_turn = str(item.get("source_turn_id") or "")
            if source_turn and source_turn in excluded_turns:
                continue
            self._db.add_memory_item(
                session_id=new_session_id,
                category=category,
                title=str(item.get("title") or ""),
                content=str(item.get("content") or ""),
                # 新会话尚无 Run：清空 run_id，避免悬挂引用；来源信息保留在审计里。
                run_id="",
                status="active",
                anchor_id="",
                evidence_id="",
                source_role=str(item.get("source_role") or "architect"),
                # 新会话没有旧 turn id；保留 source_turn_id 会指向不存在的行。
                source_turn_id="",
                pinned_by_user=bool(item.get("pinned_by_user")),
                created_at=float(item.get("created_at") or time.time()),
            )
            counts[category] += 1
        return counts

    def _inherit_anchors(
        self,
        source: dict[str, Any],
        project: dict[str, Any],
        new_session_id: str,
        checkpoint: _Checkpoint,
        source_root: str,
    ) -> dict[str, int]:
        """复制锚点并按新工作区**最新文件状态**重算 hash（P2-07 强制重锚）。

        空白基线（源 ``content_sha256 == ''``）不能证明文件未变；把重算值直接
        当成 fresh 等于给「可能已改」的文件发健康证明，因此显式标 ``unknown``。
        """
        created = self._db.get_session(new_session_id) or {}
        target_root = self._workspace_root(created, project)
        stats = {"fresh": 0, "stale": 0, "missing": 0, "unknown": 0, "total": 0}
        for anchor in self._db.list_anchors(str(source["id"]), limit=5_000):
            if not checkpoint.accept_created_at(anchor.get("created_at")):
                continue
            raw_path = str(anchor.get("target_path") or "")
            relative = _relativize(raw_path, source_root, str(project.get("root_path") or ""))
            if not relative:
                relative = raw_path.replace("\\", "/").lstrip("./")
            try:
                target = _safe_join(target_root, relative)
            except ReferenceError:
                # 越界锚点不继承（绝不把项目外文件当成本项目事实）。
                continue
            status, reason, sha, mtime, size = self._fingerprint(target, anchor)
            self._db.upsert_context_anchor(
                session_id=new_session_id,
                anchor_type=str(anchor.get("anchor_type") or "file"),
                target_path=relative,
                workspace_key=str(anchor.get("workspace_key") or "session"),
                project_id=str(project["id"]),
                run_id="",
                symbol_name=str(anchor.get("symbol_name") or ""),
                line_start=int(anchor.get("line_start") or 0),
                line_end=int(anchor.get("line_end") or 0),
                repo_commit_sha=str(anchor.get("repo_commit_sha") or ""),
                content_sha256=sha,
                file_mtime=mtime,
                file_size=size,
                status=status,
                stale_reason=reason,
                event_source="fork",
                event_reason=f"fork recompute from {str(source.get('id') or '')}",
            )
            stats[status] = stats.get(status, 0) + 1
            stats["total"] += 1
        return stats

    @staticmethod
    def _fingerprint(target: Path, anchor: dict[str, Any]) -> tuple[str, str, str, float, int]:
        """返回 ``(status, stale_reason, sha256, mtime, size)``。

        ``fresh`` / ``stale`` / ``missing`` 语义不变；新增 ``unknown``：
        源锚点没有基线 ``content_sha256`` 时，任何重算结果都「无法比较」，
        绝不能谎报 ``fresh``（否则改过的文件也会被判为新鲜事实）。
        """
        previous = str(anchor.get("content_sha256") or "").strip()
        if not target.is_file():
            return (
                "missing",
                FORK_STALE_REASON_MISSING,
                previous,
                0.0,
                0,
            )
        try:
            digest = _sha256_file(target)
            stat = target.stat()
        except OSError:
            return (
                "missing",
                FORK_STALE_REASON_MISSING,
                previous,
                0.0,
                0,
            )
        if not previous:
            # 没有基线就没有「新鲜」的证据：记录真实 mtime/size，但不写 sha256，
            # 避免把本次计算伪装成已验证基线。
            return (
                "unknown",
                FORK_STALE_REASON_NO_BASELINE,
                "",
                float(stat.st_mtime),
                int(stat.st_size),
            )
        if digest != previous:
            return "stale", FORK_STALE_REASON_CHANGED, digest, float(stat.st_mtime), int(stat.st_size)
        return "fresh", "", digest, float(stat.st_mtime), int(stat.st_size)

    @staticmethod
    def _workspace_root(session: dict[str, Any], project: dict[str, Any]) -> str:
        worktree = str(session.get("worktree_path") or "")
        if (
            str(session.get("workspace_mode") or "") == "isolated_worktree"
            and worktree
            and Path(worktree).is_dir()
        ):
            return worktree
        return str(project.get("root_path") or "")

    # ------------------------------------------------------------------
    # 跨会话只读引用
    # ------------------------------------------------------------------

    def create_reference(
        self,
        consumer_session_id: str,
        *,
        target_session_id: str,
        paths: Iterable[str],
        title: str = "",
    ) -> dict[str, Any]:
        """声明一条只读引用：摘要快照落库，跨项目 → 403。"""
        consumer = self._manager.get_session(consumer_session_id)
        target = self._manager.get_session(target_session_id)
        consumer_project = self._db.get_project(str(consumer["project_id"]))
        target_project = self._db.get_project(str(target["project_id"]))
        if consumer_project is None or target_project is None:
            raise SessionError(
                "PROJECT_NOT_FOUND",
                "引用双方的项目记录不存在",
                "请刷新项目列表后重试。",
                status_code=404,
            )
        if str(consumer["project_id"]) != str(target["project_id"]):
            raise ReferenceError(
                "CROSS_PROJECT_REFERENCE_DENIED",
                "禁止跨项目引用会话内容",
                "只读引用仅限同一项目内的会话；跨项目请先合并项目或重新建立会话。",
                status_code=403,
                detail={
                    "consumer_project_id": str(consumer["project_id"]),
                    "target_project_id": str(target["project_id"]),
                },
            )
        if str(consumer["id"]) == str(target["id"]):
            raise ReferenceError(
                "SELF_REFERENCE_DENIED",
                "不能引用当前会话自身",
                "请选择同项目下的另一个会话作为引用来源。",
                status_code=400,
            )

        requested: list[str] = []
        for raw in paths or []:
            text = str(raw or "").strip()
            if text and text not in requested:
                requested.append(text)
        if not requested:
            raise ReferenceError(
                "REFERENCE_PATHS_REQUIRED",
                "paths 不能为空",
                "请至少指定一个要引入的只读文件路径。",
                status_code=400,
            )
        if len(requested) > _MAX_REFERENCE_PATHS:
            raise ReferenceError(
                "REFERENCE_PATHS_TOO_MANY",
                f"单次引用最多 {_MAX_REFERENCE_PATHS} 个文件",
                "请拆分为多次引用，避免摘要快照过大。",
                status_code=400,
            )

        target_root = self._workspace_root(target, target_project)
        generated_at = time.time()
        entries: list[dict[str, Any]] = []
        missing: list[str] = []
        for raw in requested:
            relative = _relativize(raw, target_root, str(target_project.get("root_path") or ""))
            if not relative:
                raise ReferenceError(
                    "REFERENCE_PATH_INVALID",
                    f"引用路径不在目标会话工作区内：{raw}",
                    "paths 必须相对项目根或目标会话 Worktree，且禁止 ../ 越界。",
                    status_code=400,
                )
            target_path = _safe_join(target_root, relative)
            if not target_path.is_file():
                missing.append(relative)
                continue
            stat = target_path.stat()
            entries.append(
                {
                    "path": relative,
                    "sha256": _sha256_file(target_path),
                    "size": int(stat.st_size),
                    "lines": _EXCERPT_LINES,
                    "excerpt": _excerpt(target_path),
                    "generated_at": generated_at,
                    "status": "valid",
                    "stale_reason": "",
                }
            )
        if missing:
            raise ReferenceError(
                "REFERENCE_FILE_NOT_FOUND",
                f"引用文件不存在：{', '.join(missing)}",
                "请确认文件已被目标会话真实创建/读取过，再重试引用。",
                status_code=404,
                detail={"missing_paths": missing},
            )

        head_sha = ""
        try:
            head_sha = self._worktrees.head_sha(target_root)
        except WorktreeError:
            head_sha = str(target.get("head_commit_sha") or "")

        snapshot = {
            "version": 1,
            "generated_at": generated_at,
            "validated_at": generated_at,
            "target_session_id": str(target["id"]),
            "source_session_id": str(consumer["id"]),
            "target_workspace": target_root,
            "paths": entries,
        }
        clean_title = str(title or "").strip() or f"只读引用 · {target['title']}"
        record = self._db.create_session_reference(
            project_id=str(consumer["project_id"]),
            target_session_id=str(target["id"]),
            source_session_id=str(consumer["id"]),
            ref_type=_REF_TYPE_FILE_SNAPSHOT,
            title=clean_title[:200],
            snapshot_md=json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")),
            source_commit_sha=head_sha,
            status="valid",
        )
        return self._reference_payload(record)

    def list_references(self, consumer_session_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        """列出该会话声明的引用；每条都做惰性校验（源文件变了 → ``stale``）。"""
        self._manager.get_session(consumer_session_id)
        payloads: list[dict[str, Any]] = []
        for row in self._db.list_session_references(consumer_session_id, limit=limit):
            payloads.append(self._validate_reference(row))
        return payloads

    def require_reference(self, consumer_session_id: str, target_session_id: str) -> dict[str, Any]:
        """读取他会话前的授权门禁：没有显式引用一律 403。"""
        self._manager.get_session(consumer_session_id)
        self._manager.get_session(target_session_id)
        rows = self._db.list_session_references(
            consumer_session_id, target_session_id=target_session_id, limit=1
        )
        if not rows:
            raise ReferenceError(
                "REFERENCE_NOT_DECLARED",
                "未声明只读引用，禁止读取其他会话内容",
                "请先 POST /api/v1/sessions/{id}/references 声明要引入的文件摘要。",
                status_code=403,
                detail={
                    "consumer_session_id": str(consumer_session_id),
                    "target_session_id": str(target_session_id),
                },
            )
        return rows[0]

    def read_external_turns(
        self, consumer_session_id: str, target_session_id: str, *, limit: int = 50
    ) -> dict[str, Any]:
        """显式引用后才允许读他会话：只返回 seq/角色/≤120 字摘要，永不返回正文。"""
        reference = self.require_reference(consumer_session_id, target_session_id)
        turns = [
            {
                "seq": int(turn["seq"]),
                "role": str(turn["role"]),
                "excerpt": _summarize(turn.get("content")),
            }
            for turn in self._db.list_recent_turns(str(target_session_id), limit=limit)
        ]
        return {
            "target_session_id": str(target_session_id),
            "reference_id": str(reference["id"]),
            "reference_status": str(reference.get("status") or "valid"),
            "turns": turns,
        }

    # ---- 引用内部 -----------------------------------------------------

    def _reference_payload(self, row: dict[str, Any]) -> dict[str, Any]:
        raw_snapshot = row.get("snapshot")
        snapshot: dict[str, Any] = raw_snapshot if isinstance(raw_snapshot, dict) else {}
        return {
            "id": str(row.get("id") or ""),
            "project_id": str(row.get("project_id") or ""),
            "target_session_id": str(row.get("target_session_id") or ""),
            "source_session_id": str(row.get("source_session_id") or ""),
            "ref_type": str(row.get("ref_type") or ""),
            "title": str(row.get("title") or ""),
            "status": str(row.get("status") or "valid"),
            "source_commit_sha": str(row.get("source_commit_sha") or ""),
            "created_at": float(row.get("created_at") or 0.0),
            "generated_at": snapshot.get("generated_at"),
            "validated_at": snapshot.get("validated_at"),
            "paths": list(snapshot.get("paths") or []),
        }

    def _validate_reference(self, row: dict[str, Any]) -> dict[str, Any]:
        """惰性校验：重算每个引用路径的 sha256，变化即把整条引用标 stale。"""
        raw_snapshot2 = row.get("snapshot")
        snapshot: dict[str, Any] = raw_snapshot2 if isinstance(raw_snapshot2, dict) else {}
        entries = snapshot.get("paths")
        if not isinstance(entries, list):
            return self._reference_payload(row)
        root = str(snapshot.get("target_workspace") or "")
        target = self._db.get_session(str(row.get("target_session_id") or ""))
        project = (
            self._db.get_project(str(target["project_id"])) if target is not None else None
        )
        if target is not None and project is not None:
            candidate = self._workspace_root(target, project)
            if Path(candidate).is_dir():
                root = candidate

        now = time.time()
        any_stale = False
        validated: list[dict[str, Any]] = []
        for entry in entries:
            item = dict(entry) if isinstance(entry, dict) else {}
            relative = str(item.get("path") or "")
            try:
                path = _safe_join(root, relative)
            except ReferenceError as exc:
                item["status"] = "stale"
                item["stale_reason"] = f"reference invalid: {exc.code}"
                any_stale = True
                validated.append(item)
                continue
            if not path.is_file():
                item["status"] = "stale"
                item["stale_reason"] = "source file missing"
                any_stale = True
            else:
                current = _sha256_file(path)
                if current != str(item.get("sha256") or ""):
                    item["status"] = "stale"
                    item["stale_reason"] = "source file changed since reference"
                    any_stale = True
                else:
                    item["status"] = "valid"
                    item["stale_reason"] = ""
            validated.append(item)

        status = "stale" if any_stale else "valid"
        updated_snapshot: dict[str, Any] = dict(snapshot)
        updated_snapshot["paths"] = validated
        updated_snapshot["validated_at"] = now
        if status != str(row.get("status") or "") or validated != entries:
            refreshed = self._db.update_session_reference(
                str(row["id"]),
                status=status,
                snapshot_md=json.dumps(
                    updated_snapshot, ensure_ascii=False, separators=(",", ":")
                ),
            )
            if refreshed is not None:
                row = refreshed
        else:
            row = dict(row)
            row["snapshot"] = updated_snapshot
            row["status"] = status
        return self._reference_payload(row)
