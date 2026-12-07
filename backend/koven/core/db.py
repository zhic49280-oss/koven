"""五级分层 SQLite 数据访问层（P2-01）。

职责与边界（``ARCHITECTURE.md`` §2.2 / §4）：

- **唯一写库入口之一**：所有 SQLite 连接只在 ``core/db.py`` 与
  ``core/migrations.py`` 创建（``storage/paths.py`` 仅提供路径）；
- **单写者**：同步 ``sqlite3`` + WAL；写事务一律 ``BEGIN IMMEDIATE``，
  读操作走同一连接的短查询，由 ``RLock`` 串行化，供 P2-02 的
  ``asyncio.to_thread`` 单线程执行器包装；
- **会话隔离**：``list_runs`` / ``list_cards`` / ``list_messages`` /
  ``list_turns`` / ``list_memory`` 等读取接口**强制要求非空 ``session_id``**，
  不提供无 session 的全表遍历入口；
- **数据根**：未显式传 ``db_path`` 时只使用 ``AppPaths().db_path``，
  测试通过 ``KOVEN_HOME`` 重定向到仓库内 ``.tmp``。

核心并发/恢复函数（02 §2.4、05 P2-01）：

:meth:`SwarmDB.try_claim_wave_advance`   CAS：同一波次只有一次推进唤醒；
:meth:`SwarmDB.reconcile_interrupted_on_startup` 释放孤儿锁并把在途卡片置 interrupted；
:meth:`SwarmDB.check_stalled_cards`      看门狗：超时无活动卡片转 blocked；
:func:`compute_card_counts`              卡片状态计数；
:func:`enrich_run_live_state`            给 Run 补充真实 live 状态。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional

from koven.core.migrations import (
    SCHEMA_MIGRATIONS_DDL,
    apply_migrations,
    current_version,
)
from koven.schemas import BoardMessageKind
from koven.storage.paths import AppPaths

__all__ = [
    "SwarmDB",
    "compute_card_counts",
    "enrich_run_live_state",
    "tool_call_dedupe_key",
    "tool_call_from_log",
]


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _now() -> float:
    return time.time()


def _new_id(prefix: str, size: int = 8) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:size]}"


def _json_dumps(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, separators=(",", ":"))


def _json_loads(raw: Any, default: Any) -> Any:
    if isinstance(raw, (list, dict)):
        return raw
    if raw is None or raw == "":
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _json_args(value: Any) -> str:
    """把工具参数落成 JSON 文本；不可序列化的值退化成 ``str``（审批不能让工具崩）。"""

    try:
        return json.dumps(
            dict(value or {}), ensure_ascii=False, separators=(",", ":"), default=str
        )
    except (TypeError, ValueError):
        return "{}"


def tool_call_dedupe_key(call: Mapping[str, Any]) -> str:
    """``chat_turns.tool_calls_json`` 条目的去重键。

    规则：``call_id`` 优先；带 ``worker_id`` 时按子代理隔离，避免不同 worker
    各自从 ``call_1`` 编号时互相吞掉。没有 ``call_id`` 的旧条目返回空串，
    调用方据此跳过比较（它们本来就不会被重复写入）。
    """

    call_id = str(call.get("call_id") or call.get("id") or "").strip()
    if not call_id:
        return ""
    worker_id = str(call.get("worker_id") or "").strip()
    return f"{worker_id}|{call_id}" if worker_id else call_id


def tool_call_from_log(row: Mapping[str, Any]) -> dict[str, Any]:
    """``tool_execution_logs`` 行 → ``chat_turns.tool_calls_json`` 契约条目。

    字段与 controller 自己写入的条目保持一致（``name`` / ``args`` / ``ok`` /
    ``error``），额外带 ``call_id``（去重必需）与 ``worker_id`` / ``card_id``
    （归属，前端与排障都用得上）。模型没给 ``call_id`` 时用日志主键合成
    ``log:<id>``，保证同一行永远得到同一个键。
    """

    status = str(row.get("status") or "ok")
    ok = status == "ok"
    call_id = str(row.get("call_id") or "").strip()
    log_id = row.get("id")
    if not call_id and log_id is not None:
        call_id = f"log:{log_id}"
    entry: dict[str, Any] = {
        "call_id": call_id,
        "name": str(row.get("tool_name") or ""),
        "args": dict(row.get("args") or {}),
        "ok": ok,
        # 与 controller 的 ``_call_error`` 同一语义：失败原因必须能排障。
        "error": "" if ok else str(row.get("result_summary") or "")[:600],
    }
    worker_id = str(row.get("subagent_id") or "").strip()
    if worker_id:
        entry["worker_id"] = worker_id
    card_id = str(row.get("card_id") or "").strip()
    if card_id:
        entry["card_id"] = card_id
    if not ok:
        # 前端优先读 ``status``，blocked/error 要区分开。
        entry["status"] = status
    return entry


def require_session_id(session_id: Any) -> str:
    """会话级读取/写入的统一门禁：空 ``session_id`` 一律拒绝。"""
    sid = str(session_id or "").strip()
    if not sid:
        raise ValueError("session_id 必填：禁止无会话的全表遍历（02 §2.2 零隐式串台）")
    return sid


def normalize_relative_path(path: Any, project_root: str = "") -> str:
    """把仓库路径归一成「相对项目根、POSIX 分隔、小写」的比较键（P2-06）。

    Windows 上 ``C:\\Repo\\A.PY`` 与 ``a.py`` 是同一个文件；锚点行可能存相对路径、
    反斜杠或绝对路径，合并后做陈旧传播时必须用同一套归一规则，否则会漏标
    （比误标更危险：模型继续复用旧内容）。空路径返回 ``""``。
    """
    text = str(path or "").strip().replace("\\", "/")
    if not text:
        return ""
    root = str(project_root or "").strip().replace("\\", "/").rstrip("/")
    if root:
        if text.casefold() == root.casefold():
            return ""
        prefix = root.casefold() + "/"
        if text.casefold().startswith(prefix):
            text = text[len(root) + 1 :]
    while text.startswith("./"):
        text = text[2:]
    return text.casefold()


def _open_connection(db_path: str | Path) -> sqlite3.Connection:
    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=10.0, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# 动态 UPDATE 的列白名单：拒绝调用方把任意字段名拼进 SQL。
_RUN_WRITABLE = {
    "title",
    "goal",
    "mode",
    "phase",
    "repo_path",
    "base_branch",
    "base_commit_sha",
    "controller_session_key",
    "controller_session_id",
    "contract_md",
    "dod_commands_json",
    "plan_approved",
    "current_wave",
    "max_concurrent_workers",
    "max_card_rejections",
    "max_run_cost_usd",
    "estimated_cost_usd",
}
_CARD_WRITABLE = {
    "wave",
    "role",
    "stage",
    "ui_mode",
    "title",
    "goal",
    "ownership_json",
    "depends_on_json",
    "status",
    "attempt",
    "rejections",
    "last_rejection_reason",
    "blocked_reason",
    "human_reply",
    "subagent_id",
    "verifier_subagent_id",
    "child_session_id",
    "correlation_id",
    "worktree_path",
    "worktree_branch",
    "base_commit_sha",
    "head_commit_sha",
    "evidence_status",
    "handle_json",
    "summary",
    "last_activity_at",
}

_BOARD_KINDS = {item.value for item in BoardMessageKind}

#: ``board_messages.status`` 状态机（多智能体通讯设计 §3.2）：
#: ``queued → delivered → working → done / failed / timeout / cancelled``。
#: 不做「合法跃迁表」硬校验：超时后再补做（``timeout → done``）是真实存在
#: 的路径，把状态机写死反而会逼调用方绕库。
_BOARD_STATUSES = {
    "queued",
    "delivered",
    "working",
    "done",
    "failed",
    "timeout",
    "cancelled",
}

#: 未收口状态：投递语义里「还需要有人处理」的三种。
BOARD_OPEN_STATUSES = ("queued", "delivered", "working")

#: ``requires_reply=1`` 但调用方没给 ``deadline_at`` 时的兜底等待窗口（秒）。
#: 设计 §3.2 要求「handoff 默认 10 分钟，question 默认 5 分钟」，其余按 5 分钟；
#: 兜底是必要的：``deadline_at=0`` 等于「永不超时」，会让任务静静卡住。
_DEFAULT_REPLY_WINDOW_SECONDS = {
    "handoff": 600.0,
    "review_request": 600.0,
    "question": 300.0,
    "block": 300.0,
}
_DEFAULT_REPLY_WINDOW_FALLBACK = 300.0

_MEMORY_CATEGORIES = {"pinned_fact", "decision", "open_question", "evidence_ledger"}

#: ``merge_queue`` 可写列白名单（P2-06）：状态机只允许这些字段被更新。
_MERGE_WRITABLE = {
    "merge_level",
    "branch",
    "target_branch",
    "base_commit_sha",
    "head_commit_sha",
    "merged_commit_sha",
    "status",
    "detail",
    "pre_merge_sha",
    "changed_files_json",
    "conflict_files_json",
    "conflict_snippets_json",
    "dod_commands_json",
    "dod_rerun",
    "retry_count",
    "notify_seq",
    "notify_json",
    "repair_card_id",
}

_MERGE_JSON_COLUMNS = {
    "changed_files",
    "conflict_files",
    "conflict_snippets",
    "dod_commands",
    "notify",
}

# 项目可写列白名单（P1 初始化 git 后原地刷新 VCS 判定）：
# 只有「探测结果」类字段可改；id / root_path / created_at 一旦注册就不再变。
_PROJECT_WRITABLE = {
    "name",
    "icon",
    "color",
    "vcs_type",
    "default_base_branch",
    "default_dod_commands_json",
    "agents_md_sha256",
}

# 会话可写列白名单（P2-05 会话 CRUD）：workspace_mode / 分支 / worktree 只由
# SessionManager 在创建阶段一次写定，PATCH 不允许事后改动隔离策略。
_SESSION_WRITABLE = {
    "title",
    "status",
    "agent_mode",
    "provider_id",
    "model",
    "workspace_path",
    "workspace_mode",
    "worktree_path",
    "session_branch",
    "base_branch",
    "base_commit_sha",
    "grounding_status",
    "stale_anchor_count",
    "head_commit_sha",
    "archived_at",
}


class SwarmDB:
    """同步 SQLite DAL（WAL，单连接单写者，``BEGIN IMMEDIATE`` 写事务）。"""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._db_path = Path(db_path) if db_path is not None else AppPaths().db_path
        self._lock = threading.RLock()
        self._conn: Optional[sqlite3.Connection] = None
        self._closed = False

    # ---- 连接与事务 ---------------------------------------------------

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def connection(self) -> sqlite3.Connection:
        """返回已初始化连接（仅供同层/测试只读检查，业务优先使用 DAL 方法）。"""
        return self._get_conn()

    @property
    def schema_version(self) -> int:
        return current_version(self._get_conn())

    def _get_conn(self) -> sqlite3.Connection:
        with self._lock:
            if self._closed:
                raise RuntimeError("SwarmDB 已关闭")
            if self._conn is None:
                conn = _open_connection(self._db_path)
                try:
                    # executescript 不用：迁移器自行逐条执行，保持事务原子。
                    conn.execute(SCHEMA_MIGRATIONS_DDL)
                    apply_migrations(conn)
                except BaseException:
                    conn.close()
                    raise
                self._conn = conn
            return self._conn

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """写事务：``BEGIN IMMEDIATE`` + 提交/回滚。禁止在事务内 ``await``。"""
        with self._lock:
            conn = self._get_conn()
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
            self._closed = True

    def __enter__(self) -> "SwarmDB":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # ---- 行水合 -------------------------------------------------------

    @staticmethod
    def _card(row: sqlite3.Row | None) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["ownership"] = _json_loads(data.pop("ownership_json", "[]"), [])
        data["depends_on"] = _json_loads(data.pop("depends_on_json", "[]"), [])
        data["handle"] = _json_loads(data.pop("handle_json", "{}"), {})
        return data

    @staticmethod
    def _run(row: sqlite3.Row | None) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["dod_commands"] = _json_loads(data.pop("dod_commands_json", "[]"), [])
        data["plan_approved"] = bool(data.get("plan_approved", 0))
        return data

    @staticmethod
    def _message(row: sqlite3.Row | None) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["to_roles"] = _json_loads(data.pop("to_roles", "[]"), [])
        data["attachments"] = _json_loads(data.pop("attachments_json", "[]"), [])
        data["evidence_refs"] = _json_loads(data.pop("evidence_refs_json", "[]"), [])
        data["meta"] = _json_loads(data.pop("meta_json", "{}"), {})
        # SQLite 只有 INTEGER：投递语义的两个布尔列统一水合成 bool，
        # 否则调用方会写出 ``if message["requires_reply"] == True`` 这种隐患。
        data["requires_reply"] = bool(data.get("requires_reply", 0) or 0)
        return data

    @staticmethod
    def _turn(row: sqlite3.Row | None) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["attachments"] = _json_loads(data.pop("attachments_json", "[]"), [])
        data["tool_calls"] = _json_loads(data.pop("tool_calls_json", "[]"), [])
        # 旧行 / 未传片段时列值为空串，统一返回空列表，避免调用方分支判断。
        data["segments"] = _json_loads(data.pop("segments_json", ""), [])
        return data

    @staticmethod
    def _memory(row: sqlite3.Row | None) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["pinned_by_user"] = bool(data.get("pinned_by_user", 0))
        return data

    # ---- Project ------------------------------------------------------

    def create_project(
        self,
        *,
        name: str,
        root_path: str,
        vcs_type: str = "git",
        default_base_branch: str = "main",
        default_dod_commands: Optional[list[str]] = None,
        agents_md_sha256: str = "",
        project_id: str | None = None,
    ) -> dict[str, Any]:
        pid = project_id or _new_id("proj")
        ts = _now()
        with self.tx() as conn:
            conn.execute(
                """
                INSERT INTO projects (
                    id, name, root_path, vcs_type, default_base_branch,
                    default_dod_commands_json, agents_md_sha256, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    name,
                    root_path,
                    vcs_type,
                    default_base_branch,
                    _json_dumps(default_dod_commands or []),
                    agents_md_sha256,
                    ts,
                    ts,
                ),
            )
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
        data = dict(row)
        data["default_dod_commands"] = _json_loads(data.pop("default_dod_commands_json", "[]"), [])
        return data

    def get_project(self, project_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._get_conn().execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["default_dod_commands"] = _json_loads(data.pop("default_dod_commands_json", "[]"), [])
        return data

    def list_projects(self, limit: int = 100) -> list[dict[str, Any]]:
        """项目级列表（跨会话只读共享层，按项目而非会话聚合）。"""
        with self._lock:
            rows = (
                self._get_conn()
                .execute("SELECT * FROM projects ORDER BY updated_at DESC LIMIT ?", (int(limit),))
                .fetchall()
            )
        return [self._project(r) for r in rows]

    @staticmethod
    def _project(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["default_dod_commands"] = _json_loads(data.pop("default_dod_commands_json", "[]"), [])
        return data

    def delete_project(self, project_id: str) -> Optional[dict[str, Any]]:
        """删除项目记录并返回被删行（不存在返回 ``None``）。

        只删数据库记录：``root_path`` 指向的磁盘源码/``.git`` 一律不碰
        （05 P2-03 防敷衍红线）。外键 ``ON DELETE CASCADE`` 负责清理该项目下的
        会话/运行等从属记录。
        """
        with self.tx() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            if row is None:
                return None
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        return self._project(row)

    def update_project(self, project_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        """更新项目行（仅探测结果类字段，如 ``vcs_type`` / ``default_base_branch``）。

        为什么需要：用户对非 Git 文件夹点了「初始化 git 仓库」之后，DB 里
        ``vcs_type=plain`` 的旧快照会让会话创建被核心层拒成只读；这里原地刷新，
        不必让用户删除再重加项目（那会丢掉项目下的历史会话）。
        """
        if not fields:
            return self.get_project(project_id)
        mapped: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in _PROJECT_WRITABLE:
                raise ValueError(f"projects 不可写字段：{key}")
            mapped[key] = value
        mapped["updated_at"] = _now()
        cols = ", ".join(f"{key} = ?" for key in mapped)
        with self.tx() as conn:
            conn.execute(
                f"UPDATE projects SET {cols} WHERE id = ?",
                list(mapped.values()) + [project_id],
            )
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return self._project(row) if row else None

    # ---- SwarmSession -------------------------------------------------

    def create_session(
        self,
        *,
        project_id: str,
        title: str,
        workspace_mode: str = "isolated_worktree",
        agent_mode: str = "chat",
        provider_id: str = "",
        model: str = "",
        workspace_path: str = "",
        worktree_path: str = "",
        session_branch: str = "",
        base_branch: str = "main",
        base_commit_sha: str = "",
        head_commit_sha: str = "",
        parent_session_id: str = "",
        forked_from_turn_id: str = "",
        forked_from_wave: int | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        sid = session_id or _new_id("sess")
        ts = _now()
        with self.tx() as conn:
            conn.execute(
                """
                INSERT INTO swarm_sessions (
                    id, project_id, title, workspace_mode, agent_mode, provider_id, model,
                    workspace_path,
                    worktree_path, session_branch, base_branch, base_commit_sha,
                    head_commit_sha, parent_session_id, forked_from_turn_id,
                    forked_from_wave, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    project_id,
                    title,
                    workspace_mode,
                    agent_mode,
                    provider_id,
                    model,
                    workspace_path,
                    worktree_path,
                    session_branch,
                    base_branch,
                    base_commit_sha,
                    head_commit_sha,
                    parent_session_id,
                    forked_from_turn_id,
                    forked_from_wave,
                    ts,
                    ts,
                ),
            )
            row = conn.execute("SELECT * FROM swarm_sessions WHERE id = ?", (sid,)).fetchone()
        return dict(row)

    def get_session(self, session_id: str) -> Optional[dict[str, Any]]:
        sid = require_session_id(session_id)
        with self._lock:
            row = self._get_conn().execute("SELECT * FROM swarm_sessions WHERE id = ?", (sid,)).fetchone()
        return dict(row) if row else None

    def list_sessions(
        self, project_id: str, *, include_archived: bool = True, limit: int = 200
    ) -> list[dict[str, Any]]:
        """项目下的会话列表（按 ``updated_at`` 倒序；默认含归档，供 UI 折叠区）。"""
        sql = "SELECT * FROM swarm_sessions WHERE project_id = ?"
        params: list[Any] = [project_id]
        if not include_archived:
            sql += " AND archived_at IS NULL"
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def list_all_sessions(
        self, *, include_archived: bool = True, limit: int = 5000
    ) -> list[dict[str, Any]]:
        """跨项目列出全部会话（按 ``updated_at`` 倒序；``koven sessions export`` 用）。

        与 :meth:`list_sessions` 的差别只有一个：不按项目过滤。导出是「把本地
        数据整体带走」的场景，漏掉项目行的会话比多导出更糟。
        """

        sql = "SELECT * FROM swarm_sessions"
        params: list[Any] = []
        if not include_archived:
            sql += " WHERE archived_at IS NULL"
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def update_session(self, session_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        """更新会话展示字段（标题/状态/归档/grounding）；隔离策略不可事后改。"""
        sid = require_session_id(session_id)
        if not fields:
            return self.get_session(sid)
        mapped: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in _SESSION_WRITABLE:
                raise ValueError(f"swarm_sessions 不可写字段：{key}")
            mapped[key] = value
        mapped["updated_at"] = _now()
        cols = ", ".join(f"{key} = ?" for key in mapped)
        with self.tx() as conn:
            conn.execute(
                f"UPDATE swarm_sessions SET {cols} WHERE id = ?",
                list(mapped.values()) + [sid],
            )
            row = conn.execute("SELECT * FROM swarm_sessions WHERE id = ?", (sid,)).fetchone()
        return dict(row) if row else None

    def delete_session(self, session_id: str) -> Optional[dict[str, Any]]:
        """删除会话行并返回被删记录；关联 runs/waves/cards/locks 由外键级联清理。"""
        sid = require_session_id(session_id)
        with self.tx() as conn:
            row = conn.execute("SELECT * FROM swarm_sessions WHERE id = ?", (sid,)).fetchone()
            if row is None:
                return None
            conn.execute("DELETE FROM swarm_sessions WHERE id = ?", (sid,))
        return dict(row)

    # ---- 会话快照查询（P2-05 / P2-07）---------------------------------

    def list_waves(self, session_id: str, run_id: str) -> list[dict[str, Any]]:
        """某 Run 的波次行（按 wave 升序），仅允许带 ``session_id`` 的会话作用域。"""
        sid = require_session_id(session_id)
        with self._lock:
            rows = (
                self._get_conn()
                .execute(
                    """
                    SELECT w.* FROM waves w
                    JOIN runs r ON r.id = w.run_id
                    WHERE r.session_id = ? AND w.run_id = ?
                    ORDER BY w.wave ASC
                    """,
                    (sid, run_id),
                )
                .fetchall()
            )
        return [dict(row) for row in rows]

    def max_board_seq(self, session_id: str) -> int:
        """会话内当前最大 board 消息 seq（``GET /snapshot`` 的游标）。"""
        sid = require_session_id(session_id)
        with self._lock:
            row = (
                self._get_conn()
                .execute(
                    "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM board_messages WHERE session_id = ?",
                    (sid,),
                )
                .fetchone()
            )
        return int(row["max_seq"] or 0) if row else 0

    # ---- Run / Wave ---------------------------------------------------

    def create_run(
        self,
        *,
        session_id: str,
        title: str,
        goal: str,
        mode: str = "collab",
        project_id: str = "",
        phase: str = "planning",
        repo_path: str = "",
        base_branch: str = "main",
        base_commit_sha: str = "",
        contract_md: str = "",
        dod_commands: Optional[list[str]] = None,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        sid = require_session_id(session_id)
        rid = run_id or _new_id("run")
        ts = _now()
        with self.tx() as conn:
            session = conn.execute(
                "SELECT project_id FROM swarm_sessions WHERE id = ?", (sid,)
            ).fetchone()
            if session is None:
                raise ValueError(f"会话不存在：{sid}")
            resolved_project = str(session["project_id"])
            if project_id and project_id != resolved_project:
                raise ValueError(f"project_id 与会话不一致：{project_id} != {resolved_project}")
            conn.execute(
                """
                INSERT INTO runs (
                    id, project_id, session_id, title, goal, mode, phase, repo_path,
                    base_branch, base_commit_sha, controller_session_id, contract_md,
                    dod_commands_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    resolved_project,
                    sid,
                    title,
                    goal,
                    mode,
                    phase,
                    repo_path,
                    base_branch,
                    base_commit_sha,
                    sid,
                    contract_md,
                    _json_dumps(dod_commands or []),
                    ts,
                    ts,
                ),
            )
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (rid,)).fetchone()
        return self._run(row) or {}

    def get_run(self, session_id: str, run_id: str) -> Optional[dict[str, Any]]:
        sid = require_session_id(session_id)
        with self._lock:
            row = (
                self._get_conn()
                .execute("SELECT * FROM runs WHERE id = ? AND session_id = ?", (run_id, sid))
                .fetchone()
            )
        return self._run(row)

    def list_runs(self, session_id: str, limit: int = 30) -> list[dict[str, Any]]:
        sid = require_session_id(session_id)
        with self._lock:
            rows = (
                self._get_conn()
                .execute(
                    "SELECT * FROM runs WHERE session_id = ? ORDER BY updated_at DESC LIMIT ?",
                    (sid, int(limit)),
                )
                .fetchall()
            )
        return [self._run(r) or {} for r in rows]

    def update_run(self, session_id: str, run_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        sid = require_session_id(session_id)
        if not fields:
            return self.get_run(sid, run_id)
        mapped: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in _RUN_WRITABLE:
                raise ValueError(f"runs 不可写字段：{key}")
            if key == "dod_commands_json":
                value = _json_dumps(value)
            if key == "plan_approved":
                value = int(bool(value))
            mapped[key] = value
        mapped["updated_at"] = _now()
        cols = ", ".join(f"{key} = ?" for key in mapped)
        with self.tx() as conn:
            conn.execute(
                f"UPDATE runs SET {cols} WHERE id = ? AND session_id = ?",
                list(mapped.values()) + [run_id, sid],
            )
            row = conn.execute("SELECT * FROM runs WHERE id = ? AND session_id = ?", (run_id, sid)).fetchone()
        return self._run(row)

    def _assert_run(self, conn: sqlite3.Connection, session_id: str, run_id: str) -> None:
        row = conn.execute(
            "SELECT 1 FROM runs WHERE id = ? AND session_id = ?", (run_id, session_id)
        ).fetchone()
        if row is None:
            raise ValueError(f"run {run_id} 不属于会话 {session_id}")

    def ensure_wave(
        self,
        session_id: str,
        run_id: str,
        wave: int,
        status: str = "running",
        reset_claim: bool = False,
    ) -> None:
        sid = require_session_id(session_id)
        ts = _now()
        with self.tx() as conn:
            self._assert_run(conn, sid, run_id)
            if reset_claim:
                conn.execute(
                    """
                    INSERT INTO waves (run_id, wave, status, advance_claimed, created_at, updated_at)
                    VALUES (?, ?, ?, 0, ?, ?)
                    ON CONFLICT(run_id, wave) DO UPDATE SET
                        status = excluded.status,
                        advance_claimed = 0,
                        updated_at = excluded.updated_at
                    """,
                    (run_id, int(wave), status, ts, ts),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO waves (run_id, wave, status, advance_claimed, created_at, updated_at)
                    VALUES (?, ?, ?, 0, ?, ?)
                    ON CONFLICT(run_id, wave) DO UPDATE SET
                        status = excluded.status,
                        updated_at = excluded.updated_at
                    """,
                    (run_id, int(wave), status, ts, ts),
                )

    def try_claim_wave_advance(self, session_id: str, run_id: str, wave: int) -> bool:
        """CAS：同一 ``(run, wave)`` 只有一个调用能把 ``advance_claimed`` 从 0 置 1。"""
        sid = require_session_id(session_id)
        ts = _now()
        with self.tx() as conn:
            self._assert_run(conn, sid, run_id)
            conn.execute(
                """
                INSERT OR IGNORE INTO waves (run_id, wave, status, advance_claimed, created_at, updated_at)
                VALUES (?, ?, 'running', 0, ?, ?)
                """,
                (run_id, int(wave), ts, ts),
            )
            cur = conn.execute(
                """
                UPDATE waves
                SET advance_claimed = 1, status = 'completed', updated_at = ?
                WHERE run_id = ? AND wave = ? AND advance_claimed = 0
                """,
                (ts, run_id, int(wave)),
            )
            return cur.rowcount == 1

    def is_wave_terminal(self, session_id: str, run_id: str, wave: int) -> bool:
        cards = self.list_cards(session_id, run_id=run_id, wave=wave, limit=10_000)
        if not cards:
            return False
        for card in cards:
            if card["status"] == "developing":
                return False
            if card["status"] == "review" and str(card.get("verifier_subagent_id") or "").strip():
                return False
        return True

    # ---- Card ---------------------------------------------------------

    def create_card(
        self,
        *,
        session_id: str,
        run_id: str,
        role: str,
        title: str,
        goal: str,
        wave: int = 1,
        stage: str = "develop",
        ui_mode: str = "app",
        ownership: Optional[list[str]] = None,
        depends_on: Optional[list[str]] = None,
        status: str = "contract",
        blocked_reason: str = "",
        card_id: str | None = None,
    ) -> dict[str, Any]:
        sid = require_session_id(session_id)
        cid = card_id or _new_id("card", 6)
        ts = _now()
        with self.tx() as conn:
            self._assert_run(conn, sid, run_id)
            conn.execute(
                """
                INSERT INTO cards (
                    id, session_id, run_id, wave, role, stage, ui_mode, title, goal,
                    ownership_json, depends_on_json, status, blocked_reason,
                    last_activity_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    sid,
                    run_id,
                    int(wave),
                    role,
                    stage,
                    ui_mode,
                    title,
                    goal,
                    _json_dumps(ownership or []),
                    _json_dumps(depends_on or []),
                    status,
                    blocked_reason,
                    ts,
                    ts,
                    ts,
                ),
            )
            row = conn.execute("SELECT * FROM cards WHERE id = ?", (cid,)).fetchone()
        return self._card(row) or {}

    def get_card(self, session_id: str, card_id: str) -> Optional[dict[str, Any]]:
        sid = require_session_id(session_id)
        with self._lock:
            row = (
                self._get_conn()
                .execute("SELECT * FROM cards WHERE id = ? AND session_id = ?", (card_id, sid))
                .fetchone()
            )
        return self._card(row)

    def find_card(self, card_id: str) -> Optional[dict[str, Any]]:
        """按主键 ``cards.id`` 定位单张卡（跨会话）。

        为什么需要：看板列拖拽的 API 只有卡 id（``PATCH /cards/{card_id}``），
        没有会话上下文。``cards.id`` 是全局唯一主键，按 PK 取一行不违反「禁止
        无会话全表遍历」的约束（不是按会话扫描，也不会串台）；拿到真实
        ``session_id`` 后，后续写入仍走 :meth:`update_card` 的会话作用域。
        空 id 返回 ``None``。
        """

        cid = str(card_id or "").strip()
        if not cid:
            return None
        with self._lock:
            row = self._get_conn().execute("SELECT * FROM cards WHERE id = ?", (cid,)).fetchone()
        return self._card(row)

    def list_cards(
        self,
        session_id: str,
        run_id: str = "",
        wave: int | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        sid = require_session_id(session_id)
        sql = "SELECT * FROM cards WHERE session_id = ?"
        params: list[Any] = [sid]
        if run_id:
            sql += " AND run_id = ?"
            params.append(run_id)
        if wave is not None:
            sql += " AND wave = ?"
            params.append(int(wave))
        sql += " ORDER BY wave ASC, created_at ASC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [self._card(r) or {} for r in rows]

    def delete_card(self, session_id: str, card_id: str) -> bool:
        """删除单张卡（证据/子运行/合并项按 FK CASCADE 一并清理）。"""
        sid = require_session_id(session_id)
        with self.tx() as conn:
            cur = conn.execute("DELETE FROM cards WHERE id = ? AND session_id = ?", (card_id, sid))
            return cur.rowcount > 0

    def run_session_id(self, run_id: str) -> str:
        """反查 ``runs.session_id``（编排层只需 run_id 即可定位会话）。空 run_id 返回空串。"""
        rid = str(run_id or "").strip()
        if not rid:
            return ""
        with self._lock:
            row = self._get_conn().execute("SELECT session_id FROM runs WHERE id = ?", (rid,)).fetchone()
        return str(row["session_id"]) if row else ""

    def list_all_runs(self, limit: int = 200) -> list[dict[str, Any]]:
        """跨会话列出 Run（管理面板/批处理巡检用）；按更新时间倒序。"""
        with self._lock:
            rows = (
                self._get_conn()
                .execute("SELECT * FROM runs ORDER BY updated_at DESC LIMIT ?", (int(limit),))
                .fetchall()
            )
        return [self._run(r) or {} for r in rows]

    def find_active_run_by_controller(self, controller_key: str) -> Optional[dict[str, Any]]:
        """按架构师会话（route key 或 session id）找回最近一条未完成 Run。"""
        key = str(controller_key or "").strip()
        if not key:
            return None
        with self._lock:
            row = (
                self._get_conn()
                .execute(
                    """
                    SELECT * FROM runs
                    WHERE (controller_session_key = ? OR controller_session_id = ? OR session_id = ?)
                      AND phase NOT IN ('completed', 'cancelled')
                    ORDER BY updated_at DESC LIMIT 1
                    """,
                    (key, key, key),
                )
                .fetchone()
            )
        return self._run(row)

    def delete_run(self, session_id: str, run_id: str) -> bool:
        """删除整条 Run（waves/cards/evidence/merge 项按 FK CASCADE 清理）。"""
        sid = require_session_id(session_id)
        with self.tx() as conn:
            cur = conn.execute("DELETE FROM runs WHERE id = ? AND session_id = ?", (run_id, sid))
            return cur.rowcount > 0

    def update_card(self, session_id: str, card_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        sid = require_session_id(session_id)
        if not fields:
            return self.get_card(sid, card_id)
        mapped: dict[str, Any] = {}
        for key, value in fields.items():
            if key == "ownership":
                mapped["ownership_json"] = _json_dumps(value or [])
            elif key == "depends_on":
                mapped["depends_on_json"] = _json_dumps(value or [])
            elif key == "handle":
                mapped["handle_json"] = _json_dumps(value or {})
            elif key in _CARD_WRITABLE:
                mapped[key] = value
            else:
                raise ValueError(f"cards 不可写字段：{key}")
        mapped.setdefault("last_activity_at", _now())
        mapped["updated_at"] = _now()
        cols = ", ".join(f"{key} = ?" for key in mapped)
        with self.tx() as conn:
            conn.execute(
                f"UPDATE cards SET {cols} WHERE id = ? AND session_id = ?",
                list(mapped.values()) + [card_id, sid],
            )
            row = conn.execute(
                "SELECT * FROM cards WHERE id = ? AND session_id = ?", (card_id, sid)
            ).fetchone()
        return self._card(row)

    # ---- Card rejection log (B-A4) -----------------------------------

    def record_rejection(
        self,
        *,
        session_id: str,
        card_id: str,
        reason: str = "",
        author: str = "",
        run_id: str = "",
        created_at: float | None = None,
    ) -> dict[str, Any]:
        """追加一条打回事件（只 INSERT，不改历史行）。

        ``cards.rejections`` / ``last_rejection_reason`` 只保留累计值与最后一因，
        无法回答「谁、何时、为何」；本表按事件留痕，供快照的 ``rejections`` 聚合。
        """
        sid = require_session_id(session_id)
        cid = str(card_id or "").strip()
        if not cid:
            raise ValueError("card_rejections.card_id 必填")
        ts = float(created_at) if created_at is not None else _now()
        with self.tx() as conn:
            cur = conn.execute(
                """
                INSERT INTO card_rejections (
                    session_id, run_id, card_id, reason, author, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    str(run_id or ""),
                    cid,
                    str(reason or ""),
                    str(author or ""),
                    ts,
                ),
            )
            row = conn.execute(
                "SELECT * FROM card_rejections WHERE id = ?", (int(cur.lastrowid or 0),)
            ).fetchone()
        return self._rejection(row)

    def list_rejections(
        self,
        session_id: str,
        *,
        run_id: str = "",
        card_id: str = "",
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        """按会话（可选 run / card）列出打回事件，时间升序。"""
        sid = require_session_id(session_id)
        sql = "SELECT * FROM card_rejections WHERE session_id = ?"
        params: list[Any] = [sid]
        if run_id:
            sql += " AND run_id = ?"
            params.append(str(run_id))
        if card_id:
            sql += " AND card_id = ?"
            params.append(str(card_id))
        sql += " ORDER BY created_at ASC, id ASC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [self._rejection(row) for row in rows]

    @staticmethod
    def _rejection(row: Any) -> dict[str, Any]:
        """``card_rejections`` 行 → 前端 ``CardRejection`` 形状（``at``/``by``）。"""
        if row is None:
            return {"card_id": "", "reason": "", "at": 0.0, "by": ""}
        return {
            "card_id": str(row["card_id"] or ""),
            "reason": str(row["reason"] or ""),
            "at": float(row["created_at"] or 0.0),
            "by": str(row["author"] or ""),
        }

    def post_message(
        self,
        *,
        session_id: str,
        author: str,
        kind: str,
        body: str,
        run_id: str = "",
        card_id: str = "",
        thread_id: str = "",
        to_roles: Optional[list[str]] = None,
        reply_to_seq: int | None = None,
        attachments: Optional[list[dict[str, Any]]] = None,
        evidence_refs: Optional[list[str]] = None,
        meta: Optional[dict[str, Any]] = None,
        correlation_id: str = "",
        requires_reply: bool = False,
        deadline_at: Optional[float] = None,
        priority: str = "normal",
        status: str = "queued",
    ) -> dict[str, Any]:
        """写入一条协作板消息（含投递信封，设计 §3.1/§3.2）。

        新增参数全部带默认值——旧的单收件人/无截止调用方式行为不变：
        ``correlation_id=""``、``requires_reply=False``、``deadline_at=0``、
        ``priority="normal"``、``status="queued"``，因此既不会进待办队列，
        也不会被超时扫描命中。
        """
        sid = require_session_id(session_id)
        clean_author = str(author or "").strip()
        clean_kind = str(kind or "").strip()
        clean_body = str(body or "").strip()
        if not clean_author:
            raise ValueError("board_messages.author 必填")
        if clean_kind not in _BOARD_KINDS:
            raise ValueError(f"非法 board kind：{clean_kind!r}（见 06 §2.1）")
        if not clean_body:
            raise ValueError("board_messages.body 必填")
        if len(clean_body) > 2000:
            raise ValueError("board_messages.body 超过 2000 字符预算（06 §3.7）")
        clean_status = str(status or "").strip() or "queued"
        if clean_status not in _BOARD_STATUSES:
            raise ValueError(f"非法 board status：{clean_status!r}（见设计 §3.2）")
        clean_priority = str(priority or "").strip() or "normal"
        clean_correlation = str(correlation_id or "").strip()
        needs_reply = bool(requires_reply)
        deadline = float(deadline_at) if deadline_at is not None else 0.0
        if deadline < 0:
            raise ValueError("deadline_at 不能为负；0 表示不设截止")
        if needs_reply and deadline <= 0:
            # 设计 §3.2「deadline 必填」：调用方漏填时按 kind 兜底，
            # 否则 requires_reply 的行永远不会超时，任务就静静卡住了。
            deadline = _now() + _DEFAULT_REPLY_WINDOW_SECONDS.get(
                clean_kind, _DEFAULT_REPLY_WINDOW_FALLBACK
            )
        thread = str(thread_id or card_id or "session").strip() or "session"
        ts = _now()
        with self.tx() as conn:
            if reply_to_seq is not None:
                target = conn.execute(
                    "SELECT thread_id FROM board_messages WHERE seq = ? AND session_id = ?",
                    (int(reply_to_seq), sid),
                ).fetchone()
                if target is None:
                    raise ValueError(f"reply_to_seq={reply_to_seq} 不存在于当前会话")
                if str(target["thread_id"] or "") != thread:
                    raise ValueError("reply_to_seq 只能回复同 session、同 thread 的消息（06 §2.2）")
            cur = conn.execute(
                """
                INSERT INTO board_messages (
                    session_id, run_id, card_id, thread_id, author, to_roles, kind,
                    reply_to_seq, body, attachments_json, evidence_refs_json, meta_json,
                    correlation_id, requires_reply, deadline_at, priority, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    run_id,
                    card_id,
                    thread,
                    clean_author,
                    _json_dumps(to_roles or []),
                    clean_kind,
                    int(reply_to_seq) if reply_to_seq is not None else None,
                    clean_body,
                    _json_dumps(attachments or []),
                    _json_dumps(evidence_refs or []),
                    _json_dumps(meta or {}),
                    clean_correlation,
                    1 if needs_reply else 0,
                    deadline,
                    clean_priority,
                    clean_status,
                    ts,
                ),
            )
            row = conn.execute("SELECT * FROM board_messages WHERE seq = ?", (cur.lastrowid,)).fetchone()
        return self._message(row) or {}

    def get_message(self, session_id: str, seq: int) -> Optional[dict[str, Any]]:
        """按会话 + ``seq`` 取单条消息（跨会话必须取不到，对应 API 的 404）。"""
        sid = require_session_id(session_id)
        with self._lock:
            row = (
                self._get_conn()
                .execute(
                    "SELECT * FROM board_messages WHERE session_id = ? AND seq = ?",
                    (sid, int(seq)),
                )
                .fetchone()
            )
        return self._message(row)

    def update_message_status(
        self,
        session_id: str,
        seq: int,
        status: str,
        *,
        expected_status: str | Iterable[str] | None = None,
    ) -> Optional[dict[str, Any]]:
        """推进单条消息的投递状态，返回最新行（含 ``changed`` 布尔）。

        - ``status`` 必须是设计 §3.2 的七个取值之一，否则 ``ValueError``；
        - ``expected_status`` 提供 CAS 语义：只有当前状态落在期望集合内才改，
          否则原样返回当前行并置 ``changed=False``。超时扫描靠它抢单，
          多个扫描器同时跑也只会有一次真正「标 timeout」并升级；
        - 重复设成同一状态是幂等操作（返回 ``changed=False``，不报错）。
        """
        sid = require_session_id(session_id)
        clean_status = str(status or "").strip()
        if clean_status not in _BOARD_STATUSES:
            raise ValueError(f"非法 board status：{clean_status!r}（见设计 §3.2）")
        expected: tuple[str, ...] | None = None
        if expected_status is not None:
            if isinstance(expected_status, str):
                expected = (expected_status,)
            else:
                expected = tuple(str(item) for item in expected_status)
            unknown = [item for item in expected if item not in _BOARD_STATUSES]
            if unknown:
                raise ValueError(f"非法 expected_status：{unknown!r}")
        with self.tx() as conn:
            row = conn.execute(
                "SELECT * FROM board_messages WHERE session_id = ? AND seq = ?",
                (sid, int(seq)),
            ).fetchone()
            if row is None:
                return None
            current = str(row["status"] or "")
            if expected is not None and current not in expected:
                changed = False
            elif current == clean_status:
                # 值没变就是没改：CAS 抢单方靠这个布尔判断「是不是我抢到的」，
                # 不能把「UPDATE 命中一行」当成「状态发生了变化」。
                changed = False
            else:
                conn.execute(
                    "UPDATE board_messages SET status = ? WHERE session_id = ? AND seq = ?",
                    (clean_status, sid, int(seq)),
                )
                changed = True
                row = conn.execute(
                    "SELECT * FROM board_messages WHERE session_id = ? AND seq = ?",
                    (sid, int(seq)),
                ).fetchone()
        message = self._message(row)
        if message is not None:
            message["changed"] = changed
        return message

    def list_pending_messages(
        self, session_id: str, now: Optional[float] = None
    ) -> list[dict[str, Any]]:
        """本会话「等回复」的待办消息（``requires_reply=1`` 且状态未收口）。

        只返回 ``queued/delivered/working``：已 done/failed/timeout/cancelled 的
        不再算待办。过期的不剔除（它仍然需要有人处理），而是给每条打
        ``overdue`` 标记，并按「有截止的在前、截止早的在前」排序，UI 直接照抄。
        """
        sid = require_session_id(session_id)
        ts = float(now if now is not None else _now())
        placeholders = ", ".join("?" for _ in BOARD_OPEN_STATUSES)
        with self._lock:
            rows = (
                self._get_conn()
                .execute(
                    f"SELECT * FROM board_messages WHERE session_id = ? AND requires_reply = 1 "
                    f"AND status IN ({placeholders}) "
                    "ORDER BY CASE WHEN deadline_at > 0 THEN 0 ELSE 1 END, "
                    "deadline_at ASC, seq ASC",
                    (sid, *BOARD_OPEN_STATUSES),
                )
                .fetchall()
            )
        pending: list[dict[str, Any]] = []
        for row in rows:
            message = self._message(row) or {}
            deadline = float(message.get("deadline_at") or 0.0)
            message["overdue"] = bool(deadline > 0 and deadline <= ts)
            pending.append(message)
        return pending

    def list_overdue_messages(self, now: Optional[float] = None) -> list[dict[str, Any]]:
        """全库超时消息（跨会话，供扫描任务；``session_id`` 过滤由调用方做）。

        命中条件：``requires_reply=1``、``deadline_at > 0`` 且已到期、状态仍是
        ``queued/delivered/working``。``deadline_at=0`` 的历史行永远是「无截止」，
        不会被这条查询批量误升级。按 ``deadline_at`` 升序（最老的先处理）。
        """
        ts = float(now if now is not None else _now())
        placeholders = ", ".join("?" for _ in BOARD_OPEN_STATUSES)
        with self._lock:
            rows = (
                self._get_conn()
                .execute(
                    "SELECT * FROM board_messages WHERE requires_reply = 1 "
                    "AND deadline_at > 0 AND deadline_at <= ? "
                    f"AND status IN ({placeholders}) "
                    "ORDER BY deadline_at ASC, seq ASC",
                    (ts, *BOARD_OPEN_STATUSES),
                )
                .fetchall()
            )
        return [self._message(row) or {} for row in rows]

    def list_unescalated_timeout_messages(
        self,
        correlation_prefix: str,
        *,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """全库残留超时：``status='timeout'`` 但升级消息还没落库的行（跨会话）。

        「已升级」的唯一判据是**存在一条升级消息**：同 ``session_id``、
        ``kind='progress'``、``correlation_id = <correlation_prefix><seq>``。
        这正是 ``board_tick`` 投递升级时写入的关联键，所以查询端与投递端共用
        同一事实来源，不需要额外的 ``escalated_at`` 列——多一个标记列只会多一种
        「标记与消息不一致」的崩溃窗口。

        用途：进程在「已经把原消息 CAS 成 ``timeout``」与「升级消息落库」之间
        崩溃时，原消息永远不会再被 ``list_overdue_messages`` 命中（它已不是未收口
        状态），唯一能发现这条静默丢失的就是本查询。调用方补发即可，原消息状态
        保持 ``timeout``（那是事实，不改写）。

        - 已 ack 成 ``done`` 的消息不再出现在结果里：迟到的回复已经收口，不需要
          再补一条升级；
        - 按 ``deadline_at`` 升序（最老的先补），``limit`` 防止极端积压时一次
          读爆内存；剩余的下轮继续。

        注意：``correlation_prefix`` 由上层传入（``board`` 模块是格式的唯一
        权威），本层不硬编码投递语义。
        """

        prefix = str(correlation_prefix or "")
        if not prefix:
            raise ValueError("correlation_prefix 不能为空")
        size = int(limit)
        if size <= 0:
            raise ValueError("limit 必须是正整数")
        with self._lock:
            rows = (
                self._get_conn()
                .execute(
                    "SELECT m.* FROM board_messages AS m "
                    "WHERE m.status = 'timeout' "
                    "AND NOT EXISTS ("
                    "SELECT 1 FROM board_messages AS e "
                    "WHERE e.session_id = m.session_id "
                    "AND e.kind = 'progress' "
                    "AND e.correlation_id != '' "
                    "AND e.correlation_id = (? || m.seq)"
                    ") "
                    "ORDER BY m.deadline_at ASC, m.seq ASC LIMIT ?",
                    (prefix, size),
                )
                .fetchall()
            )
        return [self._message(row) or {} for row in rows]

    def list_messages(
        self,
        session_id: str,
        *,
        thread_id: str = "",
        card_id: str = "",
        correlation_id: str = "",
        since_seq: int = 0,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        sid = require_session_id(session_id)
        sql = "SELECT * FROM board_messages WHERE session_id = ? AND seq > ?"
        params: list[Any] = [sid, int(since_seq)]
        if thread_id:
            sql += " AND thread_id = ?"
            params.append(thread_id)
        if card_id:
            sql += " AND card_id = ?"
            params.append(card_id)
        if correlation_id:
            sql += " AND correlation_id = ?"
            params.append(correlation_id)
        sql += " ORDER BY seq ASC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [self._message(r) or {} for r in rows]

    def add_chat_turn(
        self,
        *,
        session_id: str,
        role: str,
        content: str,
        run_id: str = "",
        attachments: Optional[list[dict[str, Any]]] = None,
        tool_calls: Optional[list[dict[str, Any]]] = None,
        segments: Optional[list[dict[str, Any]]] = None,
        token_count: int = 0,
        turn_id: str | None = None,
        created_at: Optional[float] = None,
    ) -> dict[str, Any]:
        """追加一条对话轮次（``seq`` 自增）。

        ``created_at`` 允许调用方给定确定时序（导入/回填/测试）；不传则取当前时间。
        """
        sid = require_session_id(session_id)
        tid = turn_id or _new_id("turn", 6)
        ts = float(created_at) if created_at is not None else _now()
        # 不传 segments 时写入空串，与迁移默认值一致：旧调用方保持旧格式，
        # 读取时统一解析成 []；显式传 [] 则落 "[]"，可区分「明确无片段」。
        segments_json = "" if segments is None else _json_dumps(segments)
        with self.tx() as conn:
            seq_row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 AS next FROM chat_turns WHERE session_id = ?",
                (sid,),
            ).fetchone()
            seq = int(seq_row["next"] if seq_row else 1)
            conn.execute(
                """
                INSERT INTO chat_turns (
                    id, session_id, run_id, seq, role, content, attachments_json,
                    tool_calls_json, segments_json, token_count, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tid,
                    sid,
                    run_id,
                    seq,
                    role,
                    content,
                    _json_dumps(attachments or []),
                    _json_dumps(tool_calls or []),
                    segments_json,
                    int(token_count),
                    ts,
                ),
            )
            row = conn.execute("SELECT * FROM chat_turns WHERE id = ?", (tid,)).fetchone()
        return self._turn(row) or {}

    def list_turns(self, session_id: str, limit: int = 200) -> list[dict[str, Any]]:
        sid = require_session_id(session_id)
        with self._lock:
            rows = (
                self._get_conn()
                .execute(
                    "SELECT * FROM chat_turns WHERE session_id = ? ORDER BY seq ASC LIMIT ?",
                    (sid, int(limit)),
                )
                .fetchall()
            )
        return [self._turn(r) or {} for r in rows]

    def get_turn(self, session_id: str, turn_id: str) -> Optional[dict[str, Any]]:
        """按会话 + turn id 取单轮（Fork 检查点校验：跨会话 turn 必须 404）。"""
        sid = require_session_id(session_id)
        with self._lock:
            row = (
                self._get_conn()
                .execute(
                    "SELECT * FROM chat_turns WHERE session_id = ? AND id = ?",
                    (sid, str(turn_id)),
                )
                .fetchone()
            )
        return self._turn(row)

    def list_recent_turns(self, session_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """最近 ``limit`` 轮，返回按 ``seq`` 升序（快照摘要用，P2-07）。

        与 :meth:`list_turns` 的区别：后者取**最早** N 条，这里取**最新** N 条。
        快照只暴露 ``seq``/角色/≤120 字摘要，绝不返回正文（05 P2-07 红线）。
        """
        sid = require_session_id(session_id)
        with self._lock:
            rows = (
                self._get_conn()
                .execute(
                    "SELECT * FROM chat_turns WHERE session_id = ? ORDER BY seq DESC LIMIT ?",
                    (sid, int(limit)),
                )
                .fetchall()
            )
        return [self._turn(r) or {} for r in reversed(rows)]

    def list_turn_ids_after_seq(self, session_id: str, seq: int) -> set[str]:
        """``seq > 检查点`` 的 turn id 集合（Fork 过滤记忆时用，P2-07）。"""
        sid = require_session_id(session_id)
        with self._lock:
            rows = (
                self._get_conn()
                .execute(
                    "SELECT id FROM chat_turns WHERE session_id = ? AND seq > ?",
                    (sid, int(seq)),
                )
                .fetchall()
            )
        return {str(row["id"]) for row in rows}

    def mark_turns_compacted(
        self,
        *,
        session_id: str,
        turn_ids: Iterable[str],
        group_id: str = "",
        now: Optional[float] = None,
    ) -> int:
        """把早期 ``chat_turns`` 标为已折叠（A-009 / P3-08 确定性折叠）。

        只改 ``is_compacted`` / ``compacted_group_id`` 两列，**不删除正文**：
        折叠必须可审计、可回滚；``is_compacted=1`` 表示该轮已由机械索引代表。
        幂等：已折叠的轮次不会被重复计数。返回本次真正标记的行数。
        """
        sid = require_session_id(session_id)
        ids = [str(tid) for tid in (turn_ids or []) if str(tid or "").strip()]
        if not ids:
            return 0
        group = str(group_id or "").strip() or _new_id("cmp", 6)
        ts = float(now if now is not None else _now())
        marked = 0
        with self.tx() as conn:
            for tid in ids:
                cursor = conn.execute(
                    "UPDATE chat_turns SET is_compacted = 1, compacted_group_id = ? "
                    "WHERE session_id = ? AND id = ? AND is_compacted = 0",
                    (group, sid, tid),
                )
                marked += int(cursor.rowcount or 0)
            if marked:
                conn.execute(
                    "UPDATE swarm_sessions SET compaction_count = compaction_count + 1, "
                    "updated_at = ? WHERE id = ?",
                    (ts, sid),
                )
        return marked

    # ---- Context anchors ---------------------------------------------

    def upsert_context_anchor(
        self,
        *,
        session_id: str,
        anchor_type: str,
        target_path: str,
        workspace_key: str = "session",
        project_id: str = "",
        run_id: str = "",
        symbol_name: str = "",
        line_start: int = 0,
        line_end: int = 0,
        repo_commit_sha: str = "",
        content_sha256: str = "",
        file_mtime: float = 0.0,
        file_size: int = 0,
        status: str = "fresh",
        stale_reason: str = "",
        anchor_id: str | None = None,
        event_source: str = "session",
        event_reason: str = "",
    ) -> dict[str, Any]:
        """按 ``(session, workspace_key, anchor_type, path, symbol, lines)`` 幂等刷新。

        ``workspace_key`` 是作用域边界：同会话的 ``session`` Worktree 与
        ``card:<id>`` 子 Worktree 读同一文件时各自保留一条锚点，互不覆盖。

        A-011：每次刷新都在**同一事务内**追加一条 ``anchor_events``，用实际发生的
        状态迁移决定事件名（``fresh`` / ``refreshed`` / ``stale`` / ``missing`` /
        ``unknown``）。``event_source`` 记录触发方（``session`` / ``card:<id>`` /
        ``fork`` / ``watcher``），默认 ``session`` 不改变既有调用方语义。
        """
        sid = require_session_id(session_id)
        clean_workspace = str(workspace_key or "session").strip() or "session"
        clean_path = str(target_path or "").strip()
        clean_type = str(anchor_type or "").strip()
        if not clean_path or not clean_type:
            raise ValueError("anchor_type 与 target_path 必填")
        ts = _now()
        with self.tx() as conn:
            if project_id:
                resolved_project = project_id
            else:
                session = conn.execute(
                    "SELECT project_id FROM swarm_sessions WHERE id = ?", (sid,)
                ).fetchone()
                if session is None:
                    raise ValueError(f"会话不存在：{sid}")
                resolved_project = str(session["project_id"])
            existing = conn.execute(
                """
                SELECT * FROM context_anchors
                WHERE session_id = ? AND workspace_key = ? AND anchor_type = ?
                  AND target_path = ? AND symbol_name = ? AND line_start = ? AND line_end = ?
                """,
                (sid, clean_workspace, clean_type, clean_path, symbol_name, int(line_start), int(line_end)),
            ).fetchone()
            conn.execute(
                """
                INSERT INTO context_anchors (
                    id, project_id, session_id, run_id, workspace_key, anchor_type,
                    target_path, symbol_name, line_start, line_end, repo_commit_sha,
                    content_sha256, file_mtime, file_size, status, stale_reason,
                    last_verified_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, workspace_key, anchor_type, target_path, symbol_name, line_start, line_end)
                DO UPDATE SET
                    run_id = excluded.run_id,
                    repo_commit_sha = excluded.repo_commit_sha,
                    content_sha256 = excluded.content_sha256,
                    file_mtime = excluded.file_mtime,
                    file_size = excluded.file_size,
                    status = excluded.status,
                    stale_reason = excluded.stale_reason,
                    last_verified_at = excluded.last_verified_at
                """,
                (
                    anchor_id or _new_id("anc", 8),
                    resolved_project,
                    sid,
                    run_id,
                    clean_workspace,
                    clean_type,
                    clean_path,
                    symbol_name,
                    int(line_start),
                    int(line_end),
                    repo_commit_sha,
                    content_sha256,
                    float(file_mtime),
                    int(file_size),
                    status,
                    stale_reason,
                    ts,
                    ts,
                ),
            )
            row = conn.execute(
                """
                SELECT * FROM context_anchors
                WHERE session_id = ? AND workspace_key = ? AND anchor_type = ?
                  AND target_path = ? AND symbol_name = ? AND line_start = ? AND line_end = ?
                """,
                (sid, clean_workspace, clean_type, clean_path, symbol_name, int(line_start), int(line_end)),
            ).fetchone()
            old_sha = str(existing["content_sha256"] or "") if existing is not None else ""
            new_sha = str(content_sha256 or "")
            if status in ("stale", "missing", "unknown"):
                event = str(status)
            elif existing is not None and old_sha and new_sha and old_sha != new_sha:
                event = "refreshed"
            else:
                event = "fresh"
            self._append_anchor_event(
                conn,
                session_id=sid,
                target_path=clean_path,
                event=event,
                workspace_key=clean_workspace,
                anchor_type=clean_type,
                old_sha256=old_sha,
                new_sha256=new_sha,
                reason=str(event_reason or stale_reason or ""),
                source=str(event_source or "session"),
                merge_id="",
                created_at=ts,
            )
        return dict(row) if row else {}

    def list_anchors(
        self,
        session_id: str,
        *,
        workspace_key: str = "",
        target_path: str = "",
        status: str = "",
        created_before: float | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        sid = require_session_id(session_id)
        sql = "SELECT * FROM context_anchors WHERE session_id = ?"
        params: list[Any] = [sid]
        if workspace_key:
            sql += " AND workspace_key = ?"
            params.append(workspace_key)
        if target_path:
            sql += " AND target_path = ?"
            params.append(target_path)
        if status:
            sql += " AND status = ?"
            params.append(status)
        if created_before is not None:
            sql += " AND created_at <= ?"
            params.append(float(created_before))
        sql += " ORDER BY created_at ASC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # ---- Anchor events（A-011：append-only 状态流）---------------------

    ANCHOR_EVENTS: tuple[str, ...] = ("fresh", "refreshed", "stale", "missing", "unknown")

    def _append_anchor_event(
        self,
        conn: sqlite3.Connection,
        *,
        session_id: str,
        target_path: str,
        event: str,
        workspace_key: str = "session",
        anchor_type: str = "",
        old_sha256: str = "",
        new_sha256: str = "",
        reason: str = "",
        source: str = "session",
        merge_id: str = "",
        created_at: float | None = None,
    ) -> dict[str, Any]:
        """在既有事务内追加一行（调用方必须已持有 ``tx()``）。"""
        sid = require_session_id(session_id)
        clean_event = str(event or "").strip()
        if clean_event not in self.ANCHOR_EVENTS:
            raise ValueError(f"非法锚点事件：{event!r}；允许 {self.ANCHOR_EVENTS}")
        clean_path = str(target_path or "").strip()
        if not clean_path:
            raise ValueError("target_path 必填")
        clean_source = str(source or "session").strip() or "session"
        if not (
            clean_source in ("session", "merge", "fork", "watcher")
            or clean_source.startswith("card:")
        ):
            raise ValueError(f"非法锚点事件来源：{source!r}")
        ts = float(created_at if created_at is not None else _now())
        seq_row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 AS next FROM anchor_events WHERE session_id = ?",
            (sid,),
        ).fetchone()
        seq = int(seq_row["next"] if seq_row else 1)
        cursor = conn.execute(
            """
            INSERT INTO anchor_events (
                session_id, workspace_key, target_path, anchor_type, event,
                old_sha256, new_sha256, reason, source, merge_id, seq, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sid,
                str(workspace_key or "session").strip() or "session",
                clean_path,
                str(anchor_type or ""),
                clean_event,
                str(old_sha256 or ""),
                str(new_sha256 or ""),
                str(reason or ""),
                clean_source,
                str(merge_id or ""),
                seq,
                ts,
            ),
        )
        row = conn.execute(
            "SELECT * FROM anchor_events WHERE id = ?", (cursor.lastrowid,)
        ).fetchone()
        return dict(row) if row else {}

    def record_anchor_event(
        self,
        *,
        session_id: str,
        target_path: str,
        event: str,
        workspace_key: str = "session",
        anchor_type: str = "",
        old_sha256: str = "",
        new_sha256: str = "",
        reason: str = "",
        source: str = "session",
        merge_id: str = "",
        created_at: float | None = None,
    ) -> dict[str, Any]:
        """独立事务追加一条锚点事件（手工补记 / 测试 / 外部工具用）。

        正常路径（upsert / stale 传播 / watcher）应在自己的事务里调用
        :meth:`_append_anchor_event`，保证「状态投影」与「事件流」同进同退。
        """
        with self.tx() as conn:
            return self._append_anchor_event(
                conn,
                session_id=session_id,
                target_path=target_path,
                event=event,
                workspace_key=workspace_key,
                anchor_type=anchor_type,
                old_sha256=old_sha256,
                new_sha256=new_sha256,
                reason=reason,
                source=source,
                merge_id=merge_id,
                created_at=created_at,
            )

    def list_anchor_events(
        self,
        session_id: str,
        *,
        target_path: str = "",
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """按时间正序回放某会话（或某路径）的锚点状态变迁。"""
        sid = require_session_id(session_id)
        sql = "SELECT * FROM anchor_events WHERE session_id = ?"
        params: list[Any] = [sid]
        if target_path:
            sql += " AND target_path = ?"
            params.append(str(target_path))
        sql += " ORDER BY created_at ASC, seq ASC, id ASC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def mark_project_anchors_stale(
        self,
        project_id: str,
        paths: Iterable[str],
        *,
        reason: str,
        exclude_session_id: str = "",
        project_root: str = "",
        limit: int = 10_000,
        source: str = "merge",
        merge_id: str = "",
    ) -> list[dict[str, Any]]:
        """项目级陈旧传播：命中变更文件的**其他会话**锚点一律标 ``stale``。

        跨会话批量失效是 Merge Queue 状态机的项目级职责（02 §3.3），因此这里
        允许按 ``project_id`` 扫描；``exclude_session_id`` 用于排除合并发起方
        自己的锚点（它刚提交，自己知道内容）。已被标 stale 的行不重复更新。
        """
        targets = {
            normalize_relative_path(path, project_root)
            for path in (paths or [])
            if str(path or "").strip()
        }
        targets.discard("")
        if not targets:
            return []
        with self.tx() as conn:
            rows = conn.execute(
                """
                SELECT * FROM context_anchors
                WHERE project_id = ? AND status != 'stale' AND session_id != ?
                  AND session_id IN (
                      SELECT id FROM swarm_sessions
                      WHERE project_id = ? AND archived_at IS NULL
                  )
                ORDER BY created_at ASC LIMIT ?
                """,
                (project_id, exclude_session_id, project_id, int(limit)),
            ).fetchall()
            updated: list[dict[str, Any]] = []
            ts = _now()
            for raw in rows:
                row = dict(raw)
                key = normalize_relative_path(row.get("target_path"), project_root)
                if key not in targets:
                    continue
                conn.execute(
                    "UPDATE context_anchors SET status = 'stale', stale_reason = ? "
                    "WHERE id = ? AND status != 'stale'",
                    (reason, row["id"]),
                )
                row["status"] = "stale"
                row["stale_reason"] = reason
                row["last_verified_at"] = ts
                self._append_anchor_event(
                    conn,
                    session_id=str(row["session_id"]),
                    target_path=str(row.get("target_path") or ""),
                    event="stale",
                    workspace_key=str(row.get("workspace_key") or "session"),
                    anchor_type=str(row.get("anchor_type") or ""),
                    old_sha256=str(row.get("content_sha256") or ""),
                    new_sha256="",
                    reason=str(reason or ""),
                    source=str(source or "merge"),
                    merge_id=str(merge_id or ""),
                    created_at=ts,
                )
                updated.append(row)
        return updated

    def refresh_session_grounding(self, session_id: str) -> dict[str, int]:
        """按真实锚点重算 ``stale_anchor_count`` 与 ``grounding_status``。

        ``unknown``（没有基线哈希、无法判断是否新鲜）**绝不能**算 healthy：
        它表示「锚点无法自证」，必须把会话拖到 ``degraded``。
        """
        sid = require_session_id(session_id)
        with self.tx() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN status = 'stale' THEN 1 ELSE 0 END) AS stale,
                    SUM(CASE WHEN status = 'unknown' THEN 1 ELSE 0 END) AS unknown
                FROM context_anchors WHERE session_id = ?
                """,
                (sid,),
            ).fetchone()
            total = int((row["total"] if row else 0) or 0)
            stale = int((row["stale"] if row else 0) or 0)
            unknown = int((row["unknown"] if row else 0) or 0)
            if stale:
                grounding = "stale"
            elif unknown:
                grounding = "degraded"
            else:
                grounding = "healthy"
            conn.execute(
                "UPDATE swarm_sessions SET stale_anchor_count = ?, grounding_status = ?, updated_at = ? "
                "WHERE id = ?",
                (stale, grounding, _now(), sid),
            )
        return {"total": total, "stale": stale, "unknown": unknown}

    # ---- Working memory ----------------------------------------------

    def add_memory_item(
        self,
        *,
        session_id: str,
        category: str,
        title: str,
        content: str,
        project_id: str = "",
        run_id: str = "",
        status: str = "active",
        anchor_id: str = "",
        evidence_id: str = "",
        source_role: str = "architect",
        source_turn_id: str = "",
        source_turn_seq: int | None = None,
        pinned_by_user: bool = False,
        item_id: str | None = None,
        created_at: float | None = None,
    ) -> dict[str, Any]:
        sid = require_session_id(session_id)
        clean_category = str(category or "").strip()
        if clean_category not in _MEMORY_CATEGORIES:
            raise ValueError(f"非法记忆分区：{clean_category!r}")
        mid = item_id or _new_id("mem", 6)
        ts = _now()
        # Fork 继承时保留源条目的 created_at（检查点审计需要原始时间）。
        created_ts = float(created_at) if created_at is not None else ts
        with self.tx() as conn:
            if project_id:
                resolved_project = project_id
            else:
                session = conn.execute(
                    "SELECT project_id FROM swarm_sessions WHERE id = ?", (sid,)
                ).fetchone()
                if session is None:
                    raise ValueError(f"会话不存在：{sid}")
                resolved_project = str(session["project_id"])
            # 单调水位：与写入同一事务取当前最大 turn 序号（无 turn 时为 0）。
            # 时间戳在 Windows 上粒度约 15.6ms，不能作为 Fork 检查点判据。
            if source_turn_seq is None:
                seq_row = conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) AS seq FROM chat_turns WHERE session_id = ?",
                    (sid,),
                ).fetchone()
                resolved_turn_seq: int | None = int(seq_row["seq"] if seq_row else 0)
            else:
                resolved_turn_seq = int(source_turn_seq)
            conn.execute(
                """
                INSERT INTO working_memory_items (
                    id, project_id, session_id, run_id, category, title, content, status,
                    anchor_id, evidence_id, source_role, source_turn_id, source_turn_seq,
                    pinned_by_user, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    resolved_project,
                    sid,
                    run_id,
                    clean_category,
                    title,
                    content,
                    status,
                    anchor_id,
                    evidence_id,
                    source_role,
                    source_turn_id,
                    resolved_turn_seq,
                    int(bool(pinned_by_user)),
                    created_ts,
                    ts,
                ),
            )
            row = conn.execute("SELECT * FROM working_memory_items WHERE id = ?", (mid,)).fetchone()
        return self._memory(row) or {}

    def list_memory(
        self,
        session_id: str,
        *,
        category: str = "",
        status: str = "",
        created_before: float | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        sid = require_session_id(session_id)
        sql = "SELECT * FROM working_memory_items WHERE session_id = ?"
        params: list[Any] = [sid]
        if category:
            sql += " AND category = ?"
            params.append(category)
        if status:
            sql += " AND status = ?"
            params.append(status)
        if created_before is not None:
            sql += " AND created_at <= ?"
            params.append(float(created_before))
        sql += " ORDER BY created_at ASC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [self._memory(r) or {} for r in rows]

    # ---- External session references（P2-07）---------------------------

    @staticmethod
    def _reference(row: sqlite3.Row | None) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["snapshot"] = _json_loads(data.get("snapshot_md"), {})
        return data

    def create_session_reference(
        self,
        *,
        project_id: str,
        target_session_id: str,
        source_session_id: str,
        ref_type: str,
        title: str,
        snapshot_md: str,
        source_commit_sha: str = "",
        source_run_id: str = "",
        status: str = "valid",
        ref_id: str | None = None,
    ) -> dict[str, Any]:
        """落一条只读引用（``target_*`` = 被引用会话，``source_*`` = 引用方）。"""
        rid = ref_id or _new_id("ref", 8)
        ts = _now()
        with self.tx() as conn:
            conn.execute(
                """
                INSERT INTO session_references (
                    id, project_id, target_session_id, source_session_id, source_run_id,
                    ref_type, title, snapshot_md, source_commit_sha, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    project_id,
                    require_session_id(target_session_id),
                    require_session_id(source_session_id),
                    source_run_id,
                    ref_type,
                    title,
                    snapshot_md,
                    source_commit_sha,
                    status,
                    ts,
                ),
            )
            row = conn.execute("SELECT * FROM session_references WHERE id = ?", (rid,)).fetchone()
        return self._reference(row) or {}

    def get_session_reference(self, ref_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = (
                self._get_conn()
                .execute("SELECT * FROM session_references WHERE id = ?", (str(ref_id),))
                .fetchone()
            )
        return self._reference(row)

    def list_session_references(
        self,
        source_session_id: str,
        *,
        target_session_id: str = "",
        status: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """某个**引用方**会话声明的全部外部引用（按创建时间倒序）。"""
        sid = require_session_id(source_session_id)
        sql = "SELECT * FROM session_references WHERE source_session_id = ?"
        params: list[Any] = [sid]
        if target_session_id:
            sql += " AND target_session_id = ?"
            params.append(target_session_id)
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [self._reference(r) or {} for r in rows]

    def update_session_reference(self, ref_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        """只允许刷新 ``status`` 与 ``snapshot_md``（惰性校验的唯一写入口）。"""
        allowed = {"status", "snapshot_md"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"session_references 不可写字段：{sorted(unknown)}")
        if not fields:
            return self.get_session_reference(ref_id)
        cols = ", ".join(f"{key} = ?" for key in fields)
        with self.tx() as conn:
            conn.execute(
                f"UPDATE session_references SET {cols} WHERE id = ?",
                list(fields.values()) + [str(ref_id)],
            )
            row = conn.execute("SELECT * FROM session_references WHERE id = ?", (ref_id,)).fetchone()
        return self._reference(row)

    # ---- Evidence / tool logs / cost ---------------------------------

    def add_evidence(
        self,
        *,
        session_id: str,
        run_id: str,
        card_id: str,
        actor_role: str,
        kind: str,
        command: str = "",
        cwd: str = "",
        exit_code: int | None = None,
        output_excerpt: str = "",
        output_sha256: str = "",
        files_touched: Optional[list[str]] = None,
        commit_sha: str = "",
        attempt: int = 1,
        evidence_id: str | None = None,
    ) -> dict[str, Any]:
        sid = require_session_id(session_id)
        eid = evidence_id or _new_id("ev", 8)
        with self.tx() as conn:
            self._assert_run(conn, sid, run_id)
            card = conn.execute(
                "SELECT 1 FROM cards WHERE id = ? AND session_id = ?", (card_id, sid)
            ).fetchone()
            if card is None:
                raise ValueError(f"card {card_id} 不属于会话 {sid}")
            conn.execute(
                """
                INSERT INTO evidence_records (
                    id, session_id, run_id, card_id, attempt, actor_role, kind, command,
                    cwd, exit_code, output_excerpt, output_sha256, files_touched_json,
                    commit_sha, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    sid,
                    run_id,
                    card_id,
                    int(attempt),
                    actor_role,
                    kind,
                    command,
                    cwd,
                    exit_code,
                    output_excerpt,
                    output_sha256,
                    _json_dumps(files_touched or []),
                    commit_sha,
                    _now(),
                ),
            )
            row = conn.execute("SELECT * FROM evidence_records WHERE id = ?", (eid,)).fetchone()
        data = dict(row)
        data["files_touched"] = _json_loads(data.pop("files_touched_json", "[]"), [])
        return data

    def evidence_counts(self, session_id: str, *, run_id: str = "") -> dict[str, int]:
        """按 card_id 统计证据条数（看板「依据 N」用，避免每卡一次查询）。"""
        sid = require_session_id(session_id)
        sql = "SELECT card_id, COUNT(*) AS n FROM evidence_records WHERE session_id = ?"
        params: list[Any] = [sid]
        if run_id:
            sql += " AND run_id = ?"
            params.append(run_id)
        sql += " GROUP BY card_id"
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return {str(row["card_id"]): int(row["n"]) for row in rows if str(row["card_id"] or "")}

    # ---- 会话卡计数（B-A3） ---------------------------------------------

    _CARD_COUNTS_SQL = (
        "SELECT session_id, COUNT(*) AS total,"
        " COALESCE(SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END), 0) AS done"
        " FROM cards WHERE session_id IN ({placeholders}) GROUP BY session_id"
    )

    def card_counts(self, session_id: str) -> dict[str, int]:
        """按会话聚合卡片进度 ``{done, total}``（单条 SQL，不逐卡查询）。

        ``total`` 是该会话全部卡片数，``done`` 是 ``status = 'done'`` 的卡片数；
        空会话返回 ``{done: 0, total: 0}``（真实零，不是缺省猜测）。
        """
        sid = require_session_id(session_id)
        return self.card_counts_by_session([sid]).get(sid, {"done": 0, "total": 0})

    def card_counts_by_session(self, session_ids: list[str]) -> dict[str, dict[str, int]]:
        """批量版本：一次 ``GROUP BY session_id`` 查询覆盖传入的全部会话。

        会话 ID 分片执行（SQLite 变量上限），分片数远小于会话数，避免逐会话查询的
        N+1；未出现在结果里的会话按 ``{done: 0, total: 0}`` 补齐。
        """
        ids: list[str] = []
        for raw in session_ids:
            sid = require_session_id(raw)
            if sid not in ids:
                ids.append(sid)
        if not ids:
            return {}
        out: dict[str, dict[str, int]] = {sid: {"done": 0, "total": 0} for sid in ids}
        with self._lock:
            conn = self._get_conn()
            for start in range(0, len(ids), 900):
                chunk = ids[start : start + 900]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    self._CARD_COUNTS_SQL.format(placeholders=placeholders), chunk
                ).fetchall()
                for row in rows:
                    sid = str(row["session_id"] or "")
                    if not sid:
                        continue
                    out[sid] = {"done": int(row["done"] or 0), "total": int(row["total"] or 0)}
        return out

    # ---- 成员活跃时间（团队面板 presence / last_active_at） ----------------

    _MEMBER_LAST_ACTIVE_SQL = """
        SELECT role, MAX(ts) AS last_active_at FROM (
            SELECT role AS role, updated_at AS ts
              FROM cards WHERE session_id = ?
            UNION ALL
            SELECT author AS role, created_at AS ts
              FROM board_messages WHERE session_id = ?
            UNION ALL
            SELECT 'architect' AS role, created_at AS ts
              FROM llm_requests WHERE session_id = ? AND purpose = 'chat'
        ) GROUP BY role
    """

    def member_last_active(self, session_id: str) -> dict[str, float]:
        """每个角色的最近活动时间（epoch 秒）；没有真实行就不出现在结果里。

        三个唯一来源（不合成、不补 0）：

        - ``cards.updated_at``（按 ``cards.role``）；
        - ``board_messages.created_at``（按 ``author``）；
        - ``llm_requests.created_at``（``purpose = 'chat'`` 归属 ``architect``：
          普通对话是用户与架构师的唯一链路，台账没有角色列）。

        非内置角色（例如 ``system`` 作者）会原样返回，由调用方按 ``RoleId`` 过滤。
        """
        sid = require_session_id(session_id)
        with self._lock:
            rows = self._get_conn().execute(
                self._MEMBER_LAST_ACTIVE_SQL, (sid, sid, sid)
            ).fetchall()
        result: dict[str, float] = {}
        for row in rows:
            role = str(row["role"] or "")
            if not role:
                continue
            result[role] = float(row["last_active_at"])
        return result

    def list_evidence(self, session_id: str, *, card_id: str = "", limit: int = 200) -> list[dict[str, Any]]:
        sid = require_session_id(session_id)
        sql = "SELECT * FROM evidence_records WHERE session_id = ?"
        params: list[Any] = [sid]
        if card_id:
            sql += " AND card_id = ?"
            params.append(card_id)
        sql += " ORDER BY created_at ASC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            data["files_touched"] = _json_loads(data.pop("files_touched_json", "[]"), [])
            out.append(data)
        return out

    def log_tool_execution(
        self,
        *,
        session_id: str,
        actor_role: str,
        tool_name: str,
        run_id: str = "",
        card_id: str = "",
        subagent_id: str = "",
        args: Optional[dict[str, Any]] = None,
        result_summary: str = "",
        status: str = "ok",
        duration_ms: int = 0,
        created_at: Optional[float] = None,
    ) -> dict[str, Any]:
        """写一条工具执行日志（``result_summary`` 是持久化的工具输出）。

        ``created_at`` 允许调用方给定确定时序（导入/回填/测试）；不传则用当前时间。
        该时间同时是 :meth:`prune_session_tool_outputs` 判定「本条属于哪一轮」的依据。
        """

        sid = require_session_id(session_id)
        ts = float(created_at) if created_at is not None else _now()
        with self.tx() as conn:
            cur = conn.execute(
                """
                INSERT INTO tool_execution_logs (
                    session_id, run_id, card_id, subagent_id, actor_role, tool_name,
                    args_json, result_summary, status, duration_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    run_id,
                    card_id,
                    subagent_id,
                    actor_role,
                    tool_name,
                    _json_dumps(args or {}),
                    result_summary,
                    status,
                    int(duration_ms),
                    ts,
                ),
            )
            row = conn.execute(
                "SELECT * FROM tool_execution_logs WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        data = dict(row)
        data["args"] = _json_loads(data.pop("args_json", "{}"), {})
        return data

    def list_tool_logs(self, session_id: str, *, card_id: str = "", limit: int = 200) -> list[dict[str, Any]]:
        sid = require_session_id(session_id)
        sql = "SELECT * FROM tool_execution_logs WHERE session_id = ?"
        params: list[Any] = [sid]
        if card_id:
            sql += " AND card_id = ?"
            params.append(card_id)
        sql += " ORDER BY id ASC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            data["args"] = _json_loads(data.pop("args_json", "{}"), {})
            out.append(data)
        return out

    def list_tool_logs_since(
        self, session_id: str, *, since: float = 0.0, limit: int = 2_000
    ) -> list[dict[str, Any]]:
        """``created_at >= since`` 的工具日志，按主键升序（= 真实执行顺序）。

        给「把历史工具输出回填进模型上下文」用（chat 历史注入）：只取需要的那段
        时间窗，避免每轮都把整张日志表读进内存。``limit`` 是硬上限，超出时保留
        最早的行（``id`` 升序）——注入侧只关心最近窗口，调用方按 ``since`` 收窄即可。
        """

        sid = require_session_id(session_id)
        with self._lock:
            rows = (
                self._get_conn()
                .execute(
                    """
                    SELECT * FROM tool_execution_logs
                    WHERE session_id = ? AND created_at >= ?
                    ORDER BY id ASC LIMIT ?
                    """,
                    (sid, float(since), int(limit)),
                )
                .fetchall()
            )
        out: list[dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            data["args"] = _json_loads(data.pop("args_json", "{}"), {})
            out.append(data)
        return out

    def overwrite_tool_log_summary(self, log_id: int, summary: str) -> bool:
        """把一条工具日志的 ``result_summary`` 换成裁剪占位行（只改这一列）。

        返回是否命中了一行。裁剪是破坏性操作，调用方必须先用
        :meth:`record_tool_prune_run` 留痕再改写；这里只做最小 UPDATE。
        """

        with self.tx() as conn:
            cur = conn.execute(
                "UPDATE tool_execution_logs SET result_summary = ? WHERE id = ?",
                (str(summary), int(log_id)),
            )
            return int(cur.rowcount or 0) > 0

    def record_tool_prune_run(
        self,
        *,
        session_id: str,
        turn_seq: int,
        tool: str,
        chars: int,
        created_at: Optional[float] = None,
    ) -> dict[str, Any]:
        """追加一条裁剪审计（只 INSERT，不改历史行）。

        ``turn_seq`` 是 ``chat_turns.seq`` 口径（该工具输出所属的 user 轮）；
        无法定位所属轮时写 ``0``，不编一个轮号。
        """

        sid = require_session_id(session_id)
        ts = float(created_at) if created_at is not None else _now()
        with self.tx() as conn:
            cur = conn.execute(
                """
                INSERT INTO tool_prune_runs (session_id, turn_seq, tool, chars, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (sid, int(turn_seq), str(tool or ""), int(chars), ts),
            )
            row = conn.execute(
                "SELECT * FROM tool_prune_runs WHERE id = ?", (int(cur.lastrowid or 0),)
            ).fetchone()
        data = dict(row) if row else {}
        data["chars"] = int(data.get("chars") or 0)
        data["turn_seq"] = int(data.get("turn_seq") or 0)
        return data

    def list_tool_prune_runs(self, session_id: str, *, limit: int = 10_000) -> list[dict[str, Any]]:
        """按会话列出裁剪审计行（时间升序），供 UI/排障回读。"""

        sid = require_session_id(session_id)
        with self._lock:
            rows = (
                self._get_conn()
                .execute(
                    "SELECT * FROM tool_prune_runs WHERE session_id = ? ORDER BY id ASC LIMIT ?",
                    (sid, int(limit)),
                )
                .fetchall()
            )
        out: list[dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            data["chars"] = int(data.get("chars") or 0)
            data["turn_seq"] = int(data.get("turn_seq") or 0)
            out.append(data)
        return out

    def pending_run_tool_calls(self, session_id: str, run_id: str) -> list[dict[str, Any]]:
        """本 Run 里**尚未写进任何 chat turn** 的子代理工具调用。

        worker 比 controller 先跑完时，实时追加找不到本轮 turn；``_persist_turn``
        收尾时用这里把漏掉的调用补进本轮。去重跨本 Run 的全部 turn，因此同一
        调用不会被后续轮次重复追加。
        """

        sid = require_session_id(session_id)
        rid = str(run_id or "").strip()
        if not rid:
            return []
        with self._lock:
            conn = self._get_conn()
            turn_rows = conn.execute(
                "SELECT tool_calls_json FROM chat_turns WHERE session_id = ? AND run_id = ?",
                (sid, rid),
            ).fetchall()
            log_rows = conn.execute(
                "SELECT * FROM tool_execution_logs WHERE session_id = ? AND run_id = ? ORDER BY id ASC",
                (sid, rid),
            ).fetchall()
        seen: set[str] = set()
        for row in turn_rows:
            for call in _json_loads(row["tool_calls_json"], []):
                key = tool_call_dedupe_key(call) if isinstance(call, Mapping) else ""
                if key:
                    seen.add(key)
        out: list[dict[str, Any]] = []
        for row in log_rows:
            data = dict(row)
            data["args"] = _json_loads(data.pop("args_json", "{}"), {})
            entry = tool_call_from_log(data)
            key = tool_call_dedupe_key(entry)
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            out.append(entry)
        return out

    def append_run_tool_calls(
        self,
        *,
        session_id: str,
        run_id: str,
        calls: Iterable[Mapping[str, Any]],
    ) -> Optional[dict[str, Any]]:
        """把子代理工具调用实时并入本 Run 最近一条 architect turn。

        找不到本轮 turn（worker 比 controller 先跑完）时返回 ``None``，由
        :meth:`pending_run_tool_calls` 在 ``_persist_turn`` 时补写；两条路径共用
        ``call_id`` 去重规则，所以不会写重。``run_id`` 为空（chat 内委派，没有
        Run 归属）时直接跳过，不污染 chat 轮。
        """

        sid = require_session_id(session_id)
        rid = str(run_id or "").strip()
        incoming = [dict(call) for call in (calls or []) if isinstance(call, Mapping)]
        if not rid or not incoming:
            return None
        with self.tx() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_turns WHERE session_id = ? AND run_id = ? ORDER BY seq ASC",
                (sid, rid),
            ).fetchall()
            if not rows:
                return None
            target = next(
                (row for row in reversed(rows) if str(row["role"]) == "architect"), None
            )
            if target is None:
                return None
            seen: set[str] = set()
            for row in rows:
                for call in _json_loads(row["tool_calls_json"], []):
                    key = tool_call_dedupe_key(call) if isinstance(call, Mapping) else ""
                    if key:
                        seen.add(key)
            additions: list[dict[str, Any]] = []
            for call in incoming:
                key = tool_call_dedupe_key(call)
                if key and key in seen:
                    continue
                if key:
                    seen.add(key)
                additions.append(call)
            if not additions:
                return self._turn(target)
            merged = _json_loads(target["tool_calls_json"], []) + additions
            conn.execute(
                "UPDATE chat_turns SET tool_calls_json = ? WHERE id = ?",
                (_json_dumps(merged), target["id"]),
            )
            updated = conn.execute(
                "SELECT * FROM chat_turns WHERE id = ?", (target["id"],)
            ).fetchone()
        return self._turn(updated)

    def add_cost_entry(
        self,
        *,
        session_id: str,
        run_id: str,
        card_id: str = "",
        actor_role: str = "",
        model: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> float:
        sid = require_session_id(session_id)
        ts = _now()
        with self.tx() as conn:
            run = conn.execute(
                "SELECT project_id FROM runs WHERE id = ? AND session_id = ?", (run_id, sid)
            ).fetchone()
            if run is None:
                raise ValueError(f"run {run_id} 不属于会话 {sid}")
            conn.execute(
                """
                INSERT INTO cost_ledger (
                    project_id, session_id, run_id, card_id, actor_role, model,
                    input_tokens, output_tokens, cost_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(run["project_id"]),
                    sid,
                    run_id,
                    card_id,
                    actor_role,
                    model,
                    int(input_tokens),
                    int(output_tokens),
                    float(cost_usd),
                    ts,
                ),
            )
            conn.execute(
                "UPDATE runs SET estimated_cost_usd = estimated_cost_usd + ?, updated_at = ? "
                "WHERE id = ? AND session_id = ?",
                (float(cost_usd), ts, run_id, sid),
            )
            row = conn.execute(
                "SELECT estimated_cost_usd FROM runs WHERE id = ? AND session_id = ?", (run_id, sid)
            ).fetchone()
        return float(row["estimated_cost_usd"]) if row else float(cost_usd)

    # ---- LLM 调用台账（A-010 / P3-02） -------------------------------
    LLM_PURPOSES: tuple[str, ...] = ("chat", "compaction", "probe")

    def add_llm_request(
        self,
        *,
        session_id: str = "",
        run_id: str = "",
        card_id: str = "",
        provider: str = "",
        model: str = "",
        purpose: str = "chat",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cached_tokens: int = 0,
        latency_ms: int = 0,
        error_code: str = "",
        attempt_no: int = 1,
    ) -> int:
        """写一行 ``llm_requests``（成功与失败都写），返回自增 id。

        ``purpose=probe`` 允许空 ``session_id``（连接测试不属于任何会话）；
        其余用途必须带会话，保持 02 §2.2 的零串台约束。
        """
        kind = str(purpose or "chat").strip()
        if kind not in self.LLM_PURPOSES:
            raise ValueError(f"非法 purpose：{purpose!r}；允许 {self.LLM_PURPOSES}")
        sid = str(session_id or "").strip()
        if kind != "probe":
            sid = require_session_id(sid)
        with self.tx() as conn:
            cursor = conn.execute(
                """
                INSERT INTO llm_requests (
                    session_id, run_id, card_id, provider, model, purpose,
                    prompt_tokens, completion_tokens, cached_tokens, latency_ms,
                    error_code, attempt_no, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    str(run_id or ""),
                    str(card_id or ""),
                    str(provider or ""),
                    str(model or ""),
                    kind,
                    int(prompt_tokens),
                    int(completion_tokens),
                    int(cached_tokens),
                    int(latency_ms),
                    str(error_code or ""),
                    max(1, int(attempt_no)),
                    _now(),
                ),
            )
            return int(cursor.lastrowid or 0)

    def list_llm_requests(self, session_id: str, limit: int = 500) -> list[dict[str, Any]]:
        """按时间正序返回会话的 LLM 调用台账（空 session 一律拒绝）。"""
        sid = require_session_id(session_id)
        with self._lock:
            rows = self._get_conn().execute(
                "SELECT * FROM llm_requests WHERE session_id = ? ORDER BY id ASC LIMIT ?",
                (sid, int(limit)),
            ).fetchall()
        return [dict(row) for row in rows]

    def latest_llm_request(
        self, session_id: str, *, lookback: int = 50
    ) -> Optional[dict[str, Any]]:
        """最近一条**成功**调用（``error_code = ''``）的用量行；没有则 ``None``。

        ``lookback`` 限制回溯范围：只在「该会话最近 ``lookback`` 条台账」里找
        成功行，防止一次失败风暴之后去翻一条早已过期的历史（也不需要全表扫描
        一个长会话）。默认 50 覆盖常见的 fallback / 重试链。

        返回字段：``id / provider / model / prompt_tokens / completion_tokens /
        cached_tokens / latency_ms / created_at``。失败行（``error_code`` 非空）
        **绝不**被当成「最近成功行」——那样会把 429 的空用量显示成真实 0。
        """
        sid = require_session_id(session_id)
        span = max(1, int(lookback))
        with self._lock:
            row = self._get_conn().execute(
                """
                SELECT id, provider, model, prompt_tokens, completion_tokens,
                       cached_tokens, latency_ms, created_at
                FROM (
                    SELECT * FROM llm_requests
                    WHERE session_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                )
                WHERE error_code = ''
                ORDER BY id DESC
                LIMIT 1
                """,
                (sid, span),
            ).fetchone()
        return dict(row) if row else None

    def llm_request_totals(self, session_id: str) -> dict[str, Any]:
        """会话台账聚合（全部行，成功与失败都算）：条数与各字段求和。

        空会话返回全 0（求和恒等元；调用方若需要区分「没有数据」请先看
        :meth:`latest_llm_request` 或 ``requests`` 是否为 0）。本方法当前只供
        后续成本/回放统计使用，REST 不直接暴露。
        """
        sid = require_session_id(session_id)
        with self._lock:
            row = self._get_conn().execute(
                """
                SELECT COUNT(*) AS requests,
                       COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                       COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                       COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(latency_ms), 0) AS latency_ms
                FROM llm_requests
                WHERE session_id = ?
                """,
                (sid,),
            ).fetchone()
        return dict(row) if row else {
            "requests": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "cached_tokens": 0,
            "latency_ms": 0,
        }

    def llm_request_usage_by_role(self, session_id: str) -> list[dict[str, Any]]:
        """Measured token breakdown per actor role (successful rows only, no cost fields)."""
        sid = require_session_id(session_id)
        with self._lock:
            rows = self._get_conn().execute(
                """
                SELECT COALESCE(
                           NULLIF(c.role, ''),
                           CASE WHEN r.purpose = 'chat' THEN 'architect' ELSE r.purpose END
                       ) AS role,
                       COUNT(*) AS requests,
                       SUM(r.prompt_tokens) AS prompt_tokens,
                       SUM(r.completion_tokens) AS completion_tokens,
                       SUM(r.cached_tokens) AS cached_tokens
                FROM llm_requests r
                LEFT JOIN cards c ON c.id = r.card_id AND r.card_id != ''
                WHERE r.session_id = ? AND r.error_code = ''
                GROUP BY role
                ORDER BY (SUM(r.prompt_tokens) + SUM(r.completion_tokens)) DESC, role ASC
                """,
                (sid,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            prompt = int(row["prompt_tokens"] or 0)
            completion = int(row["completion_tokens"] or 0)
            cached = int(row["cached_tokens"] or 0)
            out.append(
                {
                    "role": str(row["role"] or "architect"),
                    "requests": int(row["requests"] or 0),
                    "prompt_tokens": prompt,
                    "completion_tokens": completion,
                    "cached_tokens": cached,
                    "total_tokens": prompt + completion,
                }
            )
        return out

    # ---- Workspace locks ---------------------------------------------

    def acquire_lock(
        self,
        *,
        project_id: str,
        session_id: str,
        lock_scope: str,
        resource_key: str,
        run_id: str = "",
        card_id: str = "",
        lock_id: str | None = None,
        owner_pid: int = 0,
        ttl_seconds: float = 0.0,
        meta: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        sid = require_session_id(session_id)
        lid = lock_id or _new_id("lock", 8)
        ts = _now()
        with self.tx() as conn:
            conn.execute(
                """
                INSERT INTO workspace_locks (
                    id, project_id, session_id, run_id, card_id, lock_scope,
                    resource_key, acquired_at, heartbeat_at, owner_pid, ttl_seconds, meta_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lid,
                    project_id,
                    sid,
                    run_id,
                    card_id,
                    lock_scope,
                    resource_key,
                    ts,
                    ts,
                    int(owner_pid),
                    float(ttl_seconds),
                    _json_dumps(meta or {}),
                ),
            )
            row = conn.execute("SELECT * FROM workspace_locks WHERE id = ?", (lid,)).fetchone()
        return dict(row)

    def release_lock(self, lock_id: str, *, session_id: str) -> bool:
        """只允许持有会话释放自己的锁；全局清理由启动对账完成。"""
        sid = require_session_id(session_id)
        with self.tx() as conn:
            cur = conn.execute(
                "UPDATE workspace_locks SET released_at = ? "
                "WHERE id = ? AND session_id = ? AND released_at IS NULL",
                (_now(), lock_id, sid),
            )
            return cur.rowcount > 0

    def list_active_locks(self, project_id: str, *, lock_scope: str = "") -> list[dict[str, Any]]:
        """项目级锁视图（``workspace_locks`` 是跨会话只读状态，不是会话私有数据）。"""
        sql = "SELECT * FROM workspace_locks WHERE project_id = ? AND released_at IS NULL"
        params: list[Any] = [project_id]
        if lock_scope:
            sql += " AND lock_scope = ?"
            params.append(lock_scope)
        sql += " ORDER BY acquired_at ASC"
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # ---- Merge queue（P2-06 两级串行合并状态机）----------------------

    @staticmethod
    def _merge(row: sqlite3.Row | None) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["changed_files"] = _json_loads(data.pop("changed_files_json", "[]"), [])
        data["conflict_files"] = _json_loads(data.pop("conflict_files_json", "[]"), [])
        data["conflict_snippets"] = _json_loads(data.pop("conflict_snippets_json", "{}"), {})
        data["dod_commands"] = _json_loads(data.pop("dod_commands_json", "[]"), [])
        data["notify"] = _json_loads(data.pop("notify_json", "{}"), {})
        data["dod_rerun"] = bool(data.get("dod_rerun") or 0)
        return data

    def create_merge_item(
        self,
        *,
        project_id: str,
        session_id: str,
        run_id: str,
        branch: str,
        target_branch: str,
        merge_level: str = "session_to_base",
        card_id: str = "",
        base_commit_sha: str = "",
        head_commit_sha: str = "",
        pre_merge_sha: str = "",
        status: str = "queued",
        detail: str = "",
        dod_commands: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """入队一条合并项（FIFO 由自增 ``id`` 保证）。"""
        sid = require_session_id(session_id)
        ts = _now()
        with self.tx() as conn:
            self._assert_run(conn, sid, run_id)
            cur = conn.execute(
                """
                INSERT INTO merge_queue (
                    project_id, session_id, run_id, card_id, merge_level, branch,
                    target_branch, base_commit_sha, head_commit_sha, pre_merge_sha,
                    status, detail, dod_commands_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    sid,
                    run_id,
                    card_id,
                    merge_level,
                    branch,
                    target_branch,
                    base_commit_sha,
                    head_commit_sha,
                    pre_merge_sha,
                    status,
                    detail,
                    _json_dumps(dod_commands or []),
                    ts,
                    ts,
                ),
            )
            row = conn.execute(
                "SELECT * FROM merge_queue WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        return self._merge(row) or {}

    def get_merge_item(self, merge_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = (
                self._get_conn()
                .execute("SELECT * FROM merge_queue WHERE id = ?", (int(merge_id),))
                .fetchone()
            )
        return self._merge(row)

    def list_merge_items(
        self,
        project_id: str = "",
        *,
        session_id: str = "",
        status: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """项目级合并队列视图（按 id 升序 = FIFO）；项目聚合不是会话私有数据。"""
        sql = "SELECT * FROM merge_queue WHERE 1 = 1"
        params: list[Any] = []
        if project_id:
            sql += " AND project_id = ?"
            params.append(project_id)
        if session_id:
            sql += " AND session_id = ?"
            params.append(session_id)
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY id ASC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._get_conn().execute(sql, params).fetchall()
        return [self._merge(r) or {} for r in rows]

    def update_merge_item(self, merge_id: int, **fields: Any) -> Optional[dict[str, Any]]:
        """更新合并项状态；JSON 字段允许传 list/dict 自动序列化。"""
        if not fields:
            return self.get_merge_item(merge_id)
        mapped: dict[str, Any] = {}
        for key, value in fields.items():
            if key in _MERGE_JSON_COLUMNS:
                mapped[f"{key}_json"] = _json_dumps(value)
            elif key == "dod_rerun":
                mapped["dod_rerun"] = int(bool(value))
            elif key in _MERGE_WRITABLE:
                mapped[key] = value
            else:
                raise ValueError(f"merge_queue 不可写字段：{key}")
        mapped["updated_at"] = _now()
        cols = ", ".join(f"{key} = ?" for key in mapped)
        with self.tx() as conn:
            conn.execute(
                f"UPDATE merge_queue SET {cols} WHERE id = ?",
                list(mapped.values()) + [int(merge_id)],
            )
            row = conn.execute("SELECT * FROM merge_queue WHERE id = ?", (int(merge_id),)).fetchone()
        return self._merge(row)

    # ---- 启动对账 / 看门狗 -------------------------------------------

    def reconcile_interrupted_on_startup(self) -> int:
        """启动对账：释放孤儿锁、在途卡片置 ``interrupted``、Run 暂停并留系统消息。"""
        ts = _now()
        with self.tx() as conn:
            conn.execute(
                "UPDATE workspace_locks SET released_at = ? WHERE released_at IS NULL", (ts,)
            )
            stale = conn.execute(
                "SELECT id, session_id, run_id, title FROM cards WHERE status IN ('developing', 'review')"
            ).fetchall()
            if not stale:
                return 0
            conn.execute(
                """
                UPDATE cards
                SET status = 'interrupted', verifier_subagent_id = '', updated_at = ?
                WHERE status IN ('developing', 'review')
                """,
                (ts,),
            )
            affected_runs = {str(row["run_id"]) for row in stale}
            for run_id in affected_runs:
                conn.execute(
                    "UPDATE runs SET phase = 'paused', updated_at = ? "
                    "WHERE id = ? AND phase IN ('running', 'verifying')",
                    (ts, run_id),
                )
            by_session: dict[str, int] = {}
            for row in stale:
                by_session[str(row["session_id"])] = by_session.get(str(row["session_id"]), 0) + 1
            for session_id, count in by_session.items():
                conn.execute(
                    """
                    INSERT INTO board_messages (
                        session_id, run_id, card_id, thread_id, author, to_roles, kind,
                        body, meta_json, created_at
                    ) VALUES (?, '', '', 'session', 'system', '[]', 'progress', ?, ?, ?)
                    """,
                    (
                        session_id,
                        f"检测到宿主进程重启：{count} 张未完成卡片已标记为 interrupted，"
                        "可在卡片抽屉中从断点继续。",
                        _json_dumps({"reason": "startup_reconcile", "affected_cards": count}),
                        ts,
                    ),
                )
        return len(stale)

    def check_stalled_cards(
        self,
        session_id: str,
        run_id: str,
        timeout_seconds: int,
        *,
        now: float | None = None,
        mark_blocked: bool = True,
    ) -> list[dict[str, Any]]:
        """超时无活动的在途卡片：可选标 ``blocked`` 并写入协作板提醒。"""
        sid = require_session_id(session_id)
        if timeout_seconds <= 0:
            return []
        current = float(now if now is not None else _now())
        stalled: list[dict[str, Any]] = []
        for card in self.list_cards(sid, run_id=run_id, limit=10_000):
            is_active_dev = card["status"] == "developing"
            is_active_ver = card["status"] == "review" and bool(
                str(card.get("verifier_subagent_id") or "").strip()
            )
            if not (is_active_dev or is_active_ver):
                continue
            age = current - float(card.get("last_activity_at") or current)
            if age <= float(timeout_seconds):
                continue
            if not mark_blocked:
                stalled.append(card)
                continue
            reason = (
                f"Watchdog timeout: no activity for {int(age)}s "
                f"(limit {int(timeout_seconds)}s)."
            )
            updated = self.update_card(
                sid,
                card["id"],
                status="blocked",
                blocked_reason=reason,
                verifier_subagent_id="",
                last_activity_at=card.get("last_activity_at") or current,
            )
            self.post_message(
                session_id=sid,
                run_id=run_id,
                card_id=card["id"],
                thread_id=card["id"],
                author="system",
                kind="progress",
                body=reason,
                meta={"watchdog": True, "timeout_seconds": int(timeout_seconds)},
            )
            stalled.append(updated or card)
        return stalled

    # ---- 压缩写前日志（A-009 / 05 P3-03） ----------------------------
    COMPACTION_REASONS: tuple[str, ...] = ("pressure", "overflow", "manual")
    COMPACTION_STAGES: tuple[str, ...] = (
        "started",
        "pruned",
        "summarized",
        "committed",
        "failed",
    )
    COMPACTION_TERMINAL_STAGES: tuple[str, ...] = ("committed", "failed")
    #: 允许的状态推进（A-009 顺序固定：started → pruned → summarized → committed）。
    #: ``failed`` 可从任何非终态进入；终态不可再改，避免「压缩失败又变成功」。
    COMPACTION_TRANSITIONS: dict[str, tuple[str, ...]] = {
        "started": ("pruned", "failed"),
        "pruned": ("summarized", "committed", "failed"),
        "summarized": ("committed", "failed"),
        "committed": (),
        "failed": (),
    }

    @staticmethod
    def _compaction(row: sqlite3.Row | None) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        data = dict(row)
        data["meta"] = _json_loads(data.pop("meta_json", "{}"), {})
        return data

    def _require_compaction_run(self, conn: sqlite3.Connection, run_id: int) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM compaction_runs WHERE id = ?", (int(run_id),)).fetchone()
        if row is None:
            raise ValueError(f"compaction_runs 不存在：{run_id!r}")
        return row

    @staticmethod
    def _transition_meta(
        current: Mapping[str, Any],
        stage: str,
        *,
        extra: Optional[Mapping[str, Any]],
        now: float,
        freed_tokens: int,
    ) -> dict[str, Any]:
        meta = dict(current or {})
        history = list(meta.pop("transitions", []) or [])
        history.append(
            {
                "stage": stage,
                "at": now,
                "freed_tokens": int(freed_tokens),
                "detail": {str(k): v for k, v in dict(extra or {}).items()},
            }
        )
        meta["transitions"] = history
        for key, value in dict(extra or {}).items():
            meta[str(key)] = value
        return meta

    def start_compaction_run(
        self,
        *,
        session_id: str,
        run_id: str = "",
        wave_no: int = 0,
        reason: str = "pressure",
        meta: Optional[Mapping[str, Any]] = None,
        shadowed_from_seq: Optional[int] = None,
        shadowed_to_seq: Optional[int] = None,
        now: Optional[float] = None,
    ) -> int:
        """写 ``stage='started'`` 的写前日志，返回压缩运行 id。

        A-009：进入任何压缩动作（剪枝/折叠/handoff）**之前**必须先有这一行；
        崩溃留下的 ``started`` 且未结束记录就是可检测的孤儿锁。
        """
        sid = require_session_id(session_id)
        kind = str(reason or "pressure").strip()
        if kind not in self.COMPACTION_REASONS:
            raise ValueError(f"非法压缩 reason：{reason!r}；允许 {self.COMPACTION_REASONS}")
        for label, value in (("shadowed_from_seq", shadowed_from_seq), ("shadowed_to_seq", shadowed_to_seq)):
            if value is not None and int(value) < 0:
                raise ValueError(f"{label} 不能为负")
        ts = float(now if now is not None else _now())
        payload = self._transition_meta({}, "started", extra=meta, now=ts, freed_tokens=0)
        with self.tx() as conn:
            cursor = conn.execute(
                """
                INSERT INTO compaction_runs (
                    session_id, run_id, wave_no, reason, stage,
                    shadowed_from_seq, shadowed_to_seq, freed_tokens,
                    started_at, ended_at, error_code, meta_json
                ) VALUES (?, ?, ?, ?, 'started', ?, ?, 0, ?, NULL, '', ?)
                """,
                (
                    sid,
                    str(run_id or ""),
                    int(wave_no),
                    kind,
                    int(shadowed_from_seq) if shadowed_from_seq is not None else None,
                    int(shadowed_to_seq) if shadowed_to_seq is not None else None,
                    ts,
                    _json_dumps(payload),
                ),
            )
            return int(cursor.lastrowid or 0)

    def advance_compaction_run(
        self,
        run_id: int,
        stage: str,
        *,
        shadowed_from_seq: Optional[int] = None,
        shadowed_to_seq: Optional[int] = None,
        freed_tokens: Optional[int] = None,
        meta: Optional[Mapping[str, Any]] = None,
        now: Optional[float] = None,
    ) -> dict[str, Any]:
        """推进非终态阶段（``pruned`` / ``summarized``），仅允许 A-009 顺序。

        更新用 ``WHERE id = ? AND stage = ?`` 做 CAS：并发重复推进或对终态再推进
        都会失败，绝不悄悄覆盖别人写下的失败记录。
        """
        target = str(stage or "").strip()
        if target not in ("pruned", "summarized"):
            raise ValueError(f"advance 只接受 pruned/summarized：{stage!r}")
        if freed_tokens is not None and int(freed_tokens) < 0:
            raise ValueError("freed_tokens 不能为负")
        ts = float(now if now is not None else _now())
        with self.tx() as conn:
            row = self._require_compaction_run(conn, run_id)
            current = str(row["stage"])
            if target not in self.COMPACTION_TRANSITIONS.get(current, ()):
                raise ValueError(f"非法压缩阶段推进：{current} -> {target}")
            freed = int(freed_tokens) if freed_tokens is not None else int(row["freed_tokens"] or 0)
            payload = self._transition_meta(
                (self._compaction(row) or {}).get("meta", {}),
                target,
                extra=meta,
                now=ts,
                freed_tokens=freed,
            )
            cursor = conn.execute(
                """
                UPDATE compaction_runs
                SET stage = ?,
                    shadowed_from_seq = COALESCE(?, shadowed_from_seq),
                    shadowed_to_seq = COALESCE(?, shadowed_to_seq),
                    freed_tokens = ?,
                    error_code = '',
                    meta_json = ?
                WHERE id = ? AND stage = ? AND ended_at IS NULL
                """,
                (
                    target,
                    int(shadowed_from_seq) if shadowed_from_seq is not None else None,
                    int(shadowed_to_seq) if shadowed_to_seq is not None else None,
                    freed,
                    _json_dumps(payload),
                    int(run_id),
                    current,
                ),
            )
            if cursor.rowcount != 1:  # pragma: no cover - 单连接单写者下的防御
                raise ValueError(f"compaction_runs 并发推进失败：{run_id!r}")
            updated = conn.execute("SELECT * FROM compaction_runs WHERE id = ?", (int(run_id),)).fetchone()
        return self._compaction(updated) or {}

    def finish_compaction_run(
        self,
        run_id: int,
        *,
        stage: str = "committed",
        error_code: str = "",
        freed_tokens: Optional[int] = None,
        meta: Optional[Mapping[str, Any]] = None,
        now: Optional[float] = None,
    ) -> dict[str, Any]:
        """写终态：``committed`` 或 ``failed``（失败必须带 ``error_code``）。

        幂等：重复 finish 到同一终态返回现有行；已终态改判一律 ``ValueError``。
        """
        target = str(stage or "committed").strip()
        if target not in self.COMPACTION_TERMINAL_STAGES:
            raise ValueError(f"finish 只接受 committed/failed：{stage!r}")
        code = str(error_code or "").strip()
        if target == "failed" and not code:
            raise ValueError("压缩失败必须写 error_code（否则无法自证失败原因）")
        if freed_tokens is not None and int(freed_tokens) < 0:
            raise ValueError("freed_tokens 不能为负")
        ts = float(now if now is not None else _now())
        with self.tx() as conn:
            row = self._require_compaction_run(conn, run_id)
            current = str(row["stage"])
            if current == target:
                return self._compaction(row) or {}
            if target not in self.COMPACTION_TRANSITIONS.get(current, ()):
                raise ValueError(f"非法压缩终态：{current} -> {target}")
            freed = int(freed_tokens) if freed_tokens is not None else int(row["freed_tokens"] or 0)
            payload = self._transition_meta(
                (self._compaction(row) or {}).get("meta", {}),
                target,
                extra={**(dict(meta or {})), **({"error_code": code} if code else {})},
                now=ts,
                freed_tokens=freed,
            )
            conn.execute(
                """
                UPDATE compaction_runs
                SET stage = ?, freed_tokens = ?, ended_at = ?, error_code = ?, meta_json = ?
                WHERE id = ? AND stage = ?
                """,
                (target, freed, ts, code, _json_dumps(payload), int(run_id), current),
            )
            updated = conn.execute("SELECT * FROM compaction_runs WHERE id = ?", (int(run_id),)).fetchone()
        return self._compaction(updated) or {}

    def list_compaction_runs(
        self,
        session_id: str,
        *,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """按 id 升序列出会话的压缩记录（只读，快照取摘要用）。

        ``meta.summary`` 若存在即为该组的折叠索引文本；调用方自行按 stage 过滤。
        """
        sid = require_session_id(session_id)
        with self._lock:
            rows = (
                self._get_conn()
                .execute(
                    "SELECT * FROM compaction_runs WHERE session_id = ? "
                    "ORDER BY id DESC LIMIT ?",
                    (sid, max(1, int(limit))),
                )
                .fetchall()
            )
        return [self._compaction(row) or {} for row in reversed(rows)]

    def list_orphan_compaction_runs(
        self,
        *,
        older_than_seconds: float = 600.0,
        now: Optional[float] = None,
    ) -> list[dict[str, Any]]:
        """列出超过 ``older_than_seconds``（默认 10 分钟）仍未结束的 ``started``。

        只读；调用方负责把它们 ``finish_compaction_run(stage='failed',
        error_code='ORPHANED')``，从而把「压缩中崩溃」变成可审计的事实。
        """
        if float(older_than_seconds) < 0:
            raise ValueError("older_than_seconds 不能为负")
        cutoff = float(now if now is not None else _now()) - float(older_than_seconds)
        with self._lock:
            rows = (
                self._get_conn()
                .execute(
                    """
                    SELECT * FROM compaction_runs
                    WHERE stage = 'started' AND ended_at IS NULL AND started_at <= ?
                    ORDER BY started_at ASC, id ASC
                    """,
                    (cutoff,),
                )
                .fetchall()
            )
        return [self._compaction(row) or {} for row in rows]

    # ---- 通知中心（v15） ----------------------------------------------
    @staticmethod
    def _notification(row: sqlite3.Row | None) -> Optional[dict[str, Any]]:
        """水合一行通知：``read`` 是 ``read_at IS NOT NULL`` 的派生布尔。"""

        if row is None:
            return None
        data = dict(row)
        data["read"] = data.get("read_at") is not None
        return data

    def add_notification(
        self,
        *,
        kind: str,
        title: str,
        body: str = "",
        level: str = "info",
        project_id: str = "",
        session_id: str = "",
        run_id: str = "",
        card_id: str = "",
        source: str = "",
        source_id: str = "",
        dedupe_key: Optional[str] = None,
        created_at: Optional[float] = None,
    ) -> dict[str, Any]:
        """追加一条通知（收件箱是 append-only，不改历史行）。

        ``dedupe_key`` 非空时按部分唯一索引幂等：同一 ``dedupe_key`` 只会有一条，
        重复触发返回**已有行**（调用方据此不重复提醒）。品牌不补默认标题——
        ``kind`` / ``title`` 必填，缺了就是调用方的 bug。
        """

        kind_text = str(kind or "").strip()
        title_text = str(title or "").strip()
        if not kind_text:
            raise ValueError("通知 kind 必填")
        if not title_text:
            raise ValueError("通知 title 必填")
        key = str(dedupe_key).strip() if dedupe_key is not None else ""
        dedupe: Optional[str] = key or None
        ts = float(created_at if created_at is not None else _now())
        nid = _new_id("ntf")
        inserted = False
        with self.tx() as conn:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO notifications (
                    id, project_id, session_id, run_id, card_id, kind, level,
                    title, body, source, source_id, dedupe_key, read_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (
                    nid,
                    str(project_id or ""),
                    str(session_id or ""),
                    str(run_id or ""),
                    str(card_id or ""),
                    kind_text,
                    str(level or "info"),
                    title_text,
                    str(body or ""),
                    str(source or ""),
                    str(source_id or ""),
                    dedupe,
                    ts,
                ),
            )
            inserted = int(cursor.rowcount or 0) > 0
            if inserted:
                row = conn.execute("SELECT * FROM notifications WHERE id = ?", (nid,)).fetchone()
            elif dedupe:
                row = conn.execute(
                    "SELECT * FROM notifications WHERE dedupe_key = ?", (dedupe,)
                ).fetchone()
            else:  # pragma: no cover - 无 dedupe 时 INSERT 不会失败
                row = None
        return self._notification(row) or {}

    def get_notification(self, notification_id: str) -> Optional[dict[str, Any]]:
        nid = str(notification_id or "").strip()
        if not nid:
            return None
        with self._lock:
            row = (
                self._get_conn()
                .execute("SELECT * FROM notifications WHERE id = ?", (nid,))
                .fetchone()
            )
        return self._notification(row)

    def list_notifications(
        self,
        *,
        session_id: str = "",
        unread_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """按时间倒序列出通知。

        这里**不做会话门禁**：通知是"用户收件箱"，不是 swarm 会话状态；
        ``session_id`` 只是可选过滤条件（空 = 全部会话）。
        """

        clauses: list[str] = []
        params: list[Any] = []
        sid = str(session_id or "").strip()
        if sid:
            clauses.append("session_id = ?")
            params.append(sid)
        if unread_only:
            clauses.append("read_at IS NULL")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT * FROM notifications {where} "
            "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
        )
        with self._lock:
            rows = (
                self._get_conn()
                .execute(sql, params + [max(1, int(limit)), max(0, int(offset))])
                .fetchall()
            )
        return [self._notification(row) or {} for row in rows]

    def count_notifications(
        self, *, session_id: str = "", unread_only: bool = False
    ) -> int:
        """统计通知条数（``unread_only`` 只算未读）。"""

        clauses: list[str] = []
        params: list[Any] = []
        sid = str(session_id or "").strip()
        if sid:
            clauses.append("session_id = ?")
            params.append(sid)
        if unread_only:
            clauses.append("read_at IS NULL")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            row = (
                self._get_conn()
                .execute(f"SELECT COUNT(*) FROM notifications {where}", params)
                .fetchone()
            )
        return int(row[0] or 0) if row else 0

    def count_unread_notifications(self, *, session_id: str = "") -> int:
        """:meth:`count_notifications` 的未读别名。"""

        return self.count_notifications(session_id=session_id, unread_only=True)

    def mark_notification_read(
        self, notification_id: str, *, now: Optional[float] = None
    ) -> Optional[dict[str, Any]]:
        """标记单条已读（幂等：已读行的 ``read_at`` 不被覆盖）。"""

        nid = str(notification_id or "").strip()
        if not nid:
            return None
        ts = float(now if now is not None else _now())
        with self.tx() as conn:
            row = conn.execute("SELECT * FROM notifications WHERE id = ?", (nid,)).fetchone()
            if row is None:
                return None
            if row["read_at"] is None:
                conn.execute(
                    "UPDATE notifications SET read_at = ? WHERE id = ? AND read_at IS NULL",
                    (ts, nid),
                )
                row = conn.execute(
                    "SELECT * FROM notifications WHERE id = ?", (nid,)
                ).fetchone()
        return self._notification(row)

    def mark_all_notifications_read(
        self, *, session_id: str = "", now: Optional[float] = None
    ) -> int:
        """把（可选会话范围内的）未读全部置已读，返回本次实际更新条数。"""

        ts = float(now if now is not None else _now())
        sid = str(session_id or "").strip()
        with self.tx() as conn:
            if sid:
                cursor = conn.execute(
                    "UPDATE notifications SET read_at = ? WHERE read_at IS NULL AND session_id = ?",
                    (ts, sid),
                )
            else:
                cursor = conn.execute(
                    "UPDATE notifications SET read_at = ? WHERE read_at IS NULL", (ts,)
                )
            return int(cursor.rowcount or 0)

    # ---- 命令审批（v15） ----------------------------------------------
    @staticmethod
    def _approval(row: sqlite3.Row | None) -> Optional[dict[str, Any]]:
        """水合一行审批：``args_json`` 在边界解析为 ``args`` 字典。"""

        if row is None:
            return None
        data = dict(row)
        data["args"] = _json_loads(data.pop("args_json", "{}"), {})
        return data

    def create_tool_approval(
        self,
        *,
        tool_name: str,
        args: Mapping[str, Any] | None = None,
        session_id: str = "",
        run_id: str = "",
        card_id: str = "",
        worker_id: str = "",
        role: str = "",
        reason: str = "",
        timeout_s: float = 0.0,
        requested_at: Optional[float] = None,
    ) -> dict[str, Any]:
        """落一条 ``pending`` 审批，返回完整行（``args`` 已解析）。"""

        tool = str(tool_name or "").strip()
        if not tool:
            raise ValueError("审批必须带 tool_name")
        ts = float(requested_at if requested_at is not None else _now())
        timeout = float(timeout_s or 0.0)
        expires = ts + timeout if timeout > 0 else 0.0
        aid = _new_id("apr")
        with self.tx() as conn:
            conn.execute(
                """
                INSERT INTO tool_approvals (
                    id, session_id, run_id, card_id, worker_id, role, tool_name,
                    args_json, reason, status, scope, decided_by, decision_note,
                    requested_at, expires_at, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 'once', '', '', ?, ?, NULL)
                """,
                (
                    aid,
                    str(session_id or ""),
                    str(run_id or ""),
                    str(card_id or ""),
                    str(worker_id or ""),
                    str(role or ""),
                    tool,
                    _json_args(args),
                    str(reason or ""),
                    ts,
                    expires,
                ),
            )
            row = conn.execute("SELECT * FROM tool_approvals WHERE id = ?", (aid,)).fetchone()
        return self._approval(row) or {}

    def get_tool_approval(self, approval_id: str) -> Optional[dict[str, Any]]:
        aid = str(approval_id or "").strip()
        if not aid:
            return None
        with self._lock:
            row = (
                self._get_conn()
                .execute("SELECT * FROM tool_approvals WHERE id = ?", (aid,))
                .fetchone()
            )
        return self._approval(row)

    def list_tool_approvals(
        self,
        *,
        session_id: str = "",
        status: str = "pending",
        tool_name: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """按请求时间升序列出审批；``status=""`` 表示不过滤（历史回看）。"""

        clauses: list[str] = []
        params: list[Any] = []
        sid = str(session_id or "").strip()
        if sid:
            clauses.append("session_id = ?")
            params.append(sid)
        state = str(status or "").strip()
        if state:
            clauses.append("status = ?")
            params.append(state)
        tool = str(tool_name or "").strip()
        if tool:
            clauses.append("tool_name = ?")
            params.append(tool)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = (
                self._get_conn()
                .execute(
                    f"SELECT * FROM tool_approvals {where} "
                    "ORDER BY requested_at ASC, id ASC LIMIT ?",
                    params + [max(1, int(limit))],
                )
                .fetchall()
            )
        return [self._approval(row) or {} for row in rows]

    def decide_tool_approval(
        self,
        approval_id: str,
        *,
        status: str,
        scope: str = "",
        decided_by: str = "",
        note: str = "",
        now: Optional[float] = None,
    ) -> Optional[dict[str, Any]]:
        """CAS 决定一次审批；已决定的行原样返回（不改写）。

        返回行里 ``status`` 就是**权威终态**：调用方据此判断自己是否赢得这次决定。
        """

        target = str(status or "").strip()
        if target not in {"allowed", "denied", "timeout", "cancelled"}:
            raise ValueError(f"非法审批终态：{status!r}")
        aid = str(approval_id or "").strip()
        if not aid:
            return None
        ts = float(now if now is not None else _now())
        with self.tx() as conn:
            row = conn.execute("SELECT * FROM tool_approvals WHERE id = ?", (aid,)).fetchone()
            if row is None:
                return None
            if str(row["status"]) == "pending":
                new_scope = str(scope or row["scope"] or "once")
                if new_scope not in {"once", "session"}:
                    new_scope = "once"
                conn.execute(
                    """
                    UPDATE tool_approvals
                    SET status = ?, scope = ?, decided_by = ?, decision_note = ?, decided_at = ?
                    WHERE id = ? AND status = 'pending'
                    """,
                    (
                        target,
                        new_scope,
                        str(decided_by or ""),
                        str(note or ""),
                        ts,
                        aid,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM tool_approvals WHERE id = ?", (aid,)
                ).fetchone()
        return self._approval(row)

    def has_session_approval_grant(self, session_id: str, tool_name: str) -> bool:
        """会话级放行（``scope='session'`` 且已 ``allowed``）是否已存在。"""

        sid = require_session_id(session_id)
        tool = str(tool_name or "").strip()
        if not tool:
            return False
        with self._lock:
            row = (
                self._get_conn()
                .execute(
                    """
                    SELECT 1 FROM tool_approvals
                    WHERE session_id = ? AND tool_name = ? AND status = 'allowed' AND scope = 'session'
                    LIMIT 1
                    """,
                    (sid, tool),
                )
                .fetchone()
            )
        return row is not None

    # ---- Diff comments (v17) ----------------------------------------

    def list_diff_comments(
        self, session_id: str, file_path: str = ""
    ) -> list[dict[str, Any]]:
        sid = require_session_id(session_id)
        rel = str(file_path or "").strip()
        with self._lock:
            conn = self._get_conn()
            if rel:
                rows = conn.execute(
                    """
                    SELECT * FROM diff_comments
                    WHERE session_id = ? AND file_path = ?
                    ORDER BY created_at ASC, id ASC
                    """,
                    (sid, rel),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM diff_comments
                    WHERE session_id = ?
                    ORDER BY created_at ASC, id ASC
                    """,
                    (sid,),
                ).fetchall()
        return [dict(row) for row in rows]

    def create_diff_comment(
        self,
        *,
        session_id: str,
        file_path: str,
        line_number: int,
        body: str,
        author: str = "user",
    ) -> dict[str, Any]:
        sid = require_session_id(session_id)
        rel = str(file_path or "").strip()
        text = str(body or "").strip()
        if not rel or not text:
            raise ValueError("file_path and body are required")
        cid = _new_id("cmt")
        ts = _now()
        with self.tx() as conn:
            conn.execute(
                """
                INSERT INTO diff_comments (
                    id, session_id, file_path, line_number, author, body, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, sid, rel, int(line_number), str(author or "user").strip() or "user", text, ts),
            )
            row = conn.execute("SELECT * FROM diff_comments WHERE id = ?", (cid,)).fetchone()
        return dict(row) if row else {}


# ---------------------------------------------------------------------------
# 纯函数：统计 / live 状态
# ---------------------------------------------------------------------------


def compute_card_counts(cards: list[Mapping[str, Any]]) -> dict[str, int]:
    """汇总卡片状态，区分「真正在跑的 worker」与「等审」。"""
    counts = {
        "total": 0,
        "active": 0,
        "active_workers": 0,
        "pending_review": 0,
        "done": 0,
        "blocked": 0,
    }
    for card in cards or []:
        status = str(card.get("status") or "")
        verifier_id = str(card.get("verifier_subagent_id") or "").strip()
        counts["total"] += 1
        if status == "developing":
            counts["active"] += 1
            counts["active_workers"] += 1
        elif status == "review":
            counts["active"] += 1
            if verifier_id:
                counts["active_workers"] += 1
            else:
                counts["pending_review"] += 1
        elif status == "done":
            counts["done"] += 1
        elif status in ("blocked", "interrupted"):
            counts["blocked"] += 1
    return counts


def enrich_run_live_state(
    run: Mapping[str, Any],
    card_counts: Optional[Mapping[str, int]] = None,
    *,
    orchestrator_active: bool = False,
) -> dict[str, Any]:
    """给 Run 附加真实 ``active_workers`` / ``pending_review`` / ``is_live`` / ``status_state``。"""
    counts = dict(
        card_counts
        or {
            "total": 0,
            "active": 0,
            "active_workers": 0,
            "pending_review": 0,
            "done": 0,
            "blocked": 0,
        }
    )
    phase = str(run.get("phase") or "planning").strip().lower()
    active_workers = int(counts.get("active_workers") or 0)
    pending_review = int(counts.get("pending_review") or 0)
    total = int(counts.get("total") or 0)
    is_live = bool(phase in ("running", "verifying") and (active_workers > 0 or orchestrator_active))
    if phase == "completed":
        status_state = "completed"
    elif phase == "paused":
        status_state = "paused"
    elif is_live:
        status_state = "live"
    elif phase in ("planning", "contract_locked") or total == 0:
        status_state = "planning"
    else:
        status_state = "idle"
    return {
        **run,
        "card_counts": counts,
        "active_workers": active_workers,
        "pending_review": pending_review,
        "is_live": is_live,
        "status_state": status_state,
    }
