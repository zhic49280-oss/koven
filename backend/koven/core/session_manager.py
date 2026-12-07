"""SwarmSession 生命周期与聚合快照（P2-05）。

本模块把三件事编排在一起，API 层只做 HTTP 映射：

1. **按 ``workspace_mode`` 分流创建**（02 §2.2 会话隔离）：
   - 未显式指定时按项目类型决定：Git 仓库用 ``isolated_worktree``，非 Git
     文件夹用 ``direct_workspace``（普通聊天不要求 Git）；
   - ``readonly_head``：只读 HEAD，无需加锁，可无限并行；
   - ``isolated_worktree``：Git 项目创建短路径 Worktree + junction 复用依赖，
     再加 ``isolated_worktree`` 锁（同 card 双写冲突）；
   - ``direct_workspace``：**仅 plain 项目**，先拿 ``project_exclusive_write``
     全局互斥锁；拿不到抛 :class:`koven.core.lock_manager.LockConflict`
     （API 映射 409）。
2. **删除会话的固定顺序**：释放该会话全部锁 → 删除 Worktree → 删除 DB 行。
   任一步失败都抛结构化异常并保留会话记录，绝不静默吞掉。
3. **``GET /sessions/{id}/snapshot``**：Project → Session → Run → Wave → Card
   完整树 + 对话历史（``chat_turns`` 全文）+ 协作板增量（``board_messages``），
   供前端校准。两套数据语义不同：``messages`` 是中栏对话流，``board`` 是团队面板。

分层：``core`` 同步领域逻辑；API 通过 ``asyncio.to_thread`` 调用。
"""

from __future__ import annotations

import json
import os
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Iterable, Optional

from koven.core.db import SwarmDB
from koven.core.lock_manager import DEFAULT_TTL_SECONDS, LockManager, LockError
from koven.core.project_manager import probe
from koven.core.snapshot_backup import SnapshotBackup
from koven.core.worktree import WorktreeError, WorktreeManager
from koven.schemas import CardStatus, RoleId
from koven.storage.paths import AppPaths, PathEscapeError

__all__ = [
    "AUTO_TITLE_MAX_CHARS",
    "CARD_STATUSES",
    "DEFAULT_SESSION_TITLE",
    "SESSION_STATUSES",
    "SessionError",
    "SessionManager",
    "derive_title_from_message",
]

#: 新会话的默认标题；自动标题开关关闭时保持原样。
DEFAULT_SESSION_TITLE = "新 Swarm 对话"

#: 自动标题上限（字符数）。超过就截断，不加省略号（保证 ≤ 上限）。
AUTO_TITLE_MAX_CHARS = 24


def derive_title_from_message(text: str, *, max_chars: int = AUTO_TITLE_MAX_CHARS) -> str:
    """从首条用户消息派生会话标题（本地启发式，**不调用模型**）。

    规则：取第一个非空行 → 去掉 Unicode 标点 → 空白折叠为单空格 → 截断到
    ``max_chars`` 个字符。没有任何可用正文时返回空串，调用方保留默认标题。
    ``max_chars`` 小于 1 时按 1 处理（不返回空串骗调用方说已生成）。
    """

    line = ""
    for candidate in str(text or "").splitlines():
        if candidate.strip():
            line = candidate.strip()
            break
    if not line:
        return ""
    kept: list[str] = []
    pending_space = False
    for char in line:
        if unicodedata.category(char).startswith("P"):
            # 标点直接丢；但英文单词之间丢了逗号/句号会粘连，补一个空格。
            if kept and kept[-1].isascii() and kept[-1].isalnum():
                pending_space = True
            continue
        if pending_space and not char.isspace():
            kept.append(" ")
        pending_space = False
        kept.append(char)
    cleaned = " ".join("".join(kept).split())
    limit = max(1, int(max_chars))
    return cleaned[:limit].strip()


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

#: 看板卡片状态集合：唯一真源是 ``schemas.CardStatus``（与 TS ``CARD_STATUSES`` 同序同名）。
#: PATCH 非法值时由 API 层 Literal/枚举校验返回 422，核心层兜底抛结构化 400。
CARD_STATUSES: tuple[str, ...] = tuple(item.value for item in CardStatus)

