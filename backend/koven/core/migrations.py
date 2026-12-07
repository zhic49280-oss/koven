"""版本化 SQLite Schema 迁移器（P2-01）。

权威结构以本模块的 :data:`MIGRATIONS` 为准（``ARCHITECTURE.md`` §4 的单一事实源），
``docs/design/02`` §2.3 是只读基线，``AMENDMENTS`` 的 A-002 / A-005 已并入 v1：

- ``board_messages`` 追加 ``to_roles`` / ``reply_to_seq`` / ``thread_id`` / ``meta_json``
  与 ``(session_id, thread_id, seq)`` 等索引（A-002）；
- 增加 ``role_profiles`` 表（A-005，第 21 张表）；
- ``runs.mode`` 保持 ``TEXT``，不为未来 ``batch`` 等模式加 CHECK 约束（A-005/A-006）。

设计约束：

- **幂等**：``schema_migrations`` 记录已执行版本；所有 DDL 同时使用
  ``IF NOT EXISTS``，重复执行不报错、不回退；
- **原子**：每个版本在 ``BEGIN IMMEDIATE`` 事务内逐条执行，版本记录与 DDL 同进同退；
- **拒绝降级**：数据库版本高于代码已知最大版本时抛 :class:`SchemaVersionError`，
  绝不在旧代码上静默改写新库；
- **只写数据根**：迁移器不决定路径，由 :class:`koven.core.db.SwarmDB` 传入
  ``AppPaths().db_path``；本模块只依赖 stdlib。
"""

from __future__ import annotations

import sqlite3
import time
from typing import Final

__all__ = [
    "MIGRATIONS",
    "SCHEMA_MIGRATIONS_DDL",
    "SCHEMA_V1",
    "SCHEMA_V2",
    "SCHEMA_V3",
    "SCHEMA_V4",
    "SCHEMA_V5",
    "SCHEMA_V6",
    "SCHEMA_V11",
    "SCHEMA_V12",
    "SCHEMA_V14",
    "SCHEMA_V15",
    "SCHEMA_V16",
    "SCHEMA_V17",
    "SCHEMA_V7",
    "SCHEMA_V8",
    "SCHEMA_V9",
    "SchemaVersionError",
    "apply_migrations",
    "current_version",
    "split_sql_statements",
    "schema_version_of",
]


class SchemaVersionError(RuntimeError):
    """数据库 schema 版本高于当前代码支持范围（禁止降级重写）。"""


SCHEMA_MIGRATIONS_DDL: Final = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at REAL NOT NULL
)
"""

# ---------------------------------------------------------------------------
# v1：21 张分层表 + 索引（02 §2.3 全量 DDL + A-002 + A-005）
# ---------------------------------------------------------------------------
SCHEMA_V1: Final = """
-- 0. Schema 版本管理（bootstrap 也会先建，保证 reads 前表存在）
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at REAL NOT NULL
);

-- 1. Project（项目层：只读共享）
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    root_path TEXT NOT NULL UNIQUE,
    vcs_type TEXT NOT NULL DEFAULT 'git',
    default_base_branch TEXT NOT NULL DEFAULT 'main',
    default_dod_commands_json TEXT NOT NULL DEFAULT '[]',
    agents_md_sha256 TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

-- 2. SwarmSession（会话层：严格隔离）
CREATE TABLE IF NOT EXISTS swarm_sessions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    workspace_mode TEXT NOT NULL DEFAULT 'isolated_worktree',
    worktree_path TEXT NOT NULL DEFAULT '',
    session_branch TEXT NOT NULL DEFAULT '',
    base_branch TEXT NOT NULL DEFAULT 'main',
    base_commit_sha TEXT NOT NULL DEFAULT '',
    head_commit_sha TEXT NOT NULL DEFAULT '',
    grounding_status TEXT NOT NULL DEFAULT 'healthy',
    stale_anchor_count INTEGER NOT NULL DEFAULT 0,
    parent_session_id TEXT NOT NULL DEFAULT '',
    forked_from_turn_id TEXT NOT NULL DEFAULT '',
    forked_from_wave INTEGER,
    compaction_count INTEGER NOT NULL DEFAULT 0,
    archived_at REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_project
    ON swarm_sessions(project_id, status, updated_at DESC);

