"""前后端共享类型契约（**权威定义**，分层 0）。

分层规则以 ``docs/ARCHITECTURE.md`` §2.1 为准：``core``/``runtime`` 等层不得
import ``api``，因此权威 Pydantic 模型放在顶层 ``koven/schemas.py``；
``koven/api/schemas.py`` 只是面向路由的兼容 re-export 薄层。该路径调整
已登记为 ``docs/design/AMENDMENTS.md`` A-003。

字段来源：
- 20 张表 DDL：``docs/design/02_multi_session_anti_hallucination.md`` §2.3；
- ``board_messages`` 扩展与 ``kind`` 枚举：``docs/design/06_interaction_and_comms.md`` §2；
- 统一 WS 信封 / 事件枚举：``02`` §5.2、``03`` §2、``04`` 决策 3、``05`` P0-06；
- ``RoleProfile`` / ``TeamPreset``：``05`` P3-01；
- ``EvolutionProposal``：``05`` P4-07。

约束：
- 本模块**不 import 任何业务层**（唯一横切层，谁都可以 import 它）；
- 枚举值逐字冻结，禁止前后端各自猜测；
- ``ACTIVITY_KIND_BY_TOOL`` 覆盖 10 个原子工具，模块底部断言缺失即 import 报错。
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    # 枚举
    "ActivityKind",
    "BoardMessageKind",
    "WsEventType",
    "CardStatus",
    "RoleId",
    "WorkspaceMode",
    "RunMode",
    # 模型
    "Project",
    "SessionCardStats",
    "SwarmSession",
    "Run",
    "Wave",
    "Card",
    "CardRejection",
    "ChatTurn",
    "BoardMessage",
    "ContextAnchor",
    "WorkingMemoryItem",
    "EvidenceRecord",
    "ToolExecutionLog",
    "SessionReference",
    "MergeQueueItem",
    "RoleProfile",
    "TeamPreset",
    "EvolutionProposal",
    "WsEventEnvelope",
    # 映射与门禁辅助
    "ACTIVITY_KIND_BY_TOOL",
    "MODEL_NAMES",
    "ATOMIC_TOOL_NAMES",
    "ENUM_NAMES",
]


class ActivityKind(str, Enum):
    """8 种语义动作状态；由后端事件 ``payload.activity_kind`` 显式携带。"""

    reading = "reading"
    writing = "writing"
    running_cmd = "running_cmd"
    searching = "searching"
    thinking = "thinking"
    blocked = "blocked"
    idle = "idle"
    done = "done"


class BoardMessageKind(str, Enum):
    """``board_messages.kind`` 固定枚举（06 §2.1，不得扩展为自由文本）。"""

    handoff = "handoff"
    question = "question"
    answer = "answer"
    block = "block"
    unblock = "unblock"
    review_request = "review_request"
    review_result = "review_result"
    decision = "decision"
    progress = "progress"
    note = "note"


class WsEventType(str, Enum):
    """统一 WS 事件 ``type`` 枚举（02 §5.2 + 03 §2 + 04 决策 3 + 06 §5 + 05 P0-06）。"""

    llm_delta = "llm.delta"
    llm_done = "llm.done"
    llm_fallback_used = "llm.fallback.used"
    session_created = "session.created"
    session_updated = "session.updated"
    session_forked = "session.forked"
    session_archived = "session.archived"
    git_status_changed = "git.status.changed"
    context_health_updated = "context.health.updated"
    context_stale_detected = "context.stale.detected"
    context_grounded = "context.grounded"
    memory_updated = "memory.updated"
    run_updated = "run.updated"
    wave_updated = "wave.updated"
    card_updated = "card.updated"
    board_message_created = "board.message.created"
    board_thread_updated = "board.thread.updated"
    board_question_overdue = "board.question.overdue"
    tool_started = "tool.started"
    tool_completed = "tool.completed"
    merge_updated = "merge.updated"
    evolution_proposal_ready = "evolution.proposal.ready"
    evolution_proposal_applied = "evolution.proposal.applied"
    evolution_proposal_rolled_back = "evolution.proposal.rolled_back"
    sync_snapshot_required = "sync.snapshot_required"
    approval_requested = "approval.requested"
    approval_decided = "approval.decided"


class CardStatus(str, Enum):
    """``cards.status``（02 §2.3 DDL）。"""

    contract = "contract"
    developing = "developing"
    review = "review"
    done = "done"
    blocked = "blocked"
    interrupted = "interrupted"


class RoleId(str, Enum):
    """7 个内置角色（``roles/registry.py`` 与 05 P3-01 统一档案）。"""

    architect = "architect"
    researcher = "researcher"
    frontend = "frontend"
    backend = "backend"
    security = "security"
    docs = "docs"
    verifier = "verifier"


class WorkspaceMode(str, Enum):
    """``swarm_sessions.workspace_mode``（02 §2.3 / §3.1）。"""

    readonly_head = "readonly_head"
    isolated_worktree = "isolated_worktree"
    direct_workspace = "direct_workspace"
    mirror_sandbox = "mirror_sandbox"


class RunMode(str, Enum):
    """``runs.mode``（02 §2.3；``batch`` 由 AMENDMENTS A-006 纳入）。

    新增值必须同步 ``core/mode_policy.MODE_POLICY`` 与 TS ``RUN_MODES``；
    ``scripts/check_mode_policy.py`` 与 ``scripts/check_schema_sync.py`` 会拦截遗漏。
    """

    audit = "audit"
    collab = "collab"
    goal = "goal"
    batch = "batch"


# ---------------------------------------------------------------------------
# 领域模型（字段名、默认值与 02 §2.3 DDL 对齐；JSON 文本列在 API 边界解析为结构化值）
# ---------------------------------------------------------------------------


class Project(BaseModel):
    """``projects``。"""

    id: str
    name: str
    root_path: str
    vcs_type: str = "git"  # 'git' | 'plain'
    default_base_branch: str = "main"
    default_dod_commands_json: list[str] = Field(default_factory=list)
    agents_md_sha256: str = ""
    icon: str = ""
    color: str = ""
    created_at: float
    updated_at: float


class SessionCardStats(BaseModel):
    """会话卡任务进度（B-A3）：只读聚合 ``cards``，不落表。

    ``done`` = ``cards.status == 'done'`` 的条数；``total`` = 该会话全部卡片数。
    """

    done: int
    total: int


class SwarmSession(BaseModel):
    """``swarm_sessions``。"""

    id: str
    project_id: str
    title: str
    status: str = "active"  # 'active' | 'paused' | 'completed' | 'archived'
    #: 会话运行模式（迁移 v10）：``chat`` 普通对话（默认）/ ``collab`` 多智能体协作。
    agent_mode: str = "chat"
    #: 会话工作区路径（迁移 v10）；空串表示还没算过，读取时按需补。
    workspace_path: str = ""
    #: 会话级模型选择（迁移 v14）：空 provider = 未选；空 model = 供应商默认模型。
    provider_id: str = ""
    model: str = ""
    workspace_mode: WorkspaceMode = WorkspaceMode.isolated_worktree
    worktree_path: str = ""
    session_branch: str = ""
    base_branch: str = "main"
    base_commit_sha: str = ""
    head_commit_sha: str = ""
    grounding_status: str = "healthy"  # 'healthy' | 'degraded' | 'stale' | 'conflict' | 'missing_repo'
    stale_anchor_count: int = 0
    parent_session_id: str = ""
    forked_from_turn_id: str = ""
    forked_from_wave: int | None = None
    compaction_count: int = 0
    archived_at: float | None = None
    created_at: float
    updated_at: float
    #: B-A3：会话卡任务进度，snapshot / 会话列表实时聚合；详情接口缺省 null = 未知。
    cards: SessionCardStats | None = None


class Run(BaseModel):
    """``runs``。"""

    id: str
    project_id: str
    session_id: str
    title: str
    goal: str
    mode: RunMode = RunMode.collab
    phase: str = "planning"
    repo_path: str = ""
    base_branch: str = "main"
    base_commit_sha: str = ""
    controller_session_key: str = ""  # [兼容保留]
    controller_session_id: str = ""  # [兼容保留，默认写 session_id]
    contract_md: str = ""
    dod_commands_json: list[str] = Field(default_factory=list)
    plan_approved: int = 0
    current_wave: int = 0
    max_concurrent_workers: int = 6
    max_card_rejections: int = 4
    max_run_cost_usd: float = 5.0
    estimated_cost_usd: float = 0.0
    #: v8 收口摘要（``runs.summary_json`` 解析后的拍平视图，snapshot 回填）。
    #: 未收口的 Run 三项都是空值，前端不得当成摘要渲染。
    summary: str = ""
    files: list[str] = Field(default_factory=list)
    error_code: str = ""
    created_at: float
    updated_at: float


class Wave(BaseModel):
    """``waves``（主键为 ``(run_id, wave)``）。"""

    run_id: str
    wave: int
    status: str = "pending"  # 'pending' | 'running' | 'verifying' | 'completed'
    advance_claimed: int = 0
    created_at: float
    updated_at: float


class Card(BaseModel):
    """``cards``。"""

    id: str
    session_id: str
    run_id: str
    wave: int = 1
    role: RoleId
    stage: str = "develop"
    ui_mode: str = "app"
    title: str
    goal: str
    ownership_json: list[str] = Field(default_factory=list)
    depends_on_json: list[str] = Field(default_factory=list)
    status: CardStatus = CardStatus.contract
    attempt: int = 0
    rejections: int = 0
    last_rejection_reason: str = ""
    blocked_reason: str = ""
    human_reply: str = ""
    subagent_id: str = ""
    verifier_subagent_id: str = ""
    child_session_id: str = ""
    correlation_id: str = ""
    worktree_path: str = ""
    worktree_branch: str = ""
    base_commit_sha: str = ""
    head_commit_sha: str = ""
    evidence_status: str = "none"  # 'none' | 'verified' | 'missing' | 'stale'
    handle_json: dict[str, Any] = Field(default_factory=dict)
    summary: str = ""
    last_activity_at: float
    created_at: float
    updated_at: float


class CardRejection(BaseModel):
    """``card_rejections`` 事件（B-A4：会话/run 打回聚合，供中栏独立卡渲染）。

    只追加、不覆盖：``cards.rejections`` 是累计次数，本模型还原每次
    「谁（``by``）在何时（``at``）因为什么（``reason``）打回了哪张卡（``card_id``）」。
    """

    card_id: str
    reason: str = ""
    at: float
    by: str = ""


class ChatTurn(BaseModel):
    """``chat_turns``（统一替代 ``session_messages``）。"""

    id: str
    session_id: str
    run_id: str = ""
    seq: int
    role: str  # 'user' | 'architect' | 'system'
    content: str
    attachments_json: list[dict[str, Any]] = Field(default_factory=list)
    tool_calls_json: list[dict[str, Any]] = Field(default_factory=list)
    #: v11 有序片段（正文/工具真实顺序）；空列表 = 旧数据，前端回退旧渲染。
    segments_json: list[dict[str, Any]] = Field(default_factory=list)
    token_count: int = 0
    is_compacted: int = 0
    compacted_group_id: str = ""
    #: 折叠摘要（可选）：空串 = 没有可展开摘要，前端分隔行只显示轮数。
    compacted_summary: str = ""
    created_at: float


class BoardMessage(BaseModel):
    """``board_messages``（06 §2：新增 to_roles/reply_to_seq/thread_id/meta_json）。"""

    seq: int
    session_id: str
    run_id: str = ""
    card_id: str = ""
    thread_id: str = ""
    author: str  # role id | 'user' | 'system'
    to_roles: list[str] = Field(default_factory=list)
    kind: BoardMessageKind = BoardMessageKind.progress
    reply_to_seq: int | None = None
    body: str
    attachments_json: list[dict[str, Any]] = Field(default_factory=list)
    evidence_refs_json: list[str] = Field(default_factory=list)
    meta_json: dict[str, Any] = Field(default_factory=dict)
    created_at: float


class ContextAnchor(BaseModel):
    """``context_anchors``。"""

    id: str
    project_id: str
    session_id: str
    run_id: str = ""
    workspace_key: str = "session"
    anchor_type: str  # file_slice | symbol_def | git_head | dir_tree | command_output
    target_path: str
    symbol_name: str = ""
    line_start: int = 0
    line_end: int = 0
    repo_commit_sha: str = ""
    content_sha256: str = ""
    file_mtime: float = 0.0
    file_size: int = 0
    status: str = "fresh"  # 'fresh' | 'stale' | 'missing'
    stale_reason: str = ""
    last_verified_at: float
    created_at: float


class WorkingMemoryItem(BaseModel):
    """``working_memory_items``。"""

    id: str
    project_id: str
    session_id: str
    run_id: str = ""
    category: str  # pinned_fact | decision | open_question | evidence_ledger
    title: str
    content: str
    status: str = "active"  # 'active' | 'superseded' | 'stale' | 'resolved'
    anchor_id: str = ""
    evidence_id: str = ""
    source_role: str = "architect"
    source_turn_id: str = ""
    superseded_by: str = ""
    pinned_by_user: int = 0
    created_at: float
    updated_at: float


class EvidenceRecord(BaseModel):
    """``evidence_records``。"""

    id: str
    session_id: str
    run_id: str
    card_id: str
    attempt: int = 1
    actor_role: str
    kind: str  # command_run | test_suite | file_diff | browser_check | verifier_verdict
    command: str = ""
    cwd: str = ""
    exit_code: int | None = None
    output_excerpt: str = ""
    output_sha256: str = ""
    files_touched_json: list[str] = Field(default_factory=list)
    commit_sha: str = ""
    created_at: float


class ToolExecutionLog(BaseModel):
    """``tool_execution_logs``。"""

    id: int
    session_id: str
    run_id: str = ""
    card_id: str = ""
    subagent_id: str = ""
    actor_role: str
    tool_name: str
    args_json: dict[str, Any] = Field(default_factory=dict)
    result_summary: str = ""
    status: str = "ok"  # 'ok' | 'error' | 'blocked'
    duration_ms: int = 0
    created_at: float


class SessionReference(BaseModel):
    """``session_references``。"""

    id: str
    project_id: str
    target_session_id: str
    source_session_id: str
    source_run_id: str = ""
    ref_type: str  # decision_snapshot | audit_report | contract
    title: str
    snapshot_md: str
    source_commit_sha: str = ""
    status: str = "valid"  # 'valid' | 'stale' | 'revoked'
    created_at: float


class MergeQueueItem(BaseModel):
    """``merge_queue``。"""

    id: int
    project_id: str
    session_id: str
    run_id: str
    card_id: str = ""
    merge_level: str = "card_to_session"  # 'card_to_session' | 'session_to_base'
    branch: str
    target_branch: str = "main"
    base_commit_sha: str = ""
    head_commit_sha: str = ""
    merged_commit_sha: str = ""
    status: str = "queued"
    detail: str = ""
    created_at: float
    updated_at: float


class RoleProfile(BaseModel):
    """统一 7 角色档案（05 P3-01 + ARCHITECTURE §5.1 身份/外观字段）。"""

    role_id: RoleId
    title: str = ""
    accent: str = ""
    silhouette: str = ""
    tools: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    provider_id: str = ""
    model: str = ""
    reasoning_effort: str = "medium"  # 'low' | 'medium' | 'high'
    max_concurrent: int = 1
    timeout_seconds: int = 600
    max_turns: int = 40
    skill_budget_chars: int = 48_000
    tool_overrides: dict[str, bool] = Field(default_factory=dict)
    mcp_server_ids: list[str] = Field(default_factory=list)
    custom_instructions: str = ""
    max_context_chars: int = 0


class TeamPreset(BaseModel):
    """团队编制预设（05 P3-01：全栈均衡 / 旗舰审校 / 只读审计）。"""

    id: str
    name: str
    description: str = ""
    role_profiles: dict[str, RoleProfile] = Field(default_factory=dict)
    builtin: bool = True
    is_default: bool = False


class EvolutionProposal(BaseModel):
    """自进化提案（05 P4-07：target_path/base_sha256/diff/风险说明 + 版本）。"""

    id: str
    version: int = 1
    status: str = "pending"  # 'pending' | 'applied' | 'dismissed' | 'rolled_back'
    title: str
    summary: str = ""
    target_path: str
    base_sha256: str
    unified_diff: str
    risk_note: str = ""
    source_signal_ids: list[int] = Field(default_factory=list)
    created_at: float
    applied_at: float | None = None
    rolled_back_at: float | None = None


class ProjectFileTreeNode(BaseModel):
    """Project directory tree node (`GET /projects/{id}/tree`)."""

    name: str
    path: str
    kind: str  # 'file' | 'dir'
    size: int | None = None
    children: list[dict[str, Any]] = Field(default_factory=list)


class ProjectFileContent(BaseModel):
    """Project read-only file preview (`GET /projects/{id}/file`)."""

    project_id: str
    path: str
    content: str
    size: int
    truncated: bool = False
    binary: bool = False


class DiffComment(BaseModel):
    """Inline comment on a session diff file (`diff_comments`, v17)."""

    id: str
    session_id: str
    file_path: str
    line_number: int
    author: str = "user"
    body: str
    created_at: float


class RoleUsageSummary(BaseModel):
    """Measured per-role token breakdown (`llm_requests` joined to `cards`, no billing)."""

    role: str
    requests: int
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cached_tokens: int | None = None
    total_tokens: int | None = None


class WsEventEnvelope(BaseModel):
    """统一 WS 信封（字段严格冻结；seq/ts/project_id/session_id/actor/type/payload 必填）。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    seq: int
    ts: float
    project_id: str
    session_id: str
    run_id: str | None = None
    card_id: str | None = None
    actor: str
    type: WsEventType
    payload: dict[str, Any]