#: 会话级代理模式：chat = 普通聊天（默认），collab = 旧多智能体协作。
#: 只允许这两个值；PATCH/创建时非法值由 API 层映射 422、核心层抛结构化 400。
AGENT_MODES: tuple[str, ...] = ("chat", "collab")
_AGENT_MODES = set(AGENT_MODES)


def _validate_provider_model(
    paths: AppPaths, provider_id: str, model: str
) -> tuple[str, str]:
    """校验会话级 provider/model 选择，返回规整后的 ``(provider_id, model)``。

    规则（与 ``PATCH /sessions/{id}`` 契约一致，不静默改值）：

    - ``provider_id`` 为空：``model`` 也必须为空（只有模型没有供应商 → 400）；
    - ``provider_id`` 必须存在于 ``providers.json``（不存在 → 400 ``PROVIDER_NOT_FOUND``）；
    - ``model`` 为空是合法的（运行时回退该供应商的 ``default_model``）；
    - ``model`` 非空必须在该供应商的 ``models`` 列表里（否则 400 ``MODEL_NOT_FOUND``）。

    只读校验，不创建/修改任何供应商记录；配置读坏给结构化 409，不把「读不到」
    伪装成「选择非法」。
    """

    pid = str(provider_id or "").strip()
    mdl = str(model or "").strip()
    if not pid:
        if mdl:
            raise SessionError(
                "SESSION_MODEL_REQUIRES_PROVIDER",
                "选择了模型但没有选择供应商",
                "请同时选择供应商；或清空模型退回默认路由。",
                status_code=400,
            )
        return "", ""

    try:
        from koven.providers.store import ProviderStore  # noqa: PLC0415 - 仅 PATCH 时读配置

        configs = {str(cfg.id): cfg for cfg in ProviderStore(paths).configs() if cfg.id}
    except Exception as exc:  # noqa: BLE001 - 配置损坏不等于选择非法
        raise SessionError(
            "PROVIDER_STORE_UNAVAILABLE",
            f"无法读取供应商配置，暂不能校验模型选择：{type(exc).__name__}",
            "请先在设置里修复 providers.json 后重试。",
            status_code=409,
        ) from exc

    provider = configs.get(pid)
    if provider is None:
        raise SessionError(
            "PROVIDER_NOT_FOUND",
            f"供应商 {pid} 不存在",
            "请刷新供应商列表后重新选择；已删除的供应商不能再写入会话。",
            status_code=400,
        )
    models = [str(item).strip() for item in (getattr(provider, "models", ()) or ())]
    if mdl and mdl not in models:
        raise SessionError(
            "MODEL_NOT_FOUND",
            f"模型 {mdl} 不在供应商 {pid} 的模型列表里",
            "请从该供应商的模型列表中选择；留空表示使用供应商默认模型。",
            status_code=400,
        )
    return pid, mdl


#: 快照 / 跨会话摘要的最大字符数（05 P2-07：只给 ≤120 字摘要）。
TURN_EXCERPT_CHARS = 120

#: 快照里对话历史 / 协作板单次返回的条数上限（防止超长会话把包撑爆）。
SNAPSHOT_TURN_LIMIT = 500
SNAPSHOT_BOARD_LIMIT = 500

#: Run 收口摘要字段（``runs.summary_json``，v8）。未收口的 Run 该列只承载
#: ``{"idempotency_key": ...}``，不能当摘要返回给前端。
RUN_SUMMARY_FIELDS: tuple[str, ...] = ("summary", "files", "error_code")


def _parse_summary_json(value: Any) -> dict[str, Any]:
    """把 ``runs.summary_json``（JSON 文本或已解出的 dict）解成 dict；坏值返回空。"""

    if isinstance(value, dict):
        return dict(value)
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return dict(parsed) if isinstance(parsed, dict) else {}


