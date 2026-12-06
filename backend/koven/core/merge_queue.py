"""两级串行 Merge Queue（P2-06）。

本模块把 05 P2-06 / 02 §3.3 的合并状态机落成**同步领域逻辑**（``core`` 第 2 层，
API 通过 ``asyncio.to_thread`` 调用），并严格守住三条红线：

1. **绝不在用户主工作目录切分支**：一级合并只在卡片/会话自己的 Worktree 内操作，
   二级合并一律在 ``<KOVEN_HOME>/wt/<proj8>/_merge_staging`` 这个一次性
   暂存 Worktree 里 ``git rebase``；主目录只做「干净时 ff-only 更新」或
   ``update-ref`` 的 CAS 引用推进。
2. **主目录脏保护**：主目录当前检出在 ``base_branch`` 且 ``git status --porcelain``
   非空时，入队与执行两处都拒绝，返回 ``MAIN_WORKTREE_DIRTY`` + 安全提示，
   绝不 ``reset --hard`` 覆盖用户手工草稿。
3. **合并冲突不阻塞队列**：冲突时先收集冲突文件与片段，再
   ``git -c core.longpaths=true rebase --abort``，状态置 ``conflict`` 并落库，
   随后在 ``finally`` 里释放项目级 ``merge_queue`` 锁——其他会话可继续合并。

Verification gate（防「各自测试通过、合在一起崩溃」）
---------------------------------------------------
只要 ``session.base_commit_sha != 当前 base head``，Rebase 之后**强制重跑**
``dod_commands``（在 rebase 后的 staging 树上执行）。任一命令非 0：
staging ``reset --hard <pre_merge_sha>``、状态 ``failed``，base 分支引用从未被推进。

陈旧传播
--------
合并成功后扫描同项目其他活跃会话的 ``context_anchors``：命中本次变更文件的锚点
一律标 ``stale``，并按会话发出 ``context.stale.detected`` 事件（含 path 列表与
``session_id``）。事件通过注入的 ``publish_event`` 回调发布——``core`` 不允许
import ``runtime``（ARCHITECTURE §2.1），API 层负责把事件喂给 EventBus。

``notify-architect`` 闭环
------------------------
冲突项可以唤醒原会话 Architect：返回并**落库**冲突文件数组、逐文件冲突片段
（≤ 20 行）、要创建修复卡片的 ``session_id``、已投递的 ``board_messages.seq``。
禁止只发一条纯文本——前端按钮必须能拿到可执行的冲突清单与重入队 endpoint。

历史说明：P0 迁移时本模块只有 ``process_merge_item``（直接在 ``repo_path`` 主目录
``git checkout`` / ``rebase``），在多会话并发下会互相踩踏工作区。该单仓库实现已被
本类的两级队列取代并删除，避免任何人再误用「在主目录切分支」的路径。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from koven.core import notifications as notifications_module
from koven.core.db import SwarmDB
from koven.core.lock_manager import LockConflict, LockManager
from koven.storage.paths import AppPaths

__all__ = [
    "MERGE_LEVELS",
    "MERGE_STATUSES",
    "MERGE_LOCK_SCOPE",
    "MAX_CONFLICT_LINES",
    "STAGING_DIR_NAME",
    "MergeError",
    "MergeQueue",
]

#: 两级合并（02 §3.3）。
MERGE_LEVELS: tuple[str, ...] = ("card_to_session", "session_to_base")

#: 合并项状态机（02 §2.3 DDL 注释）。
MERGE_STATUSES: tuple[str, ...] = (
    "queued",
    "rebasing",
    "verifying",
    "merged",
    "conflict",
    "failed",
)

#: 项目级合并锁 scope（``workspace_locks.lock_scope``）。
MERGE_LOCK_SCOPE = "merge_queue"

#: 专用合并暂存 Worktree 的目录名（05 P2-06 精确路径）。
STAGING_DIR_NAME = "_merge_staging"

#: 冲突片段每文件最多保留行数（notify-architect 契约）。
MAX_CONFLICT_LINES = 20

#: 单条 git 命令超时（秒）。
_GIT_TIMEOUT = 180.0

#: DoD 单条命令超时（秒）；集成测试 / 构建可能很慢。
_DOD_TIMEOUT = 900.0

_GIT_BASE_ARGS: tuple[str, ...] = ("--no-optional-locks", "-c", "core.longpaths=true")

_ID_PREFIXES: tuple[str, ...] = (
    "proj-",
    "proj_",
    "sess-",
    "sess_",
    "card-",
    "card_",
    "run-",
    "run_",
)


class MergeError(RuntimeError):
    """带结构化错误码的合并异常（API 层映射 HTTP 状态）。

    错误码：

    - ``MERGE_NOT_FOUND`` / ``SESSION_NOT_FOUND`` / ``PROJECT_NOT_FOUND`` /
      ``MERGE_CARD_NOT_FOUND``：404；
    - ``MAIN_WORKTREE_DIRTY``：主目录在 base 分支且有未提交改动（409，不得覆盖）；
    - ``BASE_BRANCH_CHECKED_OUT``：base 分支被另一个 Worktree 检出（409，禁止引用错位）；
    - ``MERGE_QUEUE_BUSY``：项目合并锁被其他会话持有（409，稍后重试）；
    - ``MERGE_NOT_CONFLICT`` / ``MERGE_NOT_RETRYABLE``：当前状态不允许该动作（409）；
    - ``MERGE_LEVEL_INVALID`` / ``MERGE_RUN_REQUIRED`` / ``MERGE_UNSUPPORTED_WORKSPACE`` /
      ``MERGE_BRANCH_MISSING`` / ``MERGE_BASE_INVALID``：入队前置条件不满足（400）；
    - ``MERGE_WORKTREE_DIRTY``：会话/卡片 Worktree 有未提交改动，拒绝在其上 rebase（409）；
    - ``MERGE_GIT_FAILED``：git 命令失败且无法归入上述分类（500）。
    """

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

    def __str__(self) -> str:  # pragma: no cover - 日志辅助
        return f"[{self.code}] {self.message}"


# ---------------------------------------------------------------------------
# 子进程 / 路径工具
# ---------------------------------------------------------------------------


def _now() -> float:
    return time.time()


def _short8(value: Any) -> str:
    """``proj-1a2b3c4d`` → ``1a2b3c4d``；非 8 位 hex 用 SHA256 前 8（与 WorktreeManager 同规则）。"""
    text = str(value or "").strip()
    lowered = text.lower()
    for prefix in _ID_PREFIXES:
        if lowered.startswith(prefix):
            text = text[len(prefix) :]
            break
    text = text.strip("-_ ")
    if len(text) >= 8 and all(ch in "0123456789abcdefABCDEF" for ch in text):
        return text[:8].lower()
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_EDITOR"] = ":"
    env["GIT_SEQUENCE_EDITOR"] = ":"
    return env


def _detail_of(completed: subprocess.CompletedProcess[str]) -> str:
    return (
        (completed.stderr or "").strip()
        or (completed.stdout or "").strip()
        or f"exit={completed.returncode}"
    ).replace("\n", " | ")[:1200]


class MergeQueue:
    """两级串行合并队列门面（全部同步方法）。

    :param db: 共享 DAL；不传则自建并负责关闭。
    :param paths: 数据根；决定 ``_merge_staging`` 的落点。
    :param publish_event: 可选同步回调；收到 WS 事件字典（无 seq/ts，由 EventBus 补）。
    """

    def __init__(
        self,
        db: Optional[SwarmDB] = None,
        paths: Optional[AppPaths] = None,
        *,
        publish_event: Optional[Callable[[dict[str, Any]], Any]] = None,
        owner_pid: Optional[int] = None,
    ) -> None:
        self._paths = paths or AppPaths()
        if db is not None:
            self._db = db
            self._owns_db = False
        else:
            self._db = SwarmDB(self._paths.db_path)
            self._owns_db = True
        self._locks = LockManager(self._db)
        self._publish_event = publish_event
        self._owner_pid = int(owner_pid or os.getpid())
        self._events: list[dict[str, Any]] = []

    # ---- 生命周期 -----------------------------------------------------

    def __enter__(self) -> "MergeQueue":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_db:
            self._db.close()

    @property
    def db(self) -> SwarmDB:
        return self._db

    def pop_events(self) -> list[dict[str, Any]]:
        """取出本次调用累积的事件（API 在事件循环线程 publish）。"""
        events, self._events = self._events, []
        return events

    def _emit(self, event: dict[str, Any]) -> None:
        payload = dict(event)
        payload.setdefault("run_id", "")
        payload.setdefault("card_id", "")
        payload.setdefault("actor", "system")
        self._events.append(payload)
        if self._publish_event is not None:
            self._publish_event(payload)

    # ---- 入队 ---------------------------------------------------------

    def enqueue_session_to_base(
        self,
        session_id: str,
        *,
        run_id: str = "",
        dod_commands: Optional[Iterable[str]] = None,
    ) -> dict[str, Any]:
        """Level 2：把会话分支加入项目级 ``session_to_base`` 队列。

        入队即做一次主目录脏保护（快速失败给 UI），执行前还会再检查一次。
        """
        session = self._require_session(session_id)
        project = self._require_project(str(session["project_id"]))
        if str(session.get("workspace_mode") or "") != "isolated_worktree":
            raise MergeError(
                "MERGE_UNSUPPORTED_WORKSPACE",
                f"会话 {session_id} 的 workspace_mode={session.get('workspace_mode')!r} 不支持合入基线",
                "只有 isolated_worktree 会话拥有独立会话分支；readonly/direct 会话无需合并。",
            )
        branch = str(session.get("session_branch") or "").strip()
        worktree = str(session.get("worktree_path") or "").strip()
        if not branch or not worktree or not Path(worktree).is_dir():
            raise MergeError(
                "MERGE_BRANCH_MISSING",
                f"会话缺少可合并的 Worktree/分支：branch={branch!r} worktree={worktree!r}",
                "请确认会话 Worktree 未被手工删除；损坏的会话请重建后再合并。",
            )
        base_branch = str(
            session.get("base_branch") or project.get("default_base_branch") or ""
        ).strip()
        root = str(project["root_path"])
        if not base_branch or not self._ref_exists(root, base_branch):
            raise MergeError(
                "MERGE_BASE_INVALID",
                f"基线分支不存在：{base_branch!r}",
                "请确认项目根目录仍是有效 Git 仓库，且 base_branch 拼写正确。",
            )
        self._assert_safe_main(project, base_branch)

        resolved_run = self._resolve_run_id(session_id, run_id)
        commands = self._resolve_dod_commands(session, resolved_run, dod_commands)
        head = self._rev(worktree, branch) or self._rev(root, branch)
        item = self._db.create_merge_item(
            project_id=str(project["id"]),
            session_id=session_id,
            run_id=resolved_run,
            branch=branch,
            target_branch=base_branch,
            merge_level="session_to_base",
            base_commit_sha=str(session.get("base_commit_sha") or ""),
            head_commit_sha=head,
            status="queued",
            detail=f"queued: {branch} -> {base_branch}",
            dod_commands=commands,
        )
        self._emit(
            {
                "type": "merge.updated",
                "project_id": str(project["id"]),
                "session_id": session_id,
                "payload": {
                    "merge_id": item["id"],
                    "status": "queued",
                    "merge_level": "session_to_base",
                    "branch": branch,
                    "target_branch": base_branch,
                },
            }
        )
        return item

    def enqueue_card_to_session(
        self,
        session_id: str,
        card_id: str,
        *,
        branch: str = "",
        verify_commands: Optional[Iterable[str]] = None,
    ) -> dict[str, Any]:
        """Level 1：卡片子分支 → 会话分支（同会话 FIFO，由自增 id 串行）。"""
        session = self._require_session(session_id)
        project = self._require_project(str(session["project_id"]))
        if str(session.get("workspace_mode") or "") != "isolated_worktree":
            raise MergeError(
                "MERGE_UNSUPPORTED_WORKSPACE",
                "card_to_session 只适用于 isolated_worktree 会话",
                "非隔离会话没有会话分支，无需一级合并。",
            )
        card = self._db.get_card(session_id, card_id)
        if card is None:
            raise MergeError(
                "MERGE_CARD_NOT_FOUND",
                f"卡片不存在：{card_id}",
                "请刷新协作板后重试。",
                status_code=404,
            )
        target = str(session.get("session_branch") or "").strip()
        card_branch = str(branch or card.get("worktree_branch") or "").strip()
        if not target or not card_branch:
            raise MergeError(
                "MERGE_BRANCH_MISSING",
                "卡片/会话分支为空，无法执行一级合并",
                "卡片必须使用独立子 Worktree（swarm/<sess>/<card>）才能走 card_to_session。",
            )
        root = str(project["root_path"])
        if not self._ref_exists(root, card_branch):
            raise MergeError(
                "MERGE_BRANCH_MISSING",
                f"卡片分支不存在：{card_branch}",
                "子 Worktree 分支可能已被清理；请重新派发该卡片。",
            )
        item = self._db.create_merge_item(
            project_id=str(project["id"]),
            session_id=session_id,
            run_id=str(card["run_id"]),
            card_id=card_id,
            branch=card_branch,
            target_branch=target,
            merge_level="card_to_session",
            base_commit_sha=self._rev(root, target),
            head_commit_sha=self._rev(root, card_branch),
            status="queued",
            detail=f"queued: {card_branch} -> {target}",
            dod_commands=list(verify_commands or []),
        )
        return item

    # ---- 执行 ---------------------------------------------------------

    def process(self, merge_id: int, *, dod_commands: Optional[Iterable[str]] = None) -> dict[str, Any]:
        """执行单条合并项；返回落库后的最终状态（``merged`` / ``conflict`` / ``failed``）。

        前置条件错误（主目录脏、队列锁被占、分支丢失）抛 :class:`MergeError`；
        合并过程中的冲突/门禁失败是**正常状态结果**，返回对应 status 而不抛。
        """
        item = self._db.get_merge_item(merge_id)
        if item is None:
            raise MergeError(
                "MERGE_NOT_FOUND",
                f"合并项不存在：{merge_id}",
                "请刷新 Merge Queue 后重试。",
                status_code=404,
            )
        if item["status"] == "merged":
            return item
        if dod_commands is not None:
            self._db.update_merge_item(merge_id, dod_commands=list(dod_commands))
            item = self._db.get_merge_item(merge_id) or item

        session = self._require_session(str(item["session_id"]))
        project = self._require_project(str(item["project_id"]))
        if str(item["merge_level"]) == "session_to_base":
            # 执行前二次校验：入队后用户可能又把主目录改脏。
            try:
                self._assert_safe_main(project, str(item["target_branch"]))
            except MergeError as exc:
                self._db.update_merge_item(
                    merge_id, status="failed", detail=f"{exc.code}: {exc.message}"
                )
                raise

        lock_id = self._acquire_merge_lock(item, project)
        try:
            if str(item["merge_level"]) == "card_to_session":
                return self._process_card_to_session(item, session, project)
            return self._process_session_to_base(item, session, project)
        finally:
            # 无论冲突/失败/异常都释放项目级合并锁：队列绝不被单个会话卡死。
            if lock_id:
                self._locks.release(str(item["session_id"]), lock_id)

    def list_merges(
        self,
        project_id: str,
        *,
        session_id: str = "",
        status: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """项目级队列视图（FIFO 升序）；项目不存在时抛 404 语义。"""
        self._require_project(project_id)
        return self._db.list_merge_items(
            project_id, session_id=session_id, status=status, limit=limit
        )

    def process_project(self, project_id: str) -> list[dict[str, Any]]:
        """按 FIFO（id 升序）串行处理项目队列中所有 ``queued`` 项。"""
        results: list[dict[str, Any]] = []
        for item in self._db.list_merge_items(project_id, status="queued", limit=1_000):
            try:
                results.append(self.process(int(item["id"])))
            except MergeError as exc:
                item["status"] = "failed"
                item["detail"] = f"{exc.code}: {exc.message}"
                results.append(item)
        return results

    def retry(self, merge_id: int, *, dod_commands: Optional[Iterable[str]] = None) -> dict[str, Any]:
        """重试 ``conflict`` / ``failed`` 项：重置证据字段后重新入队执行。"""
        item = self._db.get_merge_item(merge_id)
        if item is None:
            raise MergeError(
                "MERGE_NOT_FOUND", f"合并项不存在：{merge_id}", "请刷新 Merge Queue。", status_code=404
            )
        if item["status"] not in ("conflict", "failed"):
            raise MergeError(
                "MERGE_NOT_RETRYABLE",
                f"当前状态 {item['status']!r} 不允许重试",
                "只有 conflict / failed 的合并项可以重试；已合并项请发起新的合并。",
                status_code=409,
            )
        fields: dict[str, Any] = {
            "status": "queued",
            "detail": f"retry #{int(item.get('retry_count') or 0) + 1} requested",
            "retry_count": int(item.get("retry_count") or 0) + 1,
            "conflict_files": [],
            "conflict_snippets": {},
            "notify_seq": None,
            "notify": {},
            "repair_card_id": "",
            "merged_commit_sha": "",
        }
        if dod_commands is not None:
            fields["dod_commands"] = list(dod_commands)
        updated = self._db.update_merge_item(merge_id, **fields) or item
        self._emit(
            {
                "type": "merge.updated",
                "project_id": str(updated["project_id"]),
                "session_id": str(updated["session_id"]),
                "payload": {
                    "merge_id": merge_id,
                    "status": "queued",
                    "retry_count": fields["retry_count"],
                },
            }
        )
        return self.process(merge_id)

    # ---- Level 2：session_to_base -------------------------------------

    def _process_session_to_base(
        self, item: dict[str, Any], session: dict[str, Any], project: dict[str, Any]
    ) -> dict[str, Any]:
        merge_id = int(item["id"])
        session_id = str(item["session_id"])
        root = str(project["root_path"])
        base_branch = str(item["target_branch"])
        branch = str(item["branch"])
        session_worktree = str(session.get("worktree_path") or "")
        if not Path(session_worktree).is_dir():
            return self._mark_failed(merge_id, "MERGE_WORKTREE_MISSING", "会话 Worktree 目录已不存在")

        pre_merge_sha = self._rev(root, base_branch)
        if not pre_merge_sha:
            return self._mark_failed(merge_id, "MERGE_BASE_INVALID", f"无法解析 {base_branch} HEAD")
        if not self._ref_exists(root, branch):
            return self._mark_failed(merge_id, "MERGE_BRANCH_MISSING", f"会话分支不存在：{branch}")

        needs_verification = str(session.get("base_commit_sha") or "") != pre_merge_sha
        commands = [str(cmd) for cmd in (item.get("dod_commands") or []) if str(cmd).strip()]
        item = self._db.update_merge_item(
            merge_id,
            status="rebasing",
            pre_merge_sha=pre_merge_sha,
            head_commit_sha=self._rev(root, branch),
            base_commit_sha=pre_merge_sha,
            detail=(
                f"rebasing {branch} onto {base_branch}@{pre_merge_sha[:8]}; "
                f"dod_required={needs_verification}"
            ),
        ) or item

        staging = self._ensure_staging(project, base_branch)
        try:
            checkout = self._git(staging, ["checkout", "--detach", branch])
            if checkout.returncode != 0:
                return self._mark_failed(
                    merge_id,
                    "MERGE_GIT_FAILED",
                    f"staging checkout {branch} 失败：{_detail_of(checkout)}",
                )

            rebase = self._git(staging, ["rebase", base_branch])
            if rebase.returncode != 0:
                conflict_files, snippets, abort_info = self._abort_conflict(staging, pre_merge_sha)
                updated = self._db.update_merge_item(
                    merge_id,
                    status="conflict",
                    conflict_files=conflict_files,
                    conflict_snippets=snippets,
                    detail=(
                        f"Rebase 冲突：{len(conflict_files)} 个文件；已执行 rebase --abort"
                        f"（{abort_info}）；合并锁已释放，可通知 Architect 修复后重新入队"
                    ),
                ) or item
                self._emit_merge_updated(updated)
                return updated

            if needs_verification and commands:
                item = self._db.update_merge_item(merge_id, status="verifying") or item
                ok, run_detail = self._run_commands(staging, commands)
                if not ok:
                    # 关键：base 引用尚未推进，staging 回到 pre-merge sha 即完整回滚。
                    self._git(staging, ["reset", "--hard", pre_merge_sha])
                    failed = self._db.update_merge_item(
                        merge_id,
                        status="failed",
                        dod_rerun=True,
                        detail=(
                            f"DoD 门禁失败（rebase 后强制重跑）：{run_detail}；"
                            f"已回退 staging 到 pre_merge_sha={pre_merge_sha}"
                        ),
                    ) or item
                    self._emit_merge_updated(failed)
                    return failed
                item = (
                    self._db.update_merge_item(
                        merge_id,
                        dod_rerun=True,
                        detail=f"rebase 后 DoD 通过；{run_detail}",
                    )
                    or item
                )
            elif needs_verification and not commands:
                # 没有配置门禁时不伪造「已验证」，只记录事实。
                item = (
                    self._db.update_merge_item(
                        merge_id,
                        detail="base 已前进但项目未配置 dod_commands，无法重跑门禁（已记录）",
                    )
                    or item
                )

            new_sha = self._rev(staging, "HEAD")
            if not new_sha:
                return self._mark_failed(merge_id, "MERGE_GIT_FAILED", "rebase 后无法解析 HEAD")
            changed_files = self._changed_files(staging, pre_merge_sha, new_sha)
            try:
                self._advance_base(root, base_branch, pre_merge_sha, new_sha)
            except MergeError as exc:
                self._mark_failed(merge_id, exc.code, exc.message)
                raise

            worktree_note = self._sync_session_worktree(session_worktree, new_sha)
            self._db.update_session(
                session_id, base_commit_sha=new_sha, head_commit_sha=new_sha
            )
            merged = self._db.update_merge_item(
                merge_id,
                status="merged",
                merged_commit_sha=new_sha,
                base_commit_sha=new_sha,
                head_commit_sha=self._rev(root, branch),
                changed_files=changed_files,
                detail=(
                    f"merged {branch} -> {base_branch}@{new_sha[:8]} "
                    f"(dod_rerun={bool(item.get('dod_rerun'))}, {len(changed_files)} files)"
                    + (f"; {worktree_note}" if worktree_note else "")
                ),
            ) or item
            self._emit_merge_updated(merged)
            self._propagate_stale(project, changed_files, session_id, merge_id, base_branch, new_sha)
            return merged
        finally:
            self._remove_staging(project)

    # ---- Level 1：card_to_session -------------------------------------

    def _process_card_to_session(
        self, item: dict[str, Any], session: dict[str, Any], project: dict[str, Any]
    ) -> dict[str, Any]:
        merge_id = int(item["id"])
        session_id = str(item["session_id"])
        worktree = str(session.get("worktree_path") or "")
        target = str(item["target_branch"])
        branch = str(item["branch"])
        if not worktree or not Path(worktree).is_dir():
            return self._mark_failed(merge_id, "MERGE_WORKTREE_MISSING", "会话 Worktree 目录已不存在")
        if self._porcelain(worktree):
            return self._mark_failed(
                merge_id,
                "MERGE_WORKTREE_DIRTY",
                "会话 Worktree 有未提交改动，拒绝在其上 rebase（先提交或清理）",
            )
        pre_sha = self._rev(worktree, target)
        if not pre_sha:
            return self._mark_failed(merge_id, "MERGE_BASE_INVALID", f"无法解析会话分支 {target}")
        commands = [str(cmd) for cmd in (item.get("dod_commands") or []) if str(cmd).strip()]
        item = self._db.update_merge_item(
            merge_id,
            status="rebasing",
            pre_merge_sha=pre_sha,
            base_commit_sha=pre_sha,
            head_commit_sha=self._rev(worktree, branch),
            detail=f"rebasing card {branch} onto {target}",
        ) or item

        try:
            checkout = self._git(worktree, ["checkout", "--detach", branch])
            if checkout.returncode != 0:
                return self._mark_failed(
                    merge_id, "MERGE_GIT_FAILED", f"checkout {branch} 失败：{_detail_of(checkout)}"
                )
            rebase = self._git(worktree, ["rebase", target])
            if rebase.returncode != 0:
                conflict_files, snippets, abort_info = self._abort_conflict(worktree, pre_sha)
                self._git(worktree, ["checkout", target])
                updated = self._db.update_merge_item(
                    merge_id,
                    status="conflict",
                    conflict_files=conflict_files,
                    conflict_snippets=snippets,
                    detail=(
                        f"卡片 rebase 冲突：{len(conflict_files)} 个文件；"
                        f"rebase --abort 完成（{abort_info}）"
                    ),
                ) or item
                self._emit_merge_updated(updated)
                return updated

            if commands:
                item = self._db.update_merge_item(merge_id, status="verifying") or item
                ok, run_detail = self._run_commands(worktree, commands)
                if not ok:
                    self._git(worktree, ["reset", "--hard", pre_sha])
                    self._git(worktree, ["checkout", target])
                    failed = self._db.update_merge_item(
                        merge_id,
                        status="failed",
                        dod_rerun=True,
                        detail=f"卡片级验证失败：{run_detail}；已回退 pre_merge_sha={pre_sha}",
                    ) or item
                    self._emit_merge_updated(failed)
                    return failed
                item = (
                    self._db.update_merge_item(
                        merge_id, dod_rerun=True, detail=f"卡片级验证通过；{run_detail}"
                    )
                    or item
                )

            new_sha = self._rev(worktree, "HEAD")
            changed_files = self._changed_files(worktree, pre_sha, new_sha)
            co_target = self._git(worktree, ["checkout", target])
            if co_target.returncode != 0:
                return self._mark_failed(
                    merge_id, "MERGE_GIT_FAILED", f"checkout {target} 失败：{_detail_of(co_target)}"
                )
            ff = self._git(worktree, ["merge", "--ff-only", new_sha])
            if ff.returncode != 0:
                return self._mark_failed(
                    merge_id, "MERGE_GIT_FAILED", f"--ff-only 失败：{_detail_of(ff)}"
                )
            session_head = self._rev(worktree, target)
            self._sync_card_worktree(str(item.get("card_id") or ""), session_id, session_head)
            if item.get("card_id"):
                self._db.update_card(session_id, str(item["card_id"]), head_commit_sha=session_head)
            merged = self._db.update_merge_item(
                merge_id,
                status="merged",
                merged_commit_sha=session_head,
                base_commit_sha=session_head,
                head_commit_sha=self._rev(worktree, branch),
                changed_files=changed_files,
                detail=f"merged card {branch} -> {target}@{session_head[:8]}",
            ) or item
            self._emit_merge_updated(merged)
            return merged
        finally:
            # 异常兜底：别把会话 Worktree 留在 detached HEAD。
            if not self._branch_of(worktree):
                self._git(worktree, ["checkout", target])

    # ---- notify-architect ---------------------------------------------

    def notify_architect(self, merge_id: int) -> dict[str, Any]:
        """把冲突变成可执行的修复工单：落库 + 投递 board 消息，返回结构化回执。

        幂等：同一 merge 重复调用返回首次的结果（``reused=True``），不会重复建卡/刷屏。
        """
        item = self._db.get_merge_item(merge_id)
        if item is None:
            raise MergeError(
                "MERGE_NOT_FOUND", f"合并项不存在：{merge_id}", "请刷新 Merge Queue。", status_code=404
            )
        if item["status"] != "conflict":
            raise MergeError(
                "MERGE_NOT_CONFLICT",
                f"当前状态 {item['status']!r} 没有需要 Architect 处理的冲突",
                "notify-architect 只对 conflict 状态的合并项有效。",
                status_code=409,
            )
        stored = item.get("notify") or {}
        if stored.get("board_message_seq"):
            return {**stored, "reused": True}

        session_id = str(item["session_id"])
        session = self._require_session(session_id)
        self._require_project(str(item["project_id"]))
        conflict_files = [str(path) for path in (item.get("conflict_files") or [])]
        raw_snippets = item.get("conflict_snippets") or {}
        snippets: dict[str, list[str]] = {}
        for path in conflict_files:
            lines = raw_snippets.get(path) or []
            if isinstance(lines, str):
                lines = lines.splitlines()
            snippets[path] = [str(line) for line in list(lines)[:MAX_CONFLICT_LINES]]

        repair_card_id = self._create_repair_card(session, item, conflict_files)
        body = self._build_notify_body(item, conflict_files, repair_card_id)
        message = self._db.post_message(
            session_id=session_id,
            run_id=str(item.get("run_id") or ""),
            card_id=repair_card_id,
            thread_id=repair_card_id or f"merge-{merge_id}",
            author="system",
            to_roles=["architect"],
            kind="block",
            body=body,
            meta={
                "event": "merge.conflict.notify_architect",
                "merge_id": merge_id,
                "project_id": str(item["project_id"]),
                "session_id": session_id,
                "branch": str(item["branch"]),
                "target_branch": str(item["target_branch"]),
                "conflict_files": conflict_files,
                "conflict_snippets": snippets,
                "repair_card_id": repair_card_id,
                "reentry": f"POST /api/v1/sessions/{session_id}/merges",
                "rebase_aborted": True,
            },
        )
        payload: dict[str, Any] = {
            "merge_id": merge_id,
            "project_id": str(item["project_id"]),
            "session_id": session_id,
            "branch": str(item["branch"]),
            "target_branch": str(item["target_branch"]),
            "conflict_files": conflict_files,
            "conflict_snippets": snippets,
            "repair_card_id": repair_card_id,
            "board_message_seq": int(message["seq"]),
            "board_thread_id": str(message.get("thread_id") or ""),
            "reentry": f"POST /api/v1/sessions/{session_id}/merges",
            "rebase_aborted": True,
            "notified_at": _now(),
            "reused": False,
        }
        self._db.update_merge_item(
            merge_id,
            notify=payload,
            notify_seq=int(message["seq"]),
            repair_card_id=repair_card_id,
        )
        return payload

    def _create_repair_card(
        self,
        session: dict[str, Any],
        item: dict[str, Any],
        conflict_files: list[str],
    ) -> str:
        """在发起合并的会话里派发冲突修复卡片；失败不阻断通知（回执里留空）。"""
        session_id = str(session["id"])
        run_id = str(item.get("run_id") or "")
        if not run_id:
            return ""
        try:
            run = self._db.get_run(session_id, run_id)
            wave = int((run or {}).get("current_wave") or 1)
            card = self._db.create_card(
                session_id=session_id,
                run_id=run_id,
                role="backend",
                title=f"修复合并冲突 #{item['id']}",
                goal=(
                    f"在会话 Worktree 内解决 {item['branch']} → {item['target_branch']} 的 rebase 冲突："
                    f"{', '.join(conflict_files) or '(见 Merge Queue)'}。"
                    f"解决后重新入队合并（POST /api/v1/sessions/{session_id}/merges）。"
                ),
                wave=wave,
                ownership=conflict_files,
                status="contract",
            )
            return str(card.get("id") or "")
        except Exception:  # noqa: BLE001 - 通知优先，建卡失败留待人工
            return ""

    @staticmethod
    def _build_notify_body(
        item: dict[str, Any], conflict_files: list[str], repair_card_id: str
    ) -> str:
        header = (
            f"合并冲突：{item['branch']} → {item['target_branch']}（merge #{item['id']}）。"
            "rebase 已中止，合并锁已释放，队列未阻塞。"
        )
        files_line = "冲突文件：" + ("、".join(conflict_files[:12]) if conflict_files else "(无清单)")
        tail = (
            f"已创建修复卡片 {repair_card_id or '(未建卡)'}；修复后重新入队："
            f"POST /api/v1/sessions/{item['session_id']}/merges"
        )
        return f"{header}\n{files_line}\n{tail}"[:2000]

    # ---- Git 基础设施 -------------------------------------------------

    def _git(
        self,
        cwd: str | Path,
        args: list[str],
        *,
        timeout: float = _GIT_TIMEOUT,
    ) -> subprocess.CompletedProcess[str]:
        """统一 git 调用：``--no-optional-locks`` + ``-c core.longpaths=true``。"""
        command = ["git", *_GIT_BASE_ARGS, *args]
        try:
            return subprocess.run(
                command,
                cwd=str(cwd),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
                env=_git_env(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise MergeError(
                "MERGE_GIT_FAILED",
                f"git 调用失败：{' '.join(command)}（{exc}）",
                "请确认 git 已安装并在 PATH 中。",
                status_code=500,
            ) from exc

    def _rev(self, cwd: str | Path, ref: str) -> str:
        completed = self._git(
            cwd, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], timeout=30
        )
        return (completed.stdout or "").strip() if completed.returncode == 0 else ""

    def _ref_exists(self, cwd: str | Path, ref: str) -> bool:
        completed = self._git(cwd, ["rev-parse", "--verify", "--quiet", ref], timeout=30)
        return completed.returncode == 0

    def _branch_of(self, cwd: str | Path) -> str:
        completed = self._git(cwd, ["symbolic-ref", "--short", "HEAD"], timeout=30)
        return (completed.stdout or "").strip() if completed.returncode == 0 else ""

    def _porcelain(self, cwd: str | Path) -> str:
        completed = self._git(cwd, ["status", "--porcelain"], timeout=60)
        return (completed.stdout or "").strip() if completed.returncode == 0 else ""

    def _changed_files(self, cwd: str | Path, before: str, after: str) -> list[str]:
        completed = self._git(cwd, ["diff", "--name-only", before, after], timeout=60)
        if completed.returncode != 0:
            return []
        return [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]

    def _worktree_entries(self, root: str | Path) -> list[dict[str, str]]:
        completed = self._git(root, ["worktree", "list", "--porcelain"], timeout=60)
        if completed.returncode != 0:
            return []
        entries: list[dict[str, str]] = []
        current: dict[str, str] = {}
        for raw in (completed.stdout or "").splitlines():
            line = raw.rstrip()
            if not line:
                if current:
                    entries.append(current)
                    current = {}
                continue
            if line.startswith("worktree "):
                if current:
                    entries.append(current)
                current = {"path": line[len("worktree ") :]}
            elif line.startswith("branch "):
                current["branch"] = line[len("branch ") :]
            elif line == "detached":
                current["branch"] = ""
        if current:
            entries.append(current)
        return entries

    # ---- 主目录保护 / base 推进 ---------------------------------------

    def _assert_safe_main(self, project: dict[str, Any], base_branch: str) -> None:
        root = str(project.get("root_path") or "")
        if not root or not Path(root).is_dir():
            raise MergeError(
                "PROJECT_NOT_FOUND",
                f"项目根目录不存在：{root}",
                "磁盘路径可能被移动；请恢复后重试。",
                status_code=404,
            )
        current_branch = self._branch_of(root)
        dirty = self._porcelain(root)
        if current_branch == base_branch and dirty:
            dirty_files = [
                (line[2:].strip() or line) for line in dirty.splitlines()[:20]
            ]
            raise MergeError(
                "MAIN_WORKTREE_DIRTY",
                f"主目录当前在 {base_branch} 且有未提交改动，已拒绝合并覆盖",
                "请先提交或暂存你的手工修改（或另建集成分支）；系统绝不 reset/覆盖未提交草稿。",
                status_code=409,
                detail={
                    "branch": base_branch,
                    "dirty_files": dirty_files,
                    "safe_hint": "git stash / git commit 后再点击「合入主分支」",
                },
            )
        root_norm = os.path.normcase(os.path.abspath(root))
        for entry in self._worktree_entries(root):
            path = entry.get("path") or ""
            if not path or os.path.normcase(os.path.abspath(path)) == root_norm:
                continue
            if entry.get("branch") == f"refs/heads/{base_branch}" and os.path.isdir(path):
                raise MergeError(
                    "BASE_BRANCH_CHECKED_OUT",
                    f"基线分支 {base_branch} 已被另一个 Worktree 检出：{path}",
                    "请先在该 Worktree 切走（或删除它），否则 update-ref 会让它的工作区错位。",
                    status_code=409,
                    detail={"base_branch": base_branch, "worktree_path": path},
                )

    def _advance_base(self, root: str, base_branch: str, pre_sha: str, new_sha: str) -> None:
        """推进 base 引用：主目录在 base 且干净时安全 ff，否则 CAS update-ref。"""
        current_branch = self._branch_of(root)
        if current_branch == base_branch:
            completed = self._git(root, ["merge", "--ff-only", new_sha])
            if completed.returncode != 0:
                raise MergeError(
                    "MERGE_GIT_FAILED",
                    f"主目录 ff 快进失败：{_detail_of(completed)}",
                    "请确认主目录工作区干净后重试。",
                    status_code=500,
                )
        else:
            completed = self._git(
                root, ["update-ref", f"refs/heads/{base_branch}", new_sha, pre_sha]
            )
            if completed.returncode != 0:
                raise MergeError(
                    "MERGE_GIT_FAILED",
                    f"update-ref {base_branch} 失败（base 可能已被他人推进）：{_detail_of(completed)}",
                    "请刷新后重试；若确有人工提交，重新入队即可在新 base 上 rebase。",
                    status_code=409,
                )
        if self._rev(root, base_branch) != new_sha:
            raise MergeError(
                "MERGE_GIT_FAILED",
                f"base 引用推进后校验失败：期望 {new_sha[:8]}，实际 {self._rev(root, base_branch)[:8]}",
                "请检查是否有外部进程同时改动了仓库引用。",
                status_code=500,
            )

    def _sync_session_worktree(self, worktree: str, new_sha: str) -> str:
        """把会话 Worktree 同步到合并结果；有未提交改动时**不** reset（保留草稿）。"""
        if not worktree or not Path(worktree).is_dir():
            return "session worktree missing; skipped sync"
        if self._porcelain(worktree):
            return "session worktree dirty; left untouched (base still merged)"
        completed = self._git(worktree, ["reset", "--hard", new_sha])
        if completed.returncode != 0:
            return f"session worktree sync failed: {_detail_of(completed)}"
        return "session worktree synced"

    def _sync_card_worktree(self, card_id: str, session_id: str, new_sha: str) -> None:
        if not card_id:
            return
        card = self._db.get_card(session_id, card_id) or {}
        path = str(card.get("worktree_path") or "")
        if path and Path(path).is_dir() and not self._porcelain(path):
            self._git(path, ["reset", "--hard", new_sha])

    # ---- staging worktree ---------------------------------------------

    def _staging_path(self, project: dict[str, Any]) -> Path:
        target = self._paths.wt_dir / _short8(project["id"]) / STAGING_DIR_NAME
        return self._paths.resolve_inside(target)

    def _ensure_staging(self, project: dict[str, Any], base_branch: str) -> Path:
        root = str(project["root_path"])
        target = self._staging_path(project)
        registered = {
            os.path.normcase(os.path.abspath(entry.get("path") or ""))
            for entry in self._worktree_entries(root)
        }
        if target.exists():
            if os.path.normcase(os.path.abspath(str(target))) in registered:
                # 上次崩溃留下的 staging：复用并硬重置到最新 base（它不承载任何用户草稿）。
                self._git(target, ["checkout", "--detach", base_branch])
                self._git(target, ["reset", "--hard", base_branch])
                return target
            shutil.rmtree(target, ignore_errors=True)
        self._git(root, ["worktree", "prune"])
        target.parent.mkdir(parents=True, exist_ok=True)
        completed = self._git(root, ["worktree", "add", "--detach", str(target), base_branch])
        if completed.returncode != 0:
            raise MergeError(
                "MERGE_GIT_FAILED",
                f"创建 _merge_staging Worktree 失败：{_detail_of(completed)}",
                "请确认数据根可写、base 分支存在且没有残留的 staging 目录。",
                status_code=500,
            )
        return target

    def _remove_staging(self, project: dict[str, Any]) -> None:
        """清理 staging：目录里没有用户草稿，可以安全 remove --force。"""
        root = str(project["root_path"])
        target = self._staging_path(project)
        if not target.exists():
            return
        self._git(root, ["worktree", "remove", "--force", str(target)], timeout=120)
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        self._git(root, ["worktree", "prune"], timeout=60)

    def _abort_conflict(
        self, cwd: str | Path, pre_sha: str
    ) -> tuple[list[str], dict[str, list[str]], str]:
        """收集冲突文件 + ≤20 行片段，再 ``rebase --abort``（绝不把冲突留在树上）。"""
        files = self._conflict_files(cwd)
        snippets = {path: self._conflict_snippet(cwd, path) for path in files}
        abort = self._git(cwd, ["rebase", "--abort"])
        abort_info = "ok" if abort.returncode == 0 else _detail_of(abort)
        if abort.returncode != 0:
            # 极端情况：abort 失败时把树恢复到 pre-merge，避免污染后续合并。
            self._git(cwd, ["reset", "--hard", pre_sha])
        return files, snippets, abort_info

    def _conflict_files(self, cwd: str | Path) -> list[str]:
        files: list[str] = []
        completed = self._git(cwd, ["diff", "--name-only", "--diff-filter=U"], timeout=60)
        if completed.returncode == 0:
            files = [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]
        if not files:
            status = self._git(cwd, ["status", "--porcelain"], timeout=60)
            for line in (status.stdout or "").splitlines():
                code = line[:2]
                if "U" in code or code in ("AA", "DD"):
                    path = line[3:].strip()
                    if path:
                        files.append(path)
        return sorted(set(files))

    def _conflict_snippet(self, cwd: str | Path, relative_path: str) -> list[str]:
        target = Path(cwd) / relative_path
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        lines = text.splitlines()
        snippet: list[str] = []
        in_block = False
        for line in lines:
            if line.startswith("<<<<<<<"):
                in_block = True
            if in_block:
                snippet.append(line)
                if len(snippet) >= MAX_CONFLICT_LINES:
                    break
                if line.startswith(">>>>>>>"):
                    in_block = False
                    continue
        if not snippet:
            snippet = lines[:MAX_CONFLICT_LINES]
        return snippet[:MAX_CONFLICT_LINES]

    # ---- 门禁 / 事件 / 锁 ---------------------------------------------

    def _run_commands(self, cwd: str | Path, commands: list[str]) -> tuple[bool, str]:
        """在指定树内逐条执行门禁命令；返回 (全部通过, 证据摘要)。"""
        evidence: list[str] = []
        for command in commands:
            try:
                completed = subprocess.run(
                    command,
                    cwd=str(cwd),
                    shell=True,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=_DOD_TIMEOUT,
                    check=False,
                    env=_git_env(),
                )
            except (OSError, subprocess.SubprocessError) as exc:
                return False, f"{command} -> 执行异常：{exc}"
            tail = ((completed.stderr or "") + (completed.stdout or "")).strip()[-400:]
            evidence.append(f"{command} -> exit={completed.returncode} {tail}".strip())
            if completed.returncode != 0:
                return False, " | ".join(evidence)
        return True, " | ".join(evidence)

    def _emit_merge_updated(self, item: dict[str, Any]) -> None:
        # 终态（merged/failed/conflict）同时进通知中心：这是合并的**唯一**出口，
        # 所有 `_mark_failed` / 冲突 / 成功路径都经过这里，不会漏写。
        notifications_module.notify_merge_updated(self._db, item)
        self._emit(
            {
                "type": "merge.updated",
                "project_id": str(item["project_id"]),
                "session_id": str(item["session_id"]),
                "run_id": str(item.get("run_id") or ""),
                "card_id": str(item.get("card_id") or ""),
                "payload": {
                    "merge_id": int(item["id"]),
                    "status": str(item["status"]),
                    "merge_level": str(item["merge_level"]),
                    "branch": str(item["branch"]),
                    "target_branch": str(item["target_branch"]),
                    "merged_commit_sha": str(item.get("merged_commit_sha") or ""),
                    "changed_files": list(item.get("changed_files") or []),
                    "conflict_files": list(item.get("conflict_files") or []),
                    "dod_rerun": bool(item.get("dod_rerun")),
                },
            }
        )

    def _propagate_stale(
        self,
        project: dict[str, Any],
        changed_files: list[str],
        source_session_id: str,
        merge_id: int,
        base_branch: str,
        base_sha: str,
    ) -> list[dict[str, Any]]:
        """把变更文件命中的其他会话锚点标 stale，并按会话发事件。"""
        if not changed_files:
            return []
        rows = self._db.mark_project_anchors_stale(
            str(project["id"]),
            changed_files,
            reason=f"session_to_base merge #{merge_id} advanced {base_branch}",
            exclude_session_id=source_session_id,
            project_root=str(project.get("root_path") or ""),
            source="merge",
            merge_id=str(merge_id),
        )
        by_session: dict[str, list[str]] = {}
        for row in rows:
            by_session.setdefault(str(row["session_id"]), []).append(str(row["target_path"]))
        payloads: list[dict[str, Any]] = []
        for target_session, paths in sorted(by_session.items()):
            counts = self._db.refresh_session_grounding(target_session)
            payload = {
                "merge_id": merge_id,
                "paths": sorted(set(paths)),
                "changed_files": list(changed_files),
                "source_session_id": source_session_id,
                "base_branch": base_branch,
                "base_commit_sha": base_sha,
                "stale_anchor_count": int(counts.get("stale") or 0),
                "reason": "session_to_base",
            }
            self._emit(
                {
                    "type": "context.stale.detected",
                    "project_id": str(project["id"]),
                    "session_id": target_session,
                    "payload": payload,
                }
            )
            payloads.append({"session_id": target_session, **payload})
        return payloads

    def _acquire_merge_lock(self, item: dict[str, Any], project: dict[str, Any]) -> str:
        try:
            lock = self._locks.acquire(
                str(item["session_id"]),
                MERGE_LOCK_SCOPE,
                self._owner_pid,
                ttl_s=3600.0,
                project_id=str(project["id"]),
                resource_key=str(project["id"]),
                run_id=str(item.get("run_id") or ""),
                card_id=str(item.get("card_id") or ""),
                meta={"merge_id": int(item["id"]), "merge_level": str(item["merge_level"])},
            )
        except LockConflict as exc:
            raise MergeError(
                "MERGE_QUEUE_BUSY",
                "项目合并锁被其他会话持有，请稍后重试",
                "合并是项目级串行的；当前合并结束（含冲突释放）后再试。",
                status_code=409,
                detail={"active_lock": exc.active},
            ) from exc
        return str(lock.get("id") or "")

    # ---- 其它 ---------------------------------------------------------

    def _mark_failed(self, merge_id: int, code: str, message: str) -> dict[str, Any]:
        item = self._db.update_merge_item(
            merge_id, status="failed", detail=f"{code}: {message}"
        ) or self._db.get_merge_item(merge_id) or {}
        self._emit_merge_updated(item)
        return item

    def _require_session(self, session_id: str) -> dict[str, Any]:
        session = self._db.get_session(session_id)
        if session is None:
            raise MergeError(
                "SESSION_NOT_FOUND",
                f"会话不存在：{session_id}",
                "请刷新左侧会话列表后重试。",
                status_code=404,
            )
        return session

    def _require_project(self, project_id: str) -> dict[str, Any]:
        project = self._db.get_project(project_id)
        if project is None:
            raise MergeError(
                "PROJECT_NOT_FOUND",
                f"项目不存在：{project_id}",
                "请刷新项目列表后重试。",
                status_code=404,
            )
        return project

    def _resolve_run_id(self, session_id: str, run_id: str) -> str:
        if run_id:
            if self._db.get_run(session_id, run_id) is None:
                raise MergeError(
                    "MERGE_RUN_REQUIRED",
                    f"run 不属于会话：{run_id}",
                    "请传入该会话自己的 run_id。",
                )
            return run_id
        runs = self._db.list_runs(session_id, limit=1)
        if not runs:
            raise MergeError(
                "MERGE_RUN_REQUIRED",
                f"会话 {session_id} 还没有 Run，无法入队合并",
                "请先创建 Run（merge_queue.run_id 是 NOT NULL 外键）。",
            )
        return str(runs[0]["id"])

    def _resolve_dod_commands(
        self,
        session: dict[str, Any],
        run_id: str,
        dod_commands: Optional[Iterable[str]],
    ) -> list[str]:
        if dod_commands is not None:
            return [str(cmd) for cmd in dod_commands if str(cmd).strip()]
        run = self._db.get_run(str(session["id"]), run_id) or {}
        commands = [str(cmd) for cmd in (run.get("dod_commands") or []) if str(cmd).strip()]
        if commands:
            return commands
        project = self._db.get_project(str(session["project_id"])) or {}
        return [str(cmd) for cmd in (project.get("default_dod_commands") or []) if str(cmd).strip()]