# ---------------------------------------------------------------------------
# 唯一活动语义映射：10 个原子工具 + llm.delta（05 P0-06）
# ---------------------------------------------------------------------------

ACTIVITY_KIND_BY_TOOL: dict[str, ActivityKind] = {
    "read_file": ActivityKind.reading,
    "list_dir": ActivityKind.reading,
    "git_inspect": ActivityKind.reading,
    "write_file": ActivityKind.writing,
    "edit_file": ActivityKind.writing,
    "delete_file": ActivityKind.writing,
    "run_command": ActivityKind.running_cmd,
    "search_code": ActivityKind.searching,
    "web_search": ActivityKind.searching,
    # 联网抓取工具只有 ``web_extract``；``web_fetch`` 是历史入参别名，只在
    # ``web_tools.execute`` 分派层接受，不进本表（前端按别名归一历史记录）。
    "web_extract": ActivityKind.searching,
    "llm.delta": ActivityKind.thinking,
}

#: 与 TS 镜像 ``apps/desktop/src/types/swarm.ts`` 逐项对齐的原子工具清单：
#: ``scripts/check_schema_sync.py`` 按它逐个要求 TS 侧同名同值，**不能单方面加名**
#: （单边新增会让门禁直接 exit 1）。联网抓取工具只登记 ``web_extract``；
#: ``web_fetch`` 是历史入参别名，不属于原子工具清单。
ATOMIC_TOOL_NAMES: tuple[str, ...] = (
    "read_file",
    "write_file",
    "edit_file",
    "delete_file",
    "list_dir",
    "run_command",
    "search_code",
    "web_search",
    "web_extract",
    "git_inspect",
)