def _closeout_summary(run: dict[str, Any]) -> Optional[dict[str, Any]]:
    """解析 ``runs.summary_json`` 里的**已收口**摘要（v8）。

    只有出现 ``summary`` / ``files`` / ``error_code`` 任一字段才算收口；未收口的
    Run 只写了幂等键（``{"idempotency_key": ...}``），或坏 JSON / 全空，一律返回
    ``None``，让调用方保持空值而不是渲染一张假摘要卡。
    """

    data = _parse_summary_json(run.get("summary_json"))
    if not any(key in data for key in RUN_SUMMARY_FIELDS):
        return None
    summary = str(data.get("summary") or "").strip()
    files: list[str] = []
    raw_files = data.get("files")
    if isinstance(raw_files, list):
        for item in raw_files:
            text = str(item).strip()
            if text and text not in files:
                files.append(text)
    error_code = str(data.get("error_code") or "").strip()
    if not summary and not files and not error_code:
        return None
    return {"summary": summary, "files": files, "error_code": error_code}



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
        records = self._db.list_sessions(
            str(project["id"]), include_archived=include_archived, limit=limit
        )
        # 旧行兼容：workspace_path 为空时按需计算并回写，而不是返回空串让前端猜。
        records = [self._ensure_workspace_path(record) for record in records]
        # B-A3：会话卡「3/7 任务」——一次 GROUP BY 批量聚合，不按会话逐条查。
        counts = self._db.card_counts_by_session([str(record["id"]) for record in records])
        return [
            {
                **record,
                "cards": counts.get(str(record["id"]), {"done": 0, "total": 0}),
            }
            for record in records
        ]

    def get_session(self, session_id: str) -> dict[str, Any]:
        session = self._db.get_session(session_id)
        if session is None:
            raise SessionError(
                "SESSION_NOT_FOUND",
                f"会话不存在：{session_id}",
                "请刷新左侧会话列表；若已被删除，请新建一个 Swarm 对话。",
                status_code=404,
            )
        return self._ensure_workspace_path(session)

    # ---- 创建 ---------------------------------------------------------

    def create_session(
        self,
        project_id: str,
        *,
        title: str = DEFAULT_SESSION_TITLE,
        workspace_mode: str = "",
        agent_mode: str = "chat",
        provider_id: str = "",
        model: str = "",
        workspace_path: str = "",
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
        """按工作模式创建会话；``direct_workspace`` 冲突时抛 ``LockConflict``。

        ``workspace_mode`` 留空（``""``/``None``）表示由后端按项目类型决定：
        Git 仓库用 ``isolated_worktree``，非 Git 文件夹用 ``direct_workspace``，
        普通聊天因此不要求文件夹是 Git 仓库。显式传入的值原样遵守（例如在非 Git
        项目上显式要求 ``isolated_worktree`` 仍然报错）。

        ``agent_mode`` 只接受 chat / collab（缺省 chat）；``workspace_path`` 缺省为
        ``<Koven 家目录>/workspaces/<session_id>``，目录不存在立即创建。新建会话
        **不会**执行 ``git init``——工作区只是一个普通目录，Git 隔离仍走 Worktree。
        """
        project = self._require_project(project_id)
        mode = str(workspace_mode or "").strip()
        if not mode:
            # 未显式指定：按项目类型自动选择。普通模式（chat）在非 Git 文件夹里
            # 直接使用该文件夹，不再要求 Git，也不会报 WORKTREE_UNSUPPORTED。
            mode = (
                "isolated_worktree"
                if str(project.get("vcs_type")) == "git"
                else "direct_workspace"
            )
        if mode not in _WORKSPACE_MODES:
            raise SessionError(
                "SESSION_MODE_INVALID",
                f"不支持的 workspace_mode：{mode!r}",
                "请选择 isolated_worktree（推荐）/ readonly_head / direct_workspace。",
            )
        clean_agent_mode = self._normalize_agent_mode(agent_mode)
        clean_provider, clean_model = _validate_provider_model(self._paths, provider_id, model)
        clean_title = str(title or "").strip() or DEFAULT_SESSION_TITLE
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
        clean_workspace_path = self._prepare_workspace_path(session_id, workspace_path)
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
            agent_mode=clean_agent_mode,
            provider_id=clean_provider,
            model=clean_model,
            workspace_path=clean_workspace_path,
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
        agent_mode: Optional[str] = None,
        provider_id: Optional[str] = None,
        model: Optional[str] = None,
    ) -> dict[str, Any]:
        current = self.get_session(session_id)
        fields: dict[str, Any] = {}
        if agent_mode is not None:
            # PATCH 只允许在 chat / collab 之间切换；非法值给结构化 400（API 层
            # 的 Literal 校验更早返回 422，这里兜住直接调用核心层的场景）。
            fields["agent_mode"] = self._normalize_agent_mode(agent_mode)
        if provider_id is not None or model is not None:
            # 未传的字段沿用会话现值；显式清空 provider 等于清空整套选择。
            current_provider = str(current.get("provider_id") or "").strip()
            current_model = str(current.get("model") or "").strip()
            next_provider = (
                str(provider_id).strip() if provider_id is not None else current_provider
            )
            next_model = str(model).strip() if model is not None else current_model
            if provider_id is not None and not next_provider:
                next_model = ""
            next_provider, next_model = _validate_provider_model(
                self._paths, next_provider, next_model
            )
            fields["provider_id"] = next_provider
            fields["model"] = next_model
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
        return self._ensure_workspace_path(updated)

    # ---- 看板卡片 -----------------------------------------------------

    def update_card_status(
        self, card_id: str, *, status: str, session_id: str = ""
    ) -> dict[str, Any]:
        """改单张卡的看板状态（列），返回更新后的整行。

        - ``session_id`` 可选：给了就先确认会话存在，再确认该卡确实属于它；
          没给时按 ``cards.id``（全局唯一主键）定位，写入仍走会话作用域；
        - ``status`` 只接受 :data:`CARD_STATUSES`（``schemas.CardStatus`` 的六个值），
          非法值抛结构化 400，不静默改写成别的列；
        - 卡不存在 / 会话对不上抛 404，**不**新建卡、不吞异常；
        - 写入只动 ``status`` + ``last_activity_at`` / ``updated_at``（由 DAL 统一盖时间），
          其余字段（owner、证据、worktree）原样保留。
        """

        cid = str(card_id or "").strip()
        scope = str(session_id or "").strip()
        if not cid:
            raise SessionError(
                "CARD_NOT_FOUND",
                "卡片不存在：card_id 为空",
                "请刷新看板后重试。",
                status_code=404,
            )
        if scope:
            # 会话写错时报 SESSION_NOT_FOUND，而不是含糊的 CARD_NOT_FOUND。
            self.get_session(scope)
        card = self._db.find_card(cid)
        if card is None or (scope and str(card.get("session_id") or "") != scope):
            raise SessionError(
                "CARD_NOT_FOUND",
                f"卡片不存在：{cid}",
                "请刷新看板后重试；卡片可能已被删除，或不属于该会话。",
                status_code=404,
            )
        clean_status = str(status or "").strip()
        if clean_status not in CARD_STATUSES:
            raise SessionError(
                "CARD_STATUS_INVALID",
                f"非法卡片状态：{status!r}",
                f"status 只能是 {', '.join(CARD_STATUSES)} 之一。",
            )
        updated = self._db.update_card(
            str(card["session_id"]), cid, status=clean_status
        )
        if updated is None:
            raise SessionError(
                "CARD_UPDATE_FAILED",
                f"卡片更新失败：{cid}",
                "记录可能已被其他操作删除；请刷新看板确认。",
                status_code=409,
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
        """Project → Session → Run → Wave → Card 完整树 + 对话全文 / 协作板 / 锚点 / 记忆。

        字段语义（两张表不能混用）：

        - ``messages``：``chat_turns`` 的**全文**对话流（user/architect/system），
          前端中栏直接按它渲染；每条至少含 ``id`` / ``role`` / ``content`` /
          ``created_at``，**不是** board_messages 的 ``author`` / ``body`` 形状；
        - ``board``：``board_messages`` 的协作板消息（团队面板用），受 ``since_seq``
          增量过滤；
        - ``turns``：P2-07 的摘要化视图（seq / 角色 / ≤120 字），**不是**对话流，
          不要拿它当 messages 用。

        另带 ``session.cards = {done,total}``（B-A3）：一次 ``GROUP BY`` 聚合出会话
        任务进度，供左栏会话卡显示「3/7 任务」；空会话是真实的 ``0/0``。

        Run 行另回填 v8 收口摘要：``summary`` / ``files`` / ``error_code`` 从
        ``runs.summary_json`` 解出。未收口的 Run 该列只有幂等键，字段保持空值，
        前端据此显示「本次没有生成总结」而不是把幂等键当摘要。

        ``since_seq`` 只对 ``board`` 生效：``chat_turns`` 的 ``seq`` 是会话内从 1
        递增的轮次号，没有 ``board_messages`` 那种全局自增游标，因此对话历史忽略
        ``since_seq``、每次返回全量（上限 :data:`SNAPSHOT_TURN_LIMIT` 条）。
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
            # v8 收口摘要回填：``summary_json`` 是 JSON 文本，前端不该自己解析；
            # 未收口的 Run（只有幂等键）解析结果为 None，字段保持空值。
            closeout = _closeout_summary(run)
            run_payload["summary"] = str(closeout["summary"]) if closeout else ""
            run_payload["files"] = list(closeout["files"]) if closeout else []
            run_payload["error_code"] = str(closeout["error_code"]) if closeout else ""
            run_payload["waves"] = waves
            runs.append(run_payload)
        # 对话历史：chat_turns 全文（前端中栏的对话流），忽略 since_seq（见 docstring）。
        summaries = self._compaction_summaries(session_id)
        summary_groups: set[str] = set()
        messages: list[dict[str, Any]] = []
        for row in self._db.list_turns(session_id, limit=SNAPSHOT_TURN_LIMIT):
            # B-B3：messages 是 chat_turns 契约（id/role/content/created_at），不再返回 board 形状。
            payload = self._snapshot_message_payload(row)
            group_id = str(payload.get("compacted_group_id") or "")
            # B-A2：摘要只挂在组首轮，同一段索引不按轮重复塞进快照。
            if group_id and group_id not in summary_groups:
                summary = summaries.get(group_id)
                if summary:
                    payload["compacted_summary"] = summary
                    summary_groups.add(group_id)
            messages.append(payload)
        # 协作板：board_messages 增量（团队面板）。原来 messages 取的就是这张表，
        # 刷新后中栏显示 0 条正是因为它不是对话流。
        board = [
            self._board_payload(row)
            for row in self._db.list_messages(
                session_id, since_seq=since, limit=SNAPSHOT_BOARD_LIMIT
            )
        ]

        turns = [
            self._turn_summary(turn) for turn in self._db.list_recent_turns(session_id, limit=50)
        ]
        anchors = self._anchor_overview(session_id)
        memory = self._memory_partitions(session_id)
        # B-A3：会话卡进度（单条聚合 SQL，不遍历卡片、不按卡查询）。
        session_payload = {**session, "cards": self._db.card_counts(session_id)}
        # B-A4：本会话全部打回事件（按 run_id 落库，快照按会话聚合；中栏独立卡据此渲染）。
        rejections = self._db.list_rejections(session_id, limit=1000)
        return {
            "project": project,
            "session": session_payload,
            "runs": runs,
            "messages": messages,
            "board": board,
            "since_seq": since,
            "snapshot_seq": self._db.max_board_seq(session_id),
            "turns": turns,
            "anchors": anchors,
            "memory": memory,
            "rejections": rejections,
            # F6：7 个内置角色的 presence（online/offline）+ 真实最近活动时间。
            "members": self._member_states(session, has_run=bool(runs)),
        }

    def _member_states(self, session: dict[str, Any], *, has_run: bool) -> list[dict[str, Any]]:
        """7 个内置角色的成员状态快照（团队面板 F6）。

        规则（不自行发明判定）：

        - ``architect`` **恒 online**：chat 模式下用户直接对话的就是它；
        - 其余角色：该会话有过 Run，或 ``agent_mode == 'collab'``（团队/协作
          上下文活跃）→ online；否则 offline。找不到依据一律 offline，**不默认
          online**；
        - ``last_active_at`` 直接取 ``SwarmDB.member_last_active`` 的真实时间，
          没有记录就是 ``None``（不补 0、不推算）。
        """
        last_active = self._db.member_last_active(str(session["id"]))
        collab_context = str(session.get("agent_mode") or "").strip() == "collab"
        context_active = bool(has_run) or collab_context
        members: list[dict[str, Any]] = []
        for role in RoleId:
            value = role.value
            presence = "online" if value == "architect" or context_active else "offline"
            seen_at = last_active.get(value)
            members.append(
                {
                    "role": value,
                    "presence": presence,
                    "last_active_at": float(seen_at) if seen_at is not None else None,
                }
            )
        return members


    def board_messages(
        self, session_id: str, *, since_seq: int = 0, limit: int = SNAPSHOT_BOARD_LIMIT
    ) -> dict[str, Any]:
        """``GET /sessions/{id}/board``：协作板消息增量（与对话历史分开取）。"""
        self.get_session(session_id)
        since = max(0, int(since_seq or 0))
        rows = self._db.list_messages(session_id, since_seq=since, limit=int(limit))
        return {
            "session_id": session_id,
            "since_seq": since,
            "snapshot_seq": self._db.max_board_seq(session_id),
            "board": [self._board_payload(row) for row in rows],
        }

    @staticmethod
    def _snapshot_message_payload(turn: dict[str, Any]) -> dict[str, Any]:
        """``chat_turns`` 行 → ``snapshot.messages`` 契约（前端直接渲染，不改名）。

        最小契约：``id`` / ``role`` / ``content`` / ``created_at`` 必须出现；board 的
        ``author`` / ``body`` 永不出现在这里（两张表语义不同）。

        ``db.list_turns`` 已把 ``attachments_json``/``tool_calls_json``/``segments_json``
        解析成 ``attachments``/``tool_calls``/``segments`` 列表，这里统一还原成契约
        键名；两种来源都接受，字段形状不随 DB 层实现漂移。
        """
        return {
            "id": str(turn.get("id") or ""),
            "session_id": str(turn.get("session_id") or ""),
            "run_id": str(turn.get("run_id") or ""),
            "seq": int(turn.get("seq") or 0),
            "role": str(turn.get("role") or ""),
            "content": str(turn.get("content") or ""),
            "attachments_json": list(
                turn.get("attachments_json") or turn.get("attachments") or []
            ),
            "tool_calls_json": list(turn.get("tool_calls_json") or turn.get("tool_calls") or []),
            #: v11 有序片段：DB 层已解析成 ``segments``；旧行给空列表（前端回退旧渲染）。
            "segments_json": list(turn.get("segments_json") or turn.get("segments") or []),
            "token_count": int(turn.get("token_count") or 0),
            "is_compacted": int(turn.get("is_compacted") or 0),
            "compacted_group_id": str(turn.get("compacted_group_id") or ""),
            #: 折叠摘要（可选）：当前确定性折叠不写摘要，留空串；有值时前端才可展开。
            "compacted_summary": str(turn.get("compacted_summary") or ""),
            "created_at": float(turn.get("created_at") or 0.0),
        }

    def _compaction_summaries(self, session_id: str) -> dict[str, str]:
        """``compacted_group_id`` -> 折叠索引文本（仅 committed 且有 meta.summary）。

        索引由 ``memory_compactor`` 写入 ``compaction_runs.meta.summary``，**不含任何
        turn 正文**（A-012）。没有索引的旧组不会出现在结果里，前端据此不展开。
        """
        summaries: dict[str, str] = {}
        for run in self._db.list_compaction_runs(session_id):
            if str(run.get("stage") or "") != "committed":
                continue
            meta = run.get("meta") or {}
            summary = str(meta.get("summary") or "")
            if not summary:
                continue
            summaries[f"cmp-{int(run.get('id') or 0)}"] = summary
        return summaries

    @staticmethod
    def _board_payload(row: dict[str, Any]) -> dict[str, Any]:
        """``board_messages`` 行 → 前端 ``BoardMessage`` 形状（``*_json`` 键名）。"""
        return {
            "seq": int(row.get("seq") or 0),
            "session_id": str(row.get("session_id") or ""),
            "run_id": str(row.get("run_id") or ""),
            "card_id": str(row.get("card_id") or ""),
            "thread_id": str(row.get("thread_id") or ""),
            "author": str(row.get("author") or ""),
            "to_roles": list(row.get("to_roles") or []),
            "kind": str(row.get("kind") or "progress"),
            "reply_to_seq": (
                int(row["reply_to_seq"]) if row.get("reply_to_seq") is not None else None
            ),
            "body": str(row.get("body") or ""),
            "attachments_json": list(
                row.get("attachments_json") or row.get("attachments") or []
            ),
            "evidence_refs_json": list(
                row.get("evidence_refs_json") or row.get("evidence_refs") or []
            ),
            "meta_json": dict(row.get("meta_json") or row.get("meta") or {}),
            "created_at": float(row.get("created_at") or 0.0),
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

    def list_diff_comments(
        self, session_id: str, file_path: str = ""
    ) -> list[dict[str, Any]]:
        """List inline review comments on session diff files."""
        self.get_session(session_id)
        return self._db.list_diff_comments(session_id, file_path=file_path)

    def add_diff_comment(
        self,
        session_id: str,
        *,
        file_path: str,
        line_number: int,
        body: str,
        author: str = "user",
    ) -> dict[str, Any]:
        """Persist an inline review comment anchored to file_path and line_number."""
        self.get_session(session_id)
        cleaned_path = str(file_path or "").strip().replace("\\", "/")
        if not cleaned_path or cleaned_path.startswith("/") or ".." in cleaned_path.split("/"):
            raise SessionError(
                "INVALID_DIFF_PATH",
                f"Invalid diff file path: {file_path!r}",
                "Use a relative path within the session workspace.",
                status_code=400,
            )
        cleaned_body = str(body or "").strip()
        if not cleaned_body:
            raise SessionError(
                "COMMENT_BODY_REQUIRED",
                "Comment body cannot be empty",
                "Enter review comment text before submitting.",
                status_code=400,
            )
        return self._db.create_diff_comment(
            session_id=session_id,
            file_path=cleaned_path,
            line_number=int(line_number),
            body=cleaned_body,
            author=str(author or "user").strip() or "user",
        )

    # ---- 内部 ---------------------------------------------------------

    def _normalize_agent_mode(self, value: object) -> str:
        """把请求里的 agent_mode 收窄成 chat / collab；None 按缺省 chat。"""
        raw = "chat" if value is None else str(value).strip().lower()
        if raw not in _AGENT_MODES:
            raise SessionError(
                "SESSION_AGENT_MODE_INVALID",
                f"不支持的 agent_mode：{value!r}",
                "agent_mode 只能是 chat（普通聊天）或 collab（多智能体协作）。",
            )
        return raw

    def _prepare_workspace_path(self, session_id: str, workspace_path: object) -> str:
        """创建会话用：显式路径先校验不逃出数据根，缺省落到 workspaces/<id>。"""
        raw = str(workspace_path or "").strip()
        if not raw:
            return self._default_workspace_path(session_id)
        try:
            path = self._paths.resolve_inside(raw)
            path.mkdir(parents=True, exist_ok=True)
        except (PathEscapeError, OSError) as exc:
            raise SessionError(
                "SESSION_WORKSPACE_INVALID",
                f"无法准备会话工作区：{exc}",
                "workspace_path 必须位于 Koven 数据目录内且可写；留空则自动创建。",
            ) from exc
        return str(path)

    def _default_workspace_path(self, session_id: str) -> str:
        """``<Koven 家目录>/workspaces/<session_id>``，目录不存在立即创建。"""
        try:
            path = self._paths.resolve_inside(self._paths.root / "workspaces" / session_id)
            path.mkdir(parents=True, exist_ok=True)
        except (PathEscapeError, OSError) as exc:
            raise SessionError(
                "SESSION_WORKSPACE_INVALID",
                f"无法准备会话工作区：{exc}",
                "请检查 Koven 数据目录可写；工作区默认位于 <Koven 家目录>/workspaces。",
            ) from exc
        return str(path)

    def _ensure_workspace_path(self, session: dict[str, Any]) -> dict[str, Any]:
        """旧行兼容：``workspace_path`` 为空时按需计算并回写，读取不因此报错。"""
        current = str(session.get("workspace_path") or "").strip()
        if current:
            return session
        session_id = str(session.get("id") or "").strip()
        if not session_id:
            return session
        try:
            computed = self._default_workspace_path(session_id)
        except SessionError:
            # 建目录失败也不影响读取；下次写操作会再次尝试。
            return session
        try:
            updated = self._db.update_session(session_id, workspace_path=computed)
        except Exception:  # noqa: BLE001 - 回写失败不能让 GET/列表整体 500
            session["workspace_path"] = computed
            return session
        session["workspace_path"] = str((updated or {}).get("workspace_path") or computed)
        return session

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