-- 3. Run / Wave / Card（编排执行层）
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'collab',
    phase TEXT NOT NULL DEFAULT 'planning',
    repo_path TEXT NOT NULL DEFAULT '',
    base_branch TEXT NOT NULL DEFAULT 'main',
    base_commit_sha TEXT NOT NULL DEFAULT '',
    controller_session_key TEXT NOT NULL DEFAULT '',
    controller_session_id TEXT NOT NULL DEFAULT '',
    contract_md TEXT NOT NULL DEFAULT '',
    dod_commands_json TEXT NOT NULL DEFAULT '[]',
    plan_approved INTEGER NOT NULL DEFAULT 0,
    current_wave INTEGER NOT NULL DEFAULT 0,
    max_concurrent_workers INTEGER NOT NULL DEFAULT 6,
    max_card_rejections INTEGER NOT NULL DEFAULT 4,
    max_run_cost_usd REAL NOT NULL DEFAULT 5.0,
    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_runs_session ON runs(session_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_project ON runs(project_id, phase);

CREATE TABLE IF NOT EXISTS waves (
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    wave INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    advance_claimed INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (run_id, wave)
);

CREATE TABLE IF NOT EXISTS cards (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    wave INTEGER NOT NULL DEFAULT 1,
    role TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'develop',
    ui_mode TEXT NOT NULL DEFAULT 'app',
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    ownership_json TEXT NOT NULL DEFAULT '[]',
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'contract',
    attempt INTEGER NOT NULL DEFAULT 0,
    rejections INTEGER NOT NULL DEFAULT 0,
    last_rejection_reason TEXT NOT NULL DEFAULT '',
    blocked_reason TEXT NOT NULL DEFAULT '',
    human_reply TEXT NOT NULL DEFAULT '',
    subagent_id TEXT NOT NULL DEFAULT '',
    verifier_subagent_id TEXT NOT NULL DEFAULT '',
    child_session_id TEXT NOT NULL DEFAULT '',
    correlation_id TEXT NOT NULL DEFAULT '',
    worktree_path TEXT NOT NULL DEFAULT '',
    worktree_branch TEXT NOT NULL DEFAULT '',
    base_commit_sha TEXT NOT NULL DEFAULT '',
    head_commit_sha TEXT NOT NULL DEFAULT '',
    evidence_status TEXT NOT NULL DEFAULT 'none',
    handle_json TEXT NOT NULL DEFAULT '{}',
    summary TEXT NOT NULL DEFAULT '',
    last_activity_at REAL NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cards_run_wave ON cards(run_id, wave, status);
CREATE INDEX IF NOT EXISTS idx_cards_session ON cards(session_id, status);

-- 4. 对话流、协作板、角色私有运行映射
CREATE TABLE IF NOT EXISTS chat_turns (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL DEFAULT '',
    seq INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    tool_calls_json TEXT NOT NULL DEFAULT '[]',
    token_count INTEGER NOT NULL DEFAULT 0,
    is_compacted INTEGER NOT NULL DEFAULT 0,
    compacted_group_id TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    UNIQUE (session_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_turns_session_seq ON chat_turns(session_id, seq);

-- A-002：结构化通信边 + 固定 kind 枚举（与 schemas.BoardMessageKind 一致）
CREATE TABLE IF NOT EXISTS board_messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL DEFAULT '',
    thread_id TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL,
    to_roles TEXT NOT NULL DEFAULT '[]',
    kind TEXT NOT NULL DEFAULT 'progress' CHECK (kind IN (
        'handoff', 'question', 'answer', 'block', 'unblock',
        'review_request', 'review_result', 'decision', 'progress', 'note'
    )),
    reply_to_seq INTEGER,
    body TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    evidence_refs_json TEXT NOT NULL DEFAULT '[]',
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_msgs_session_seq ON board_messages(session_id, seq);
CREATE INDEX IF NOT EXISTS idx_msgs_thread ON board_messages(session_id, thread_id, seq);
CREATE INDEX IF NOT EXISTS idx_msgs_card ON board_messages(card_id, seq);

CREATE TABLE IF NOT EXISTS child_runs (
    subagent_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    worker_role TEXT NOT NULL DEFAULT 'developer',
    attempt INTEGER NOT NULL DEFAULT 1,
    child_session_id TEXT NOT NULL DEFAULT '',
    correlation_id TEXT NOT NULL DEFAULT '',
    worktree_path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'running',
    created_at REAL NOT NULL,
    finished_at REAL
);

CREATE INDEX IF NOT EXISTS idx_child_runs_card ON child_runs(card_id, created_at DESC);

-- 5. 防幻觉核心表
CREATE TABLE IF NOT EXISTS context_anchors (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL DEFAULT '',
    workspace_key TEXT NOT NULL DEFAULT 'session',
    anchor_type TEXT NOT NULL,
    target_path TEXT NOT NULL,
    symbol_name TEXT NOT NULL DEFAULT '',
    line_start INTEGER NOT NULL DEFAULT 0,
    line_end INTEGER NOT NULL DEFAULT 0,
    repo_commit_sha TEXT NOT NULL DEFAULT '',
    content_sha256 TEXT NOT NULL DEFAULT '',
    file_mtime REAL NOT NULL DEFAULT 0.0,
    file_size INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'fresh',
    stale_reason TEXT NOT NULL DEFAULT '',
    last_verified_at REAL NOT NULL,
    created_at REAL NOT NULL
);

-- 去重键必须含 workspace_key：同会话多卡子 Worktree 读同一文件时互不覆盖。
CREATE UNIQUE INDEX IF NOT EXISTS idx_anchors_dedup
    ON context_anchors(session_id, workspace_key, anchor_type, target_path, symbol_name, line_start, line_end);
CREATE INDEX IF NOT EXISTS idx_anchors_session_status
    ON context_anchors(session_id, workspace_key, status);

CREATE TABLE IF NOT EXISTS working_memory_items (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    anchor_id TEXT NOT NULL DEFAULT '',
    evidence_id TEXT NOT NULL DEFAULT '',
    source_role TEXT NOT NULL DEFAULT 'architect',
    source_turn_id TEXT NOT NULL DEFAULT '',
    superseded_by TEXT NOT NULL DEFAULT '',
    pinned_by_user INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_session_cat
    ON working_memory_items(session_id, category, status);

CREATE TABLE IF NOT EXISTS evidence_records (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    attempt INTEGER NOT NULL DEFAULT 1,
    actor_role TEXT NOT NULL,
    kind TEXT NOT NULL,
    command TEXT NOT NULL DEFAULT '',
    cwd TEXT NOT NULL DEFAULT '',
    exit_code INTEGER,
    output_excerpt TEXT NOT NULL DEFAULT '',
    output_sha256 TEXT NOT NULL DEFAULT '',
    files_touched_json TEXT NOT NULL DEFAULT '[]',
    commit_sha TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_evidence_card
    ON evidence_records(card_id, attempt, created_at);

CREATE TABLE IF NOT EXISTS tool_execution_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL DEFAULT '',
    subagent_id TEXT NOT NULL DEFAULT '',
    actor_role TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    args_json TEXT NOT NULL DEFAULT '{}',
    result_summary TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ok',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tool_logs_session_card
    ON tool_execution_logs(session_id, card_id, id);

CREATE TABLE IF NOT EXISTS session_references (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    target_session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    source_session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    source_run_id TEXT NOT NULL DEFAULT '',
    ref_type TEXT NOT NULL,
    title TEXT NOT NULL,
    snapshot_md TEXT NOT NULL,
    source_commit_sha TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'valid',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_session_refs_target
    ON session_references(target_session_id, status);

-- 6. 并发锁、两级合并队列、成本台账
CREATE TABLE IF NOT EXISTS workspace_locks (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL DEFAULT '',
    lock_scope TEXT NOT NULL,
    resource_key TEXT NOT NULL,
    acquired_at REAL NOT NULL,
    heartbeat_at REAL NOT NULL,
    released_at REAL
);

CREATE INDEX IF NOT EXISTS idx_locks_active
    ON workspace_locks(project_id, lock_scope, released_at);

CREATE TABLE IF NOT EXISTS merge_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL DEFAULT '',
    merge_level TEXT NOT NULL DEFAULT 'card_to_session',
    branch TEXT NOT NULL,
    target_branch TEXT NOT NULL DEFAULT 'main',
    base_commit_sha TEXT NOT NULL DEFAULT '',
    head_commit_sha TEXT NOT NULL DEFAULT '',
    merged_commit_sha TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
    detail TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_merge_project_status
    ON merge_queue(project_id, status, id);

CREATE TABLE IF NOT EXISTS cost_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL DEFAULT '',
    actor_role TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cost_session ON cost_ledger(session_id, created_at);

-- 7. 自进化：摩擦信号 / 提案 / 应用快照（05 P4-07/P4-08）
CREATE TABLE IF NOT EXISTS friction_signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL DEFAULT '',
    signal_type TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    detail_json TEXT NOT NULL DEFAULT '{}',
    fingerprint TEXT NOT NULL,
    occurrences INTEGER NOT NULL DEFAULT 1,
    severity INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'open',
    first_seen_at REAL NOT NULL,
    last_seen_at REAL NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_friction_fingerprint
    ON friction_signals(project_id, fingerprint);
CREATE INDEX IF NOT EXISTS idx_friction_project_status
    ON friction_signals(project_id, status, last_seen_at DESC);

CREATE TABLE IF NOT EXISTS evolution_proposals (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'pending',
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    target_path TEXT NOT NULL,
    base_sha256 TEXT NOT NULL,
    unified_diff TEXT NOT NULL,
    risk_note TEXT NOT NULL DEFAULT '',
    source_signal_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    applied_at REAL,
    rolled_back_at REAL
);

CREATE INDEX IF NOT EXISTS idx_proposals_session_status
    ON evolution_proposals(session_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_proposals_project_status
    ON evolution_proposals(project_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS evolution_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_id TEXT NOT NULL REFERENCES evolution_proposals(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    target_path TEXT NOT NULL,
    expected_sha256 TEXT NOT NULL DEFAULT '',
    original_sha256 TEXT NOT NULL DEFAULT '',
    original_content TEXT NOT NULL DEFAULT '',
    applied_sha256 TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    rolled_back_at REAL
);

CREATE INDEX IF NOT EXISTS idx_snapshots_proposal
    ON evolution_snapshots(proposal_id, id);

-- 8. 统一角色档案（A-005 / 07 §7：软删 + JSON 配置，内置值只读基线）
CREATE TABLE IF NOT EXISTS role_profiles (
    id TEXT PRIMARY KEY,
    builtin INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    config_json TEXT NOT NULL DEFAULT '{}',
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_role_profiles_archived
    ON role_profiles(archived, id);
"""

# ---------------------------------------------------------------------------
# v2：P2-05 并发锁字段（owner_pid / ttl / 审计 meta）
# ---------------------------------------------------------------------------
#: 只做增量列扩展，不新增表；旧库升级后仍是 21 张表。
#: ``owner_pid`` 用于死锁回收（进程已退出即可抢占），``ttl_seconds`` 配合
#: ``heartbeat_at`` 处理进程存活但心跳停摆的僵尸锁；``meta_json`` 记录抢占审计
#: 与跨会话 ownership 快照，满足 05 P2-05「抢占需写审计」。
SCHEMA_V2: Final = """
ALTER TABLE workspace_locks ADD COLUMN owner_pid INTEGER NOT NULL DEFAULT 0;
ALTER TABLE workspace_locks ADD COLUMN ttl_seconds REAL NOT NULL DEFAULT 0;
ALTER TABLE workspace_locks ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}';
"""

# ---------------------------------------------------------------------------
# v3：P2-06 合并队列状态机字段（冲突清单 / DoD 重跑证据 / Architect 通知回执）
# ---------------------------------------------------------------------------
#: 只做增量列扩展。冲突文件与片段必须落库，否则 ``notify-architect`` 重启后
#: 无法重放「带冲突清单」的唤醒（05 P2-06 防敷衍红线二）；``dod_rerun`` 是
#: 「Rebase 后强制重跑验证门禁」的真实执行证据，不能只靠 detail 文本自证。
SCHEMA_V3: Final = """
ALTER TABLE merge_queue ADD COLUMN pre_merge_sha TEXT NOT NULL DEFAULT '';
ALTER TABLE merge_queue ADD COLUMN changed_files_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE merge_queue ADD COLUMN conflict_files_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE merge_queue ADD COLUMN conflict_snippets_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE merge_queue ADD COLUMN dod_commands_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE merge_queue ADD COLUMN dod_rerun INTEGER NOT NULL DEFAULT 0;
ALTER TABLE merge_queue ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE merge_queue ADD COLUMN notify_seq INTEGER;
ALTER TABLE merge_queue ADD COLUMN notify_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE merge_queue ADD COLUMN repair_card_id TEXT NOT NULL DEFAULT '';
"""

# ---------------------------------------------------------------------------
# v4：P2-07 修复 —— 记忆条目的单调 turn 序号（替代时间戳水位）
# ---------------------------------------------------------------------------
#: Windows 上 ``time.time()`` 粒度约 15.6ms：检查点 turn **之后**几毫秒写入的
#: ``working_memory_items`` 可能与检查点 ``created_at`` 完全相等，用
#: ``created_at <= cutoff`` 会把它错误继承进 Fork。这里存「写入时该会话的
#: ``MAX(chat_turns.seq)``」（无 turn 时为 0），Fork 主路径先用单调序号把
#: 「检查点之后的 turn 窗口」整体排除，序号相同（同一 turn 窗口）才用时间戳
#: tie-break，从而与时钟精度解耦。旧行保持 NULL，Fork 时回落到严格
#: ``created_at < cutoff``。
SCHEMA_V4: Final = """
ALTER TABLE working_memory_items ADD COLUMN source_turn_seq INTEGER;
"""

# ---------------------------------------------------------------------------
# v5：A-010 LLM 调用台账（成本与回放的唯一来源）
# ---------------------------------------------------------------------------
#: 每次 LLM 调用（含失败）写一行；``error_code`` 为空表示成功。不写 FK：
#: ``purpose=probe`` 的连通性探测不属于任何会话，不能被外键挡掉。
#: ``cached_tokens`` 单独落库，否则缓存命中率永远是 0。
SCHEMA_V5: Final = """
CREATE TABLE IF NOT EXISTS llm_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL DEFAULT '',
    run_id TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    purpose TEXT NOT NULL DEFAULT 'chat' CHECK (purpose IN ('chat', 'compaction', 'probe')),
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    error_code TEXT NOT NULL DEFAULT '',
    attempt_no INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_llm_requests_session
    ON llm_requests(session_id, created_at);
"""

#: 有序迁移列表：``(version, sql, description)``。只允许追加，禁止修改已发布版本。
#: v6：A-009 压缩写前日志（``compaction_runs``）。**只新增这一张表**：压缩顺序
#: 「剪枝 → 折叠 → handoff」的每一步都必须在同一行上推进 ``stage``，崩溃后靠
#: ``stage='started' AND ended_at IS NULL`` 判定孤儿锁，重启时清成 ``failed``。
#: ``shadowed_from_seq/to_seq`` 记录被替换的 ``chat_turns.seq`` 区间，
#: ``meta_json`` 里存每一步的压力与释放量，便于事后核对「到底省了多少钱」。
SCHEMA_V6: Final = """
CREATE TABLE IF NOT EXISTS compaction_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL DEFAULT '',
    run_id TEXT NOT NULL DEFAULT '',
    wave_no INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT 'pressure' CHECK (reason IN ('pressure', 'overflow', 'manual')),
    stage TEXT NOT NULL DEFAULT 'started' CHECK (stage IN (
        'started', 'pruned', 'summarized', 'committed', 'failed'
    )),
    shadowed_from_seq INTEGER,
    shadowed_to_seq INTEGER,
    freed_tokens INTEGER NOT NULL DEFAULT 0,
    started_at REAL NOT NULL,
    ended_at REAL,
    error_code TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_compaction_runs_session
    ON compaction_runs(session_id, started_at);

CREATE INDEX IF NOT EXISTS idx_compaction_runs_open
    ON compaction_runs(stage, started_at) WHERE stage = 'started' AND ended_at IS NULL;
"""

# ---------------------------------------------------------------------------
# v7：A-011 锚点 append-only 事件流（``context_anchors`` 仍是当前状态投影）
# ---------------------------------------------------------------------------
#: 每次锚点状态变更（fresh/refreshed/stale/missing/unknown）都在同一事务内追加
#: 一行，``old_sha256`` / ``new_sha256`` 成对保存，回答「谁、何时、从什么状态
#: 变成了什么」。``source`` 记录触发方（``session`` / ``card:<id>`` / ``merge`` /
#: ``fork`` / ``watcher``），``merge_id`` 只在 merge 传播时有值。
#: 索引固定为 ``(session_id, target_path, created_at)``：历史接口按路径正序回放。
SCHEMA_V7: Final = """
CREATE TABLE IF NOT EXISTS anchor_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    workspace_key TEXT NOT NULL DEFAULT 'session',
    target_path TEXT NOT NULL,
    anchor_type TEXT NOT NULL DEFAULT '',
    event TEXT NOT NULL CHECK (event IN ('fresh', 'refreshed', 'stale', 'missing', 'unknown')),
    old_sha256 TEXT NOT NULL DEFAULT '',
    new_sha256 TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'session',
    merge_id TEXT NOT NULL DEFAULT '',
    seq INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_anchor_events_path
    ON anchor_events(session_id, target_path, created_at);

CREATE INDEX IF NOT EXISTS idx_anchor_events_seq
    ON anchor_events(session_id, seq);
"""

# ---------------------------------------------------------------------------
# v8：Run 收口摘要（``runs.summary_json``）
# ---------------------------------------------------------------------------
#: 只做增量列扩展：Run 进入 ``completed`` 时写入
#: ``{"summary": str, "files": [str], "error_code": str}`` 的 JSON 文本。
#: 默认 ``'{}'``（空 JSON）——历史 Run 不回填、不猜造，读到的就是空对象；
#: 只有真发生过收口的 Run 才有内容。
SCHEMA_V8: Final = """
ALTER TABLE runs ADD COLUMN summary_json TEXT NOT NULL DEFAULT '{}';
"""

# ---------------------------------------------------------------------------
# v9：协作板消息投递语义（多智能体通讯设计 §3.1/§3.2/§3.4）
# ---------------------------------------------------------------------------
#: 只做增量列扩展 + 一个组合索引，**不新建表**（仍是 21 张表 + 迁移/日志表）。
#:
#: - ``correlation_id``：一次任务从派发到交付共用同一个 id，是「至少一次投递」
#:   的去重键（收件人按 ``correlation_id + kind`` 幂等，见 §3.4）；
#: - ``requires_reply``：1 表示投递后进入收件人待办队列，未回则超时升级；
#: - ``deadline_at``：Unix 秒；``0`` 表示「无截止」——扫描器只认 ``> 0`` 的行，
#:   所以历史行（迁移前写入）默认 0，绝不会被误判成「刚过期」而批量误升级；
#: - ``priority``：排序/加权用（设计只规定默认 ``normal``，不设 CHECK，
#:   避免 UI 自定义优先级被旧约束挡掉）；
#: - ``status``：``queued → delivered → working → done / failed / timeout /
#:   cancelled``（§3.2）。历史行默认 ``queued``，但它们的
#:   ``requires_reply=0``，不会进入待办或超时扫描。
#:
#: 索引 ``(session_id, status, deadline_at)`` 对应两个真实查询：
#: 「本会话待办」按 status 过滤、「全库超时扫描」按 status + deadline 过滤。
SCHEMA_V9: Final = """
ALTER TABLE board_messages ADD COLUMN correlation_id TEXT NOT NULL DEFAULT '';
ALTER TABLE board_messages ADD COLUMN requires_reply INTEGER NOT NULL DEFAULT 0;
ALTER TABLE board_messages ADD COLUMN deadline_at REAL NOT NULL DEFAULT 0;
ALTER TABLE board_messages ADD COLUMN priority TEXT NOT NULL DEFAULT 'normal';
ALTER TABLE board_messages ADD COLUMN status TEXT NOT NULL DEFAULT 'queued';

CREATE INDEX IF NOT EXISTS idx_msgs_session_status
    ON board_messages(session_id, status, deadline_at);
"""

# ---------------------------------------------------------------------------
# v10：会话级 agent 模式与工作区（chat 为默认，不再有「只读会话」概念）
# ---------------------------------------------------------------------------
SCHEMA_V10: Final = """
ALTER TABLE swarm_sessions ADD COLUMN agent_mode TEXT NOT NULL DEFAULT 'chat';
ALTER TABLE swarm_sessions ADD COLUMN workspace_path TEXT NOT NULL DEFAULT '';
"""

# ---------------------------------------------------------------------------
# v11：chat_turns 有序片段（正文与工具调用按真实顺序配对）
# ---------------------------------------------------------------------------
#: 旧行只存拼接后的 ``content`` 与平坦的 ``tool_calls_json``，前端无法还原
#: 「先说了一段话 → 调工具 → 再接着说」的真实顺序。``segments_json`` 保存
#: ``[{"kind":"text","text":...},{"kind":"tool","name":...,"call_id":...}]``，
#: 空字符串表示旧数据 / 调用方未提供，读取时统一解析为 ``[]``；不破坏旧行。
SCHEMA_V11: Final = """
ALTER TABLE chat_turns ADD COLUMN segments_json TEXT NOT NULL DEFAULT '';
"""

# ---------------------------------------------------------------------------
# v12：打回流水（B-A4 中栏独立「打回」卡的数据源）
# ---------------------------------------------------------------------------
#: ``cards.rejections`` 只存累计次数、``last_rejection_reason`` 只存最后一次原因，
#: 无法还原「谁在什么时候因为什么打回」。本表按事件追加一行（只 INSERT，不 UPDATE），
#: 供快照聚合 ``rejections``（card_id / reason / at / by）。
SCHEMA_V12: Final = """
CREATE TABLE IF NOT EXISTS card_rejections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rejections_session
    ON card_rejections(session_id, run_id, id);
CREATE INDEX IF NOT EXISTS idx_rejections_card
    ON card_rejections(card_id, id);
"""

# ---------------------------------------------------------------------------
# v13：工具输出裁剪审计（POST /sessions/{id}/prune 的账本）
# ---------------------------------------------------------------------------
#: 裁剪是**破坏性**操作（把可重放的旧工具输出换成一行占位），事后必须能回答
#: 「哪一轮、哪个工具、裁掉多少字符」。本表只 INSERT，不改历史行；一次裁剪一行。
#: ``turn_seq`` 用 ``chat_turns.seq`` 口径（该工具输出所属的 user 轮），
#: 找不到所属轮时为 0——宁可留空也不编一个轮号。
SCHEMA_V13: Final = """
CREATE TABLE IF NOT EXISTS tool_prune_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    turn_seq INTEGER NOT NULL DEFAULT 0,
    tool TEXT NOT NULL DEFAULT '',
    chars INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tool_prune_session
    ON tool_prune_runs(session_id, id);
"""

# ---------------------------------------------------------------------------
# v14：会话级模型选择（UI 选的 provider/model 必须真正参与运行）
# ---------------------------------------------------------------------------
#: 只做增量列扩展。两列都存**用户选择本身**，不存补全后的默认值：
#: ``provider_id`` 为空 = 未选（运行时按 config.yaml 的默认路由）；
#: ``model`` 为空 = 该供应商的 ``default_model``（再退 ``models[0]``）。
#: 空模型不能被写成 0 或某个猜测值——「没选默认」和「选了默认」是两件事。
SCHEMA_V14: Final = """
ALTER TABLE swarm_sessions ADD COLUMN provider_id TEXT NOT NULL DEFAULT '';
ALTER TABLE swarm_sessions ADD COLUMN model TEXT NOT NULL DEFAULT '';
"""

# ---------------------------------------------------------------------------
# v15：通知中心 + 命令审批（用户可见的两条新链路）
# ---------------------------------------------------------------------------
#: **只新增两张表**，不改任何已发布列。两张表都不挂外键：
#:
#: - 通知是「用户的收件箱」，生命周期长于会话/运行/合并项——会话被删后历史通知
#:   仍应可读，因此不 ``ON DELETE CASCADE``（挂 FK 会把通知一起删掉）。
#: - 审批是「一次工具调用的决定」，可能发生在会话之外（headless/子代理），
#:   存的是当时的快照（session/run/card/worker/tool/args），不依赖目标行仍存在。
#:
#: ``notifications.dedupe_key`` 用**可空文本 + 部分唯一索引**做幂等：
#: 同一次 Run 收口只应产生一条通知；而手动暂停、合并重试这类**可以重复发生**的
#: 事件留 ``NULL``（SQLite 唯一索引忽略 NULL），不会被误去重。不使用空串默认值，
#: 否则多条 NULL 语义会撞成一条。
#:
#: ``tool_approvals`` 只追加、不改语义：``status`` 从 ``pending`` 单向前进到
#: ``allowed`` / ``denied`` / ``timeout`` / ``cancelled``，由 ``UPDATE ... WHERE
#: status='pending'`` 的 CAS 保证「一个审批只被决定一次」。
SCHEMA_V15: Final = """
CREATE TABLE IF NOT EXISTS notifications (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL DEFAULT '',
    run_id TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    level TEXT NOT NULL DEFAULT 'info',
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    source_id TEXT NOT NULL DEFAULT '',
    dedupe_key TEXT,
    read_at REAL,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_notifications_created
    ON notifications(created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_unread
    ON notifications(read_at, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_session
    ON notifications(session_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_notifications_dedupe
    ON notifications(dedupe_key) WHERE dedupe_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS tool_approvals (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL DEFAULT '',
    run_id TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL DEFAULT '',
    worker_id TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    tool_name TEXT NOT NULL,
    args_json TEXT NOT NULL DEFAULT '{}',
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    scope TEXT NOT NULL DEFAULT 'once',
    decided_by TEXT NOT NULL DEFAULT '',
    decision_note TEXT NOT NULL DEFAULT '',
    requested_at REAL NOT NULL,
    expires_at REAL NOT NULL DEFAULT 0,
    decided_at REAL
);

CREATE INDEX IF NOT EXISTS idx_approvals_status
    ON tool_approvals(status, requested_at);
CREATE INDEX IF NOT EXISTS idx_approvals_session
    ON tool_approvals(session_id, tool_name, status);
"""

# ---------------------------------------------------------------------------
# v16：团队成员（7 个内建角色 + 自定义成员）
# ---------------------------------------------------------------------------
#: **只新增一张表**，不改任何已发布列。表里只存**自定义成员**：7 个内建角色
#: 的事实源仍是 :mod:`koven.roles.registry` / ``role_profiles``，不在这里复制
#: 一份，否则角色改名/换色后两处会漂移。
#:
#: - ``skills`` 是 JSON 数组文本（与 ``*_json`` 列同语义）；自定义成员当前不参与
#:   派活，这里只保存用户声明的技能标签，读取端解析失败按 ``[]`` 处理；
#: - ``base_role`` 必须落在 :class:`koven.schemas.RoleId` 内，但**不建外键**：
#:   ``RoleId`` 是 Python 枚举不是表，且归档成员要能在角色枚举演进后仍被读出；
#: - ``archived`` 是软删除：``DELETE`` 只置 1，历史卡片/会话里的 role 字符串
#:   不受影响（它们本来就存 ``RoleId``，不引用本表）；
#: - 同名校验由**部分唯一索引** ``lower(name) WHERE archived = 0`` 兜底：归档
#:   成员不占用名字，重新添加同名成员时服务层会复用该行并解除归档。
SCHEMA_V16: Final = """
CREATE TABLE IF NOT EXISTS team_members (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    base_role TEXT NOT NULL,
    portrait TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '',
    skills TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_team_members_name_active
    ON team_members(lower(name)) WHERE archived = 0;
CREATE INDEX IF NOT EXISTS idx_team_members_archived
    ON team_members(archived, created_at);
"""

#: v17：项目外观元数据（icon / color）与会话 diff 行内批注表。
SCHEMA_V17: Final = """
ALTER TABLE projects ADD COLUMN icon TEXT NOT NULL DEFAULT '';
ALTER TABLE projects ADD COLUMN color TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS diff_comments (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    file_path TEXT NOT NULL,
    line_number INTEGER NOT NULL,
    author TEXT NOT NULL DEFAULT 'user',
    body TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_diff_comments_session
    ON diff_comments(session_id, file_path, created_at);
"""

#: 有序迁移列表：``(version, sql, description)``。只允许追加，禁止修改已发布版本。
MIGRATIONS: Final[list[tuple[int, str, str]]] = [
    (1, SCHEMA_V1, "layered v1: 21 tables incl. A-002 board_messages and A-005 role_profiles"),
    (2, SCHEMA_V2, "v2: workspace_locks owner_pid/ttl_seconds/meta_json for P2-05 lock reclaim"),
    (3, SCHEMA_V3, "v3: merge_queue conflict/dod/notify evidence columns for P2-06"),
    (4, SCHEMA_V4, "v4: working_memory_items.source_turn_seq for fork checkpoint ordering"),
    (5, SCHEMA_V5, "v5: llm_requests call ledger for A-010 error codes, cached tokens and cost"),
    (6, SCHEMA_V6, "v6: compaction_runs write-ahead log for A-009 prune/fold/handoff stages"),
    (7, SCHEMA_V7, "v7: anchor_events append-only stream for A-011 anchor status history"),
    (8, SCHEMA_V8, "v8: runs.summary_json closeout summary (summary/files/error_code)"),
    (9, SCHEMA_V9, "v9: board_messages delivery envelope (correlation/requires_reply/deadline/priority/status)"),
    (10, SCHEMA_V10, "v10: swarm_sessions agent_mode + workspace_path for chat-first sessions"),
    (11, SCHEMA_V11, "v11: chat_turns.segments_json ordered text/tool segments"),
    (12, SCHEMA_V12, "v12: card_rejections append-only log for B-A4 rejection cards"),
    (13, SCHEMA_V13, "v13: tool_prune_runs audit log for POST /sessions/{id}/prune"),
    (14, SCHEMA_V14, "v14: swarm_sessions provider_id/model for session-level model selection"),
    (15, SCHEMA_V15, "v15: notifications inbox + tool_approvals command approval queue"),
    (16, SCHEMA_V16, "v16: team_members custom members with archived soft delete"),
    (17, SCHEMA_V17, "v17: projects icon/color metadata and diff_comments"),
]


def _validate_migrations() -> None:
    versions = [item[0] for item in MIGRATIONS]
    if versions != sorted(set(versions)):
        raise RuntimeError(f"MIGRATIONS 版本必须严格递增且不重复：{versions}")
    for version, sql, description in MIGRATIONS:
        if not isinstance(version, int) or version <= 0:
            raise RuntimeError(f"非法迁移版本：{version!r}")
        if not sql.strip() or not description.strip():
            raise RuntimeError(f"迁移 {version} 缺少 SQL 或描述")


def split_sql_statements(sql: str) -> list[str]:
    """按 ``;`` 切分 SQL，尊重单/双引号与 ``--`` 行注释。

    ``sqlite3.executescript`` 会隐式提交当前事务，无法与 ``schema_migrations``
    写入组成原子迁移；因此这里自行切分后逐条 ``execute``。
    """
    statements: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    in_line_comment = False
    i = 0
    length = len(sql)
    while i < length:
        char = sql[i]
        nxt = sql[i + 1] if i + 1 < length else ""
        if in_line_comment:
            if char == "\n":
                in_line_comment = False
                buf.append(char)
            i += 1
            continue
        if in_single:
            buf.append(char)
            if char == "'":
                if nxt == "'":
                    buf.append(nxt)
                    i += 2
                    continue
                in_single = False
            i += 1
            continue
        if in_double:
            buf.append(char)
            if char == '"':
                if nxt == '"':
                    buf.append(nxt)
                    i += 2
                    continue
                in_double = False
            i += 1
            continue
        if char == "-" and nxt == "-":
            in_line_comment = True
            i += 2
            continue
        if char == "'":
            in_single = True
            buf.append(char)
            i += 1
            continue
        if char == '"':
            in_double = True
            buf.append(char)
            i += 1
            continue
        if char == ";":
            statement = "".join(buf).strip()
            if statement:
                statements.append(statement)
            buf.clear()
            i += 1
            continue
        buf.append(char)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(SCHEMA_MIGRATIONS_DDL)


def current_version(conn: sqlite3.Connection) -> int:
    """返回已应用的最大版本；无表或空表返回 0。"""
    has_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    if not has_table:
        return 0
    row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()
    return int(row[0] or 0) if row else 0


def schema_version_of(conn: sqlite3.Connection) -> int:
    """:func:`current_version` 的语义化别名。"""
    return current_version(conn)


def apply_migrations(conn: sqlite3.Connection) -> list[int]:
    """按序应用缺失迁移，返回本次实际执行的版本列表（幂等）。"""
    _validate_migrations()
    code_max = max(version for version, _sql, _desc in MIGRATIONS)

    conn.execute("BEGIN IMMEDIATE")
    try:
        _ensure_table(conn)
        applied = {
            int(row[0])
            for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
        }
        applied_max = max(applied) if applied else 0
        if applied_max > code_max:
            raise SchemaVersionError(
                f"数据库 schema 版本 {applied_max} 高于代码支持的最大版本 {code_max}；"
                "请升级应用，禁止旧代码改写新库。"
            )
        applied_now: list[int] = []
        for version, sql, description in MIGRATIONS:
            if version in applied:
                continue
            for statement in split_sql_statements(sql):
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, description, time.time()),
            )
            applied_now.append(version)
        conn.execute("COMMIT")
        return applied_now
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