MODEL_NAMES: tuple[str, ...] = (
    "Project",
    "SessionCardStats",
    "SwarmSession",
    "Run",
    "Wave",
    "Card",
    "CardRejection",
    "ChatTurn",
    "BoardMessage",
    "ContextAnchor",
    "WorkingMemoryItem",
    "EvidenceRecord",
    "ToolExecutionLog",
    "SessionReference",
    "MergeQueueItem",
    "RoleProfile",
    "TeamPreset",
    "EvolutionProposal",
    "ProjectFileTreeNode",
    "ProjectFileContent",
    "DiffComment",
    "RoleUsageSummary",
    "WsEventEnvelope",
)

ENUM_NAMES: tuple[str, ...] = (
    "ActivityKind",
    "BoardMessageKind",
    "WsEventType",
    "CardStatus",
    "RoleId",
    "WorkspaceMode",
    "RunMode",
)

_missing_tools = [name for name in ATOMIC_TOOL_NAMES if name not in ACTIVITY_KIND_BY_TOOL]
assert not _missing_tools, f"ACTIVITY_KIND_BY_TOOL 缺少原子工具映射：{_missing_tools}"
assert ACTIVITY_KIND_BY_TOOL["llm.delta"] is ActivityKind.thinking, "llm.delta 必须映射为 thinking"
