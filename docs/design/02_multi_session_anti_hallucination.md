# Dev Swarm Desktop：多会话模型与系统性防上下文幻觉架构设计

> **文档编号**：`02_multi_session_anti_hallucination.md`  
> **角色**：多会话模型与防上下文幻觉架构设计师（`session-grounding`）  
> **调研基准**：只读审阅 [HANDOFF_STANDALONE_DESKTOP.md](file:///C:/Users/35337/.gemini/antigravity/brain/c26a43e4-b4f2-4428-9b12-bb17b212789f/HANDOFF_STANDALONE_DESKTOP.md) 及现有核心模块 [core/db.py](file:///E:/vscode/hermes-dev-swarm/core/db.py)、[core/orchestrator.py](file:///E:/vscode/hermes-dev-swarm/core/orchestrator.py)、[core/merge_queue.py](file:///E:/vscode/hermes-dev-swarm/core/merge_queue.py)、[core/skill_loader.py](file:///E:/vscode/hermes-dev-swarm/core/skill_loader.py)、[roles/registry.py](file:///E:/vscode/hermes-dev-swarm/roles/registry.py)、[dashboard/plugin_api.py](file:///E:/vscode/hermes-dev-swarm/dashboard/plugin_api.py)（零代码修改）。

---

## 一、设计目标与核心问题剖析

在原 Hermes 插件版 `dev-swarm` 中，系统围绕单一 `runs` 表与宿主会话标识（`controller_session_key` / `controller_session_id`）运转（见 [core/db.py](file:///E:/vscode/hermes-dev-swarm/core/db.py#L22-L42)）。迁移为独立桌面应用 **Dev Swarm Desktop** 后，必须在架构层彻底解决两类核心痛点：

1. **同一本地项目下的多独立 Swarm 对话（Multi-Session per Project）**：
   - 用户针对同一个本地仓库，常需要同时或先后开展多个互不干扰的任务：例如「会话 A：重构鉴权模块（写）」、「会话 B：安全与性能侦察（只读）」、「会话 C：新设置页 UI 开发（写）」，或在一个上下文已变脏/走偏的长对话之外另起一个「会话 D：干净执行」。
   - 现有 `core/db.py` 缺少 `Project` 和 `SwarmSession` 两级实体，`repo_path` 直接挂在 `runs` 上；`core/merge_queue.py` 直接在 `repo_path` 主目录执行 `git checkout` / `git rebase`（见 [core/merge_queue.py](file:///E:/vscode/hermes-dev-swarm/core/merge_queue.py#L101-L132)），一旦同项目存在两个并发会话就会相互踩踏工作区。

2. **系统性防治上下文幻觉（Context Hallucination）**：
   - 多智能体编程中最致命的幻觉并非「模型不懂语法」，而是**状态与事实失真**：
     - **跨会话串台**：会话 B 隐式读到会话 A 未合并的对话记忆或临时结论。
     - **陈旧事实（Stale Context）**：底层代码已被用户、其他会话合并或同会话其他波次修改，但 Architect/Worker 仍拿着过期缓存的文件内容或行号做修改。
     - **长对话压缩失真**：常规滑动窗口/自由摘要把「已否决的旧方案」「待确认猜测」「已锁定契约」混为一谈，导致多轮后约束退化或编造接口字段。
     - **转述与虚报幻觉**：子角色未运行完整测试却宣称通过，或 Architect 在未核验工作区真实证据时脑补汇总结果。
     - **不可观测/不可恢复**：用户不知道当前 AI 绑定在哪个分支/commit，无法查看或修正 AI 的记忆错误，陷入死胡同后只能从零重来。

---

## 二、完整层级数据模型与 SQLite Schema 演进

### 2.1 核心实体层级关系

独立桌面版将原有的扁平 `Run -> Wave -> Card` 升级为**五级严格分层模型**：

```
Project (1)
 └── SwarmSession (N)          # 独立 Swarm 对话（绑定隔离工作区/分支与专属记忆）
      ├── ChatTurn (N)         # Architect 主控对话流
      ├── WorkingMemory (N)    # 四分区结构化记忆（Pinned/Decision/Question/Evidence）
      ├── ContextAnchor (N)    # 事实锚点（文件路径 + Commit SHA / 内容哈希）
      └── Run (N)              # 会话内的一次完整 Swarm 编排执行（支持同会话连续多轮 Run）
           ├── Wave (N)        # 执行波次（带 CAS 原子推进锁）
           ├── Card (N)        # 角色任务卡（独立 ownership 与 attempt）
           ├── BoardMessage (N)# 团队协作板消息（支持附件/证据引用）
           ├── EvidenceRecord (N) # 工具实测审计证据台账
           └── MergeQueue (N)  # 两级串行合并队列（Card->Session，Session->Base）
```

```mermaid
erDiagram
    PROJECTS ||--o{ SWARM_SESSIONS : "1:N owns"
    PROJECTS ||--o{ WORKSPACE_LOCKS : "1:N locks"
    PROJECTS ||--o{ MERGE_QUEUE : "1:N serializes"
    SWARM_SESSIONS ||--o{ RUNS : "1:N executes"
    SWARM_SESSIONS ||--o{ CHAT_TURNS : "1:N records"
    SWARM_SESSIONS ||--o{ WORKING_MEMORY_ITEMS : "1:N structures"
    SWARM_SESSIONS ||--o{ CONTEXT_ANCHORS : "1:N grounds"
    SWARM_SESSIONS ||--o{ SESSION_REFERENCES : "explicit readonly refs"
    RUNS ||--o{ WAVES : "1:N schedules"
    RUNS ||--o{ CARDS : "1:N dispatches"
    RUNS ||--o{ BOARD_MESSAGES : "1:N logs"
    RUNS ||--o{ COST_LEDGER : "1:N meters"
    CARDS ||--o{ CHILD_RUNS : "1:N attempts"
    CARDS ||--o{ EVIDENCE_RECORDS : "1:N proves"
    CARDS ||--o{ TOOL_EXECUTION_LOGS : "1:N traces"
```

### 2.2 三级上下文隔离边界（严格权限矩阵）

| 作用域层级 | 包含的数据资产 | 跨会话可见性 | 跨角色可见性 | 写入控制规则 |
|---|---|---|---|---|
| **1. 项目级共享信息**<br>(`Project-Shared Scope`) | - `projects` 元信息（`root_path`、`vcs_type`、`default_base_branch`、`default_dod_commands`）<br>- 仓库根目录 `AGENTS.md` / `CLAUDE.md`<br>- 跨会话只读锁状态（`workspace_locks`）与项目级串行 `merge_queue`<br>- **显式发布/封存的只读产物快照**（如某次已完成 Run 导出的审阅报告） | **只读共享**（所有同项目会话可见，但外部未合入改动不可见） | 所有角色只读可见（`AGENTS.md` 摘要通过 `skill_loader` 注入） | 仅用户设置、项目初始化器、Merge Queue 状态机可写；**AI 角色严禁隐式写入全局共享记忆** |
| **2. 会话级隔离上下文**<br>(`Session-Isolated Scope`) | - `swarm_sessions`（绑定 `workspace_mode`、`worktree_path`、`session_branch`、`base_commit_sha`）<br>- `chat_turns`（Architect 对话流）<br>- `working_memory_items`（`pinned_fact` / `decision` / `open_question` / `evidence_ledger`）<br>- `context_anchors`（文件哈希与陈旧状态）<br>- 会话内全部 `runs` / `waves` / `cards` / `board_messages` / `cost_ledger`<br>- 显式添加的 `session_references` | **严格零隐式可见**（仅用户显式触发「跨会话只读引用」时注入只读快照） | Architect 拥有全局视图；Worker 仅获注入 `contract_md`、相关 `pinned_fact`/`decision` 与最近少量 `board_messages` | 所有 DB 查询强制带 `session_id` 过滤；Architect 的自由对话流不直接泄漏给子角色 |
| **3. Run / 角色私有上下文**<br>(`Run & Role-Private Scope`) | - `child_runs`（单次 Card attempt 或 Verifier 轮次的隔离消息数组）<br>- `role_skills/` 私有阶段技能（`select_skill_files`）<br>- `tool_execution_logs` 与 `evidence_records`<br>- 卡片专属子分支（`swarm/<session_short>/<card_id>`） | **完全不可见** | **单轮私有**：<br>- `frontend`/`backend`/`docs` 互不共享推理过程，仅通过 `board_messages` 通信<br>- `verifier` 启用**白纸对抗视图**（屏蔽开发者辩解与推理过程，只看 Contract + Diff + Ownership + DoD + 真实工具输出） | 由 `AgentRuntime` 为每次 `child_run` 新建独立上下文容器；任务结束后只将结构化 `Receipt + Evidence` 回流到会话层 |

### 2.3 SQLite Schema 演进与完整 DDL

基于现有 [core/db.py](file:///E:/vscode/hermes-dev-swarm/core/db.py#L21-L156) 的 SQLite WAL（`journal_mode=WAL`、`synchronous=NORMAL`、`busy_timeout=5000`、`foreign_keys=ON`）机制进行平滑演进：

1. **保留与演进原则**：
   - 保留 `runs`、`waves`、`cards`、`board_messages`、`cost_ledger`、`merge_queue` 的核心列与状态机语义，确保现有 `core/orchestrator.py` 的波次推进与 `try_claim_wave_advance` CAS 逻辑可高比例复用。
   - 新增 `projects`、`swarm_sessions`、`chat_turns`、`working_memory_items`、`context_anchors`、`evidence_records`、`tool_execution_logs`、`session_references`、`workspace_locks`、`schema_migrations`；将原 `child_mappings` 演进为 `child_runs`（保留 `subagent_id` 映射兼容）。
   - `runs` 中的 `controller_session_key` / `controller_session_id` 标记为兼容冗余字段，在独立桌面端统一由 `session_id`（外键指向 `swarm_sessions.id`）取代；`repo_path` 在运行时精确指代**当前会话实际执行目录**（即 Worktree 目录或项目根目录），而原始项目路径保存在 `projects.root_path`。

```sql
-- ============================================================================
-- 0. Schema 版本管理
-- ============================================================================
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at REAL NOT NULL
);

-- ============================================================================
-- 1. Project (项目层 - Project-Shared Scope)
-- ============================================================================
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,                              -- e.g. "proj-a1b2c3d4"
    name TEXT NOT NULL,
    root_path TEXT NOT NULL UNIQUE,                   -- 规范化后的本地绝对路径
    vcs_type TEXT NOT NULL DEFAULT 'git',             -- 'git' | 'plain'
    default_base_branch TEXT NOT NULL DEFAULT 'main',
    default_dod_commands_json TEXT NOT NULL DEFAULT '[]',
    agents_md_sha256 TEXT NOT NULL DEFAULT '',        -- 监测 AGENTS.md/CLAUDE.md 变更
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

-- ============================================================================
-- 2. SwarmSession (会话层 - Session-Isolated Scope)
-- ============================================================================
CREATE TABLE IF NOT EXISTS swarm_sessions (
    id TEXT PRIMARY KEY,                              -- e.g. "sess-9f8e7d6c"
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',            -- 'active' | 'paused' | 'completed' | 'archived'
    workspace_mode TEXT NOT NULL DEFAULT 'isolated_worktree',
        -- 'readonly_head' | 'isolated_worktree' | 'direct_workspace' | 'mirror_sandbox'
    worktree_path TEXT NOT NULL DEFAULT '',           -- 会话独立工作目录（readonly/direct 则等于 root_path）
    session_branch TEXT NOT NULL DEFAULT '',          -- e.g. "swarm/sess-9f8e7d6c"
    base_branch TEXT NOT NULL DEFAULT 'main',
    base_commit_sha TEXT NOT NULL DEFAULT '',         -- 会话创建/最近一次同步时的基线 commit
    head_commit_sha TEXT NOT NULL DEFAULT '',         -- 当前工作区最新 commit
    grounding_status TEXT NOT NULL DEFAULT 'healthy', -- 'healthy' | 'stale' | 'conflict' | 'missing_repo'
    stale_anchor_count INTEGER NOT NULL DEFAULT 0,
    parent_session_id TEXT NOT NULL DEFAULT '',       -- 从哪个会话 Fork 而来（空表示全新干净会话）
    forked_from_turn_id TEXT NOT NULL DEFAULT '',
    forked_from_wave INTEGER,
    compaction_count INTEGER NOT NULL DEFAULT 0,
    archived_at REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_project ON swarm_sessions(project_id, status, updated_at DESC);

-- ============================================================================
-- 3. Run / Wave / Card (编排执行层 - 演进自现有 core/db.py)
-- ============================================================================
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'collab',              -- 'audit' | 'collab' | 'goal'
    phase TEXT NOT NULL DEFAULT 'planning',
        -- 'planning' | 'contract_locked' | 'running' | 'verifying' | 'paused' | 'completed' | 'failed'
    repo_path TEXT NOT NULL DEFAULT '',               -- 有效执行路径（Worktree 或 root_path）
    base_branch TEXT NOT NULL DEFAULT 'main',
    base_commit_sha TEXT NOT NULL DEFAULT '',         -- Run 启动锁定的基线 SHA
    controller_session_key TEXT NOT NULL DEFAULT '',  -- [兼容保留]
    controller_session_id TEXT NOT NULL DEFAULT '',   -- [兼容保留，默认写入 session_id]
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
    status TEXT NOT NULL DEFAULT 'pending',           -- 'pending' | 'running' | 'verifying' | 'completed'
    advance_claimed INTEGER NOT NULL DEFAULT 0,       -- CAS 原子防重唤醒锁
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (run_id, wave)
);

CREATE TABLE IF NOT EXISTS cards (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    wave INTEGER NOT NULL DEFAULT 1,
    role TEXT NOT NULL,                               -- 7 角色之一
    stage TEXT NOT NULL DEFAULT 'develop',
    ui_mode TEXT NOT NULL DEFAULT 'app',
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    ownership_json TEXT NOT NULL DEFAULT '[]',
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'contract',
        -- 'contract' | 'developing' | 'review' | 'done' | 'blocked' | 'interrupted'
    attempt INTEGER NOT NULL DEFAULT 0,
    rejections INTEGER NOT NULL DEFAULT 0,
    last_rejection_reason TEXT NOT NULL DEFAULT '',
    blocked_reason TEXT NOT NULL DEFAULT '',
    human_reply TEXT NOT NULL DEFAULT '',
    subagent_id TEXT NOT NULL DEFAULT '',
    verifier_subagent_id TEXT NOT NULL DEFAULT '',
    child_session_id TEXT NOT NULL DEFAULT '',
    correlation_id TEXT NOT NULL DEFAULT '',
    worktree_path TEXT NOT NULL DEFAULT '',           -- 卡片级子工作树路径（若开启）
    worktree_branch TEXT NOT NULL DEFAULT '',         -- e.g. "swarm/<sess_short>/<card_id>"
    base_commit_sha TEXT NOT NULL DEFAULT '',
    head_commit_sha TEXT NOT NULL DEFAULT '',
    evidence_status TEXT NOT NULL DEFAULT 'none',     -- 'none' | 'verified' | 'missing' | 'stale'
    handle_json TEXT NOT NULL DEFAULT '{}',
    summary TEXT NOT NULL DEFAULT '',
    last_activity_at REAL NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cards_run_wave ON cards(run_id, wave, status);
CREATE INDEX IF NOT EXISTS idx_cards_session ON cards(session_id, status);

-- ============================================================================
-- 4. 对话流、协作板与角色私有运行映射
-- ============================================================================
CREATE TABLE IF NOT EXISTS chat_turns (
    id TEXT PRIMARY KEY,                              -- e.g. "turn-0001"
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL DEFAULT '',
    seq INTEGER NOT NULL,                             -- 会话内单调递增序号
    role TEXT NOT NULL,                               -- 'user' | 'architect' | 'system'
    content TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',      -- 粘贴图片等本地资产引用
    tool_calls_json TEXT NOT NULL DEFAULT '[]',
    token_count INTEGER NOT NULL DEFAULT 0,
    is_compacted INTEGER NOT NULL DEFAULT 0,          -- 1=已折叠进历史窗口，原文仍可按需回溯
    compacted_group_id TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    UNIQUE (session_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_turns_session_seq ON chat_turns(session_id, seq);

CREATE TABLE IF NOT EXISTS board_messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'progress',
    body TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',      -- CardDetailDrawer 评论贴图支持
    evidence_refs_json TEXT NOT NULL DEFAULT '[]',    -- 关联 evidence_records.id 列表
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_msgs_session_seq ON board_messages(session_id, seq);
CREATE INDEX IF NOT EXISTS idx_msgs_run ON board_messages(run_id, seq);

CREATE TABLE IF NOT EXISTS child_runs (               -- 演进自 child_mappings
    subagent_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    worker_role TEXT NOT NULL DEFAULT 'developer',    -- 'developer' | 'verifier'
    attempt INTEGER NOT NULL DEFAULT 1,
    child_session_id TEXT NOT NULL DEFAULT '',
    correlation_id TEXT NOT NULL DEFAULT '',
    worktree_path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'running',           -- 'running' | 'completed' | 'failed' | 'aborted'
    created_at REAL NOT NULL,
    finished_at REAL
);

CREATE INDEX IF NOT EXISTS idx_child_runs_card ON child_runs(card_id, created_at DESC);

-- ============================================================================
-- 5. 防幻觉核心表：事实锚点、结构化记忆、证据台账、工具审计、跨会话引用
-- ============================================================================
CREATE TABLE IF NOT EXISTS context_anchors (
    id TEXT PRIMARY KEY,                              -- e.g. "anc-12ab34cd"
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL DEFAULT '',
    workspace_key TEXT NOT NULL DEFAULT 'session',
        -- 工作区作用域键（如 "session" 或 "card:<card_id>" / worktree_path 哈希），防止同会话多卡子 Worktree 撞键
    anchor_type TEXT NOT NULL,
        -- 'file_slice' | 'symbol_def' | 'git_head' | 'dir_tree' | 'command_output'
    target_path TEXT NOT NULL,                        -- 相对 repo 路径，如 "core/db.py"
    symbol_name TEXT NOT NULL DEFAULT '',
    line_start INTEGER NOT NULL DEFAULT 0,
    line_end INTEGER NOT NULL DEFAULT 0,
    repo_commit_sha TEXT NOT NULL DEFAULT '',         -- Git HEAD/Tree SHA
    content_sha256 TEXT NOT NULL DEFAULT '',          -- 实际读取片段或完整文件的 SHA256
    file_mtime REAL NOT NULL DEFAULT 0.0,
    file_size INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'fresh',             -- 'fresh' | 'stale' | 'missing'
    stale_reason TEXT NOT NULL DEFAULT '',
    last_verified_at REAL NOT NULL,
    created_at REAL NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_anchors_dedup
    ON context_anchors(session_id, workspace_key, anchor_type, target_path, symbol_name, line_start, line_end);
CREATE INDEX IF NOT EXISTS idx_anchors_session_status ON context_anchors(session_id, workspace_key, status);

CREATE TABLE IF NOT EXISTS working_memory_items (
    id TEXT PRIMARY KEY,                              -- e.g. "mem-0012"
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL,
        -- 'pinned_fact' | 'decision' | 'open_question' | 'evidence_ledger'
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
        -- 'active' | 'superseded' | 'stale' | 'resolved'
    anchor_id TEXT NOT NULL DEFAULT '',               -- 强绑定 context_anchors.id
    evidence_id TEXT NOT NULL DEFAULT '',             -- 强绑定 evidence_records.id
    source_role TEXT NOT NULL DEFAULT 'architect',
    source_turn_id TEXT NOT NULL DEFAULT '',
    superseded_by TEXT NOT NULL DEFAULT '',           -- 指向取代它的新 decision/fact id
    pinned_by_user INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_session_cat ON working_memory_items(session_id, category, status);

CREATE TABLE IF NOT EXISTS evidence_records (
    id TEXT PRIMARY KEY,                              -- e.g. "ev-88aabb11"
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    attempt INTEGER NOT NULL DEFAULT 1,
    actor_role TEXT NOT NULL,
    kind TEXT NOT NULL,
        -- 'command_run' | 'test_suite' | 'file_diff' | 'browser_check' | 'verifier_verdict'
    command TEXT NOT NULL DEFAULT '',
    cwd TEXT NOT NULL DEFAULT '',
    exit_code INTEGER,
    output_excerpt TEXT NOT NULL DEFAULT '',
    output_sha256 TEXT NOT NULL DEFAULT '',
    files_touched_json TEXT NOT NULL DEFAULT '[]',
    commit_sha TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_evidence_card ON evidence_records(card_id, attempt, created_at);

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
    status TEXT NOT NULL DEFAULT 'ok',                -- 'ok' | 'error' | 'blocked'
    duration_ms INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tool_logs_session_card ON tool_execution_logs(session_id, card_id, id);

CREATE TABLE IF NOT EXISTS session_references (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    target_session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    source_session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    source_run_id TEXT NOT NULL DEFAULT '',
    ref_type TEXT NOT NULL,                           -- 'decision_snapshot' | 'audit_report' | 'contract'
    title TEXT NOT NULL,
    snapshot_md TEXT NOT NULL,                        -- 显式凝固的只读摘要，绝不动态偷读源会话聊天流
    source_commit_sha TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'valid',             -- 'valid' | 'stale' | 'revoked'
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_session_refs_target ON session_references(target_session_id, status);

-- ============================================================================
-- 6. 并发锁、两级合并队列与成本台账
-- ============================================================================
CREATE TABLE IF NOT EXISTS workspace_locks (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL DEFAULT '',
    lock_scope TEXT NOT NULL,
        -- 'project_exclusive_write' | 'session_readonly' | 'worktree_write' | 'path_ownership' | 'merge_queue'
    resource_key TEXT NOT NULL,                       -- e.g. "proj:root" 或 "path:src/auth/"
    acquired_at REAL NOT NULL,
    heartbeat_at REAL NOT NULL,
    released_at REAL
);

CREATE INDEX IF NOT EXISTS idx_locks_active ON workspace_locks(project_id, lock_scope, released_at);

CREATE TABLE IF NOT EXISTS merge_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL DEFAULT '',
    merge_level TEXT NOT NULL DEFAULT 'card_to_session', -- 'card_to_session' | 'session_to_base'
    branch TEXT NOT NULL,                             -- 源分支
    target_branch TEXT NOT NULL DEFAULT 'main',       -- 目标分支
    base_commit_sha TEXT NOT NULL DEFAULT '',
    head_commit_sha TEXT NOT NULL DEFAULT '',
    merged_commit_sha TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
        -- 'queued' | 'rebasing' | 'verifying' | 'merged' | 'conflict' | 'failed'
    detail TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_merge_project_status ON merge_queue(project_id, status, id);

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
```

### 2.4 从旧版 `dev-swarm` 到独立桌面端的迁移策略

1. **版本化迁移器**：启动时由 `SwarmDB` 检查 `schema_migrations`，若存在旧版单表库导入需求（用户可选导入），自动执行一次离线兼容导入：为每个去重后的 `repo_path` 生成一条 `projects` 记录，为每条历史 `run`（或按原 `controller_session_key` 分组）创建对应的 `swarm_sessions` 记录，并回填 `project_id` 与 `session_id`。
2. **重启孤儿锁与中断状态清理**：沿用并增强 `reconcile_interrupted_on_startup()`（见 [core/db.py](file:///E:/vscode/hermes-dev-swarm/core/db.py#L860-L890)）：启动时自动将遗留未释放的 `workspace_locks` 标记释放，将 `developing`/`review` 卡片标为 `interrupted`，并在对应 `swarm_sessions` 下写入系统提示，避免重启后假死锁。

---

## 三、同项目多 Swarm 对话并发与 Git / 文件冲突治理

### 3.1 会话级 Git Worktree 与分支策略

针对「同一 Git 项目同时运行多个 Swarm 会话」，核心设计原则是：**绝不在用户正在查看的项目主工作目录（`projects.root_path`）上直接切换分支或并发写文件**。

#### 1. 会话工作区模式（`workspace_mode`）自动路由

| 会话类型 / 模式 | `workspace_mode` | 物理工作目录 | 分支策略 | 允许写入？ |
|---|---|---|---|---|
| **只读调研 / 安全审计** (`audit` 或纯侦察会话) | `readonly_head` | 直接指向 `projects.root_path`（只读挂载视图） | 不建新分支，记录启动时 `base_commit_sha` | **否**（工具沙箱硬拦截写工具） |
| **标准研发会话** (`collab` / `goal` 且为 Git 仓库) | `isolated_worktree` | 独立 Worktree 目录（见下节路径规范） | 创建会话集成主分支 `swarm/<sess_short>`（基于 `base_branch` 的最新 `HEAD`） | **是**（仅限本 Worktree 内） |
| **非 Git 目录单写会话** | `direct_workspace` | `projects.root_path` | 无 Git 分支；写前建立增量备份快照 | **是**（需持有项目级排他写锁） |
| **非 Git 目录并行写（可选）** | `mirror_sandbox` | 沙箱镜像目录（排除重型依赖） | 无 Git 分支；完成后结构化 Diff 回写 | **是**（限沙箱内，需人工确认应用补丁） |

#### 2. Windows 下的 Git Worktree 工程实践（关键避坑）

数据根目录统一为 `%LOCALAPPDATA%\DevSwarmDesktop\`（支持 `DEV_SWARM_HOME` 环境变量覆盖）。在 Windows 环境下，Git Worktree 有三个真实高危坑点，必须在架构层预先规避：
- **路径长度（`MAX_PATH` 260 字符限制）**：若放在过深目录下，遇到 `node_modules` 或深层嵌套包名极易超限。
  - **统一短路径规范**：Worktree 一律置于 `%LOCALAPPDATA%\DevSwarmDesktop\wt\<proj_8hex>\<sess_8hex>`（包含合并暂存区 `_merge_staging`，卡片级子工作树置于 `<sess_8hex>_<card_6hex>`），且**每次执行 `git` 子进程命令显式传入 `-c core.longpaths=true`**，避免永久篡改用户全局或仓库 `.git/config`。
- **重型依赖目录复用与 Junction 误删防护（`node_modules` / `.venv`）**：
  - **首选只读环境变量注入**：Worktree 创建后，若主仓库存在 `.venv` 或 `node_modules` 且当前卡片未修改 `package-lock.json` / `pyproject.toml`，优先在子进程沙箱环境注入 `VIRTUAL_ENV`、`PATH` 或 `NODE_PATH` 只读引用主仓依赖，**避免创建目录联接**。
  - **Junction 兜底严格规范（防误删与防写污染）**：仅当工具链强依赖本地相对 `node_modules` 解析时才允许使用 `mklink /J` 创建只读 Junction，且必须遵守两条铁律：
    1. **写前必剥离**：严禁直接向 Junction 目标执行 `npm install` / `pip install`（会反向污染主仓库）；一旦卡片需变更依赖或锁文件，写前必须先解除 Junction 并安装独立依赖；
    2. **清理前必先识别剥离**：在执行 `git worktree remove` 或 `shutil.rmtree` 之前，必须先扫描工作树中的 Junction/Reparse Point（Windows 下通过 `os.path.isjunction` / `FILE_ATTRIBUTE_REPARSE_POINT` 判断），**使用 `os.rmdir()`（或 `fsutil reparsepoint delete`）逐个剥离 Junction 自身**，严禁对未剥离 Junction 的目录树调用递归删除，彻底杜绝误删主仓 `node_modules` / `.venv`。
- **Windows 文件占用锁导致清理失败**：被测试服务器或 Node/Python 子进程锁定的 Worktree 无法直接 `git worktree remove`。
  - **解决方案**：复用并增强 [core/merge_queue.py](file:///E:/vscode/hermes-dev-swarm/core/merge_queue.py#L54-L77) 的 `cleanup_worktree_processes()`，所有由某一 `session_id` / `card_id` 派生出的终端进程纳入 Win32 Job Object / 进程树追踪；归档或删除会话 Worktree 前先终止对应 PID 树、剥离 Junction，再执行 `git -c core.longpaths=true worktree remove --force`。

#### 3. 同会话内的多卡片并行 vs 会话分支集成（两级隔离）

在一个 `isolated_worktree` 会话内部，如果同一 Wave 有多张写卡片（如 Card 1 `frontend` 改 `src/ui/**`，Card 2 `backend` 改 `src/api/**`）：
- **强校验无重叠时**：可共享会话 Worktree 并行（由 Tool Sandbox 强制校验每张卡只能修改其 `ownership` 范围内的路径，越界直接拦截），或为每张卡再派生子 Worktree `%LOCALAPPDATA%\DevSwarmDesktop\wt\<proj_8hex>\<sess_8hex>_<card_6hex>` + 子分支 `swarm/<sess_short>/<card_id>`。
- **推荐默认策略**：**会话级 Worktree + 卡片级路径沙箱互斥**（轻量且省磁盘）为主；当同 Wave 出现无法完全静态切分路径的并发写任务或需要严格回滚单卡时，按卡派生子 Worktree `swarm/<sess_short>/<card_id>`（锚点记录各自独立 `workspace_key`），卡片经 Verifier 通过后先通过**一级合并（`card_to_session`）**进入 `swarm/<sess_short>`，全部 Wave 完成后再进入**二级合并（`session_to_base`）**。

---

### 3.2 并行只读调研与写任务的并发锁模型

为保证同一项目下多会话并发安全，引入 `LockManager`（持久化于 `workspace_locks` 表 + 内存快速检查）：

#### 并发兼容性矩阵

| 会话 A \ 会话 B | `readonly_head`（只读会话） | `isolated_worktree`（Git 隔离写） | `direct_workspace`（直写锁） | Merge Queue (`session_to_base`) |
|---|---|---|---|---|
| **`readonly_head`** | **允许并行** | **允许并行**（B 改自己的 Worktree，不污染 A 看到的 `root_path`） | **允许但标陈旧警告**（B 写 `root_path` 会触发 A 的 `context_anchors` 变 `stale`） | **允许**（Merge 推进 `base_branch` 后广播刷新 A 的锚点） |
| **`isolated_worktree`** | **允许并行** | **允许并行**（独立 Worktree + 独立 `session_branch`，**并做重叠预警**） | **禁止**（需先释放直写锁） | **允许**（但 `Merge` 推进后需触发活跃写会话的 `stale` 检查） |
| **`direct_workspace`** | **允许但标陈旧警告** | **禁止** | **互斥阻塞**（项目级排他写锁 `project_exclusive_write`） | **互斥阻塞**（先释放直写锁再合入） |

#### 三重锁机制细则
1. **读/写分离锁（Read/Write Lock）**：
   - `audit` / `researcher` / `security` 会话或卡片默认只拿 `session_readonly` 标记，不阻塞任何其他只读会话或 `isolated_worktree` 会话。
   - **路径所有权软告警（Cross-Session Ownership Overlap Advisory）**：当会话 A（`isolated_worktree`）与会话 B（`isolated_worktree`）在锁定契约（`lock_contract`）时声明了重叠的 `ownership` 路径（如都计划修改 `core/orchestrator.py`），系统不硬性禁止并行，但立即在双方协作板与 UI 提示「会话 A 正在同一目录开发中，合并时可能产生冲突」，建议串行或明确切分文件。
2. **会话内卡片路径排他锁（`path_ownership`）**：
   - 在同一个 Wave 派发前（`dispatch_wave`），编排器检查同 Wave 内所有写卡的 `ownership` 列表；若路径前缀存在包含/交叠（如 `src/api/` 与 `src/api/auth.py`），自动拒绝同 Wave 并发，或强制将后者推迟到下一 Wave 并添加 `depends_on` 依赖。
   - Worker 的 `write_file`/`edit_file` 工具沙箱在执行前校验目标路径必须命中该卡片的 `ownership` 白名单，否则直接返回 `PermissionError: Path outside card ownership`。
3. **主目录脏状态保护（Dirty Main Tree Guard）**：
   - 如果用户自己在外部 VS Code 里修改了 `projects.root_path` 且未提交：
     - 新建 `isolated_worktree` 会话时，系统明确告知「主目录存在未提交修改，新 Worktree 将基于已提交的 `HEAD` 创建，不会包含你未提交的本地草稿」，由用户决定是否先暂存或以只读模式检查当前工作区。
     - 跨会话 Merge Queue 在执行 `session_to_base` 前，若目标 `root_path` 当前正检出在 `base_branch` 且工作区不洁净，**拒绝覆盖合并**，提示用户清理或由系统创建新集成分支，确保永不丢失用户手工代码。

---

### 3.3 跨会话串行 Merge Queue（两级合并架构）

现有 [core/merge_queue.py](file:///E:/vscode/hermes-dev-swarm/core/merge_queue.py) 仅有单 Run 概念且直接操作 `repo_path`。独立版升级为**项目级串行两级合并队列**：

1. **Level 1：会话内合入（`card_to_session`）**
   - 仅当卡片使用了独立子 Worktree（`swarm/<sess_short>/<card_id>`）时触发。
   - 在会话自己的 Worktree 内串行 `rebase swarm/<sess_short>` -> 运行卡级/波次测试 -> `--ff-only` 合入 `swarm/<sess_short>`。
2. **Level 2：跨会话合入项目基线（`session_to_base`）**
   - 当会话的一个 Run 完成（或用户点击「合入主分支」）时，进入项目级 `merge_queue`（按 `project_id` 全局获取 `merge_queue` 排他锁）。
   - **专用 Merge Staging Worktree**：系统在 `%LOCALAPPDATA%\DevSwarmDesktop\wt\<proj_8hex>\_merge_staging` 维护一个专用的合并暂存工作树执行合并，**绝不切换用户主工作目录 `root_path` 的分支**：
     1. 检查 `base_branch` 最新 `HEAD SHA`；
     2. 将 `swarm/<sess_short>` `rebase` 到最新 `base_branch`；
     3. **若 Rebase 冲突**：中止 rebase（`git -c core.longpaths=true rebase --abort`），将状态置为 `conflict`，自动在原会话创建一个修复卡片或唤醒 Architect 处理冲突，同时释放全局合并锁，不阻塞队列中其他无冲突会话；
     4. **Rebase 成功后，强制运行项目级 Verification Gate（`dod_commands`）**：**只要 `base_branch` 在本会话开发期间发生过前进（即 `session.base_commit_sha != current_base_head`）**，即使此前会话内测试通过，也必须在 Rebase 后的新代码上由 Verifier/系统重新执行验证门禁，防止“各自测试通过、合在一起崩溃”的集成幻觉；
     5. 通过后更新 `base_branch` 引用（若主目录正好位于 `base_branch` 且洁净，安全快进工作区；否则提示用户执行快进或更新），并广播 `merge.updated` 与 `git.status.changed` 事件。
   - **合并后陈旧传播（Post-Merge Stale Propagation）**：一旦 `session_to_base` 成功推进了 `base_branch`，后端立即扫描同项目下所有其他活跃会话的 `context_anchors`，凡是涉及本次合并变更文件列表的锚点一律标为 `stale`，广播 `context.health.updated` / `context.stale.detected`，并在对应会话顶部弹出「主分支已更新，N 个上下文文件已过期」告警！

---

### 3.4 非 Git 目录（Plain Directory）的隔离策略

当 `projects.vcs_type == 'plain'`（本地普通文档目录、脚本目录或未初始化 Git 的文件夹）时：

1. **多只读会话完全并行**：支持同时开启多个 `readonly_head` 会话进行文档梳理、代码分析或方案规划；使用 `(file_size, file_mtime, sha256)` 作为 `context_anchors` 指纹替代 Git SHA。
2. **写任务的两档隔离策略**：
   - **默认档：`direct_workspace` + 项目级排他写锁 + 自动增量快照**：
     - 同一非 Git 项目同一时刻**只允许 1 个会话持有 `project_exclusive_write` 锁**；试图开启第二个写会话时，UI 提示「当前目录非 Git 仓库，会话 X 正在写入中，新会话将以只读模式打开或排队等待」。
     - 在每个 Wave 写任务启动前，对目标 `ownership` 文件自动备份至 `%LOCALAPPDATA%\DevSwarmDesktop\snapshots\<proj_8hex>\<sess_8hex>\wave_<n>\`，支持一键回滚该 Wave 全部修改。
   - **增强档（可选）：`mirror_sandbox`（镜像沙箱拷贝）**：
     - 对于中小型目录（如 `< 500 MB` 或排除 `node_modules/.git/dist/build` 后），复制工作副本到 `%LOCALAPPDATA%\DevSwarmDesktop\wt\<proj_8hex>\<sess_8hex>`，允许多个写会话各自修改独立镜像；完成后由应用生成三向统一补丁（Unified Diff），供用户审阅冲突并一键应用回原目录。

---

## 四、系统性防上下文幻觉设计（5 层纵深防线）

```mermaid
flowchart TD
    L1["防线 1: 跨会话零隐式串台 (DB/Session 物理隔离 + 显式只读快照引用)"]
    L2["防线 2: 事实锚点与 Grounding (File/SHA 校验 + 变更自动标 Stale + 写前强重读)"]
    L3["防线 3: 结构化工作记忆 (4分区 Pinning + 抗压缩失真)"]
    L4["防线 4: 证据驱动汇报 (工具审计账本核验 + Verifier 白纸独立验收)"]
    L5["防线 5: 用户可观测与恢复 (健康度顶栏 + 记忆检查抽屉 + Clean/Fork 恢复)"]

    L1 --> L2 --> L3 --> L4 --> L5
```

### 4.1 防线一：跨会话零隐式串台（Zero Implicit Cross-Session Leakage）

- **全链路强制会话边界**：
  - `SwarmDB` 所有读取接口（`list_runs`, `list_cards`, `list_messages`, `list_turns`, `list_memory`）必须显式传入 `session_id`，从 DAL 层消除“按 `repo_path` 或最近更新模糊匹配”导致的串台隐患。
  - 每个 `SwarmSession` 拥有独立的工作记忆集合、独立的文件锚点表、独立的 `AgentRuntime` 内存状态与事件订阅频道（`session:{session_id}`）。
- **显式跨会话引用协议（Explicit Read-Only Reference）**：
  - 禁止模型主动“偷看”同项目其他会话的聊天记录。
  - 若用户需要让会话 B 参考会话 A 的结论（如会话 A 刚做完一份调研或架构审计），必须通过 UI 点击「引入其他会话结论」或指令显式绑定，写入 `session_references` 表：
    - 注入内容**只能是**会话 A 中已凝固的 `decision_snapshot` / `audit_report` / `contract` 静态摘要（`snapshot_md`），绝不注入会话 A 的中间闲聊流。
    - 注入 Prompt 带有明确边界标记与时效元数据：
      ```xml
      <external_session_reference id="ref-01" source_session="sess-a1b2" source_commit="7c9e21a" status="valid">
        [仅作只读参考，非本会话已执行操作；若与当前工作区实测不符，以当前工作区文件为准]
        ...摘要内容...
      </external_session_reference>
      ```
    - 当 `source_commit` 涉及的文件在当前会话或主分支发生变化时，`session_references.status` 自动标为 `stale`，提醒模型重新核验。

---

### 4.2 防线二：事实锚点与 Grounding（Fact Anchors & Stale Detection）

针对 LLM 最常见的「凭旧记忆修改文件」「引用不存在的路径/行号」问题，建立自动化的 **Anchor Lifecycle**：

1. **自动采集锚点（Auto-Anchoring in Tool Layer + Workspace 作用域隔离）**：
   - 在 `AgentRuntime` 的只读工具（`read_file`, `grep`/`search_files`, `list_dir`, `git_status`）执行返回成功时，工具包装层自动提取目标路径、读取行范围（`line_start`–`line_end`）、文件 `mtime`、`size`、内容 `sha256` 及当前工作区 `HEAD SHA`，**绑定当前执行目录对应的 `workspace_key`**（共享会话 Worktree 时为 `"session"`，卡片级独立子 Worktree 时为 `"card:<card_id>"`），幂等写入或刷新 `context_anchors`（状态置为 `fresh`）。
   - 通过 `(session_id, workspace_key, ...)` 复合唯一索引，彻底消除同会话多张卡片在不同子 Worktree 并行读取同一文件时相互覆盖或误判 `fresh` 的作用域漏洞。
2. **四类触发器实时检测陈旧（Stale Invalidation）**：
   - **外部文件系统监听**：桌面端对活跃项目目录（排除忽略目录）启用防抖 FS Watcher；一旦本地文件被用户编辑器或外部工具修改/删除，命中对应 `context_anchors` 立即标为 `stale` 或 `missing`。
   - **内部写操作与跨会话合并监听**：同会话某张卡片调用 `edit_file`/`write_file` 写入文件后，除该操作方自身外、同工作区其他已读取过该文件的锚点同步刷新或标 `stale`；跨会话 Merge Queue 推进 `base_branch` 后，触发全项目受影响文件的锚点失效。
   - **终端命令后置重扫（Post-`run_command` Anchor Rescan）**：每次 `run_command`（如代码生成、格式化、`sed`、迁移脚本）执行完毕后，Runtime 立即在该工作区执行轻量变更检测（Git 仓库通过 `git status --porcelain` 获取修改文件列表，非 Git 目录扫描当前工作区已有锚点的 `(mtime, size)`），对发生实际变更的文件锚点立即刷新或标为 `stale`。
   - **Pre-LLM Turn 轻量对账**：每次 Architect 或 Worker 发起新 LLM Turn 前，Runtime 对当前上下文引用的 `context_anchors` 做一次快速 `stat(mtime, size)` + 必要时 `sha256` 校验（毫秒级），确保进入模型视野前的状态 100% 真实。
3. **强制重读与路径存在性门禁（Hard Gates）**：
   - **Stale 上下文标记**：在 Prompt 组装阶段，所有 `stale` / `missing` 的锚点及其关联的 `pinned_fact` 自动附加醒目标记：
     `⚠️ [STALE_ANCHOR: core/db.py — 底层文件已在 13:42 变更，当前哈希与记忆不一致，严禁直接复用旧行号或旧内容，必须先调用 read_file 重读！]`
   - **Write-Before-Fresh-Read 护栏**：若卡片 Worker 试图对一个在当前 `workspace_key` 下存在 `stale` 锚点的文件直接调用 `edit_file`、`write_file` 或 `apply_patch`，`pre_tool_call` Hook 直接拦截并返回：`Blocked: Target file 'core/db.py' anchor is stale since last external/upstream change. Call read_file first to re-ground.`（对于明确新建的全新文件且无旧锚点记录，不阻断 `write_file`）。
   - **Contract Path Grounding 校验**：Architect 调用 `lock_contract` 时，Runtime 对每个卡片 `ownership` 中声明的**已有路径**（非明确新建文件目录）做真实存在性验证；若出现虚构路径（幻觉路径），直接报错打回给 Architect 修正，禁止带病建卡。

---

### 4.3 防线三：结构化工作记忆与抗压缩失真（Structured Working Memory）

长对话触发 Context Compaction（上下文压缩）是幻觉高发时刻。为消除「自由文本摘要把猜测写实、把旧决策复活」的问题，将记忆从对话文本中剥离为**四分区结构化表（`working_memory_items`）**：

| 记忆分区 (`category`) | 语义与来源 | 生命周期与防幻觉约束 | 是否参与 LLM 自由压缩 |
|---|---|---|---|
| **1. `pinned_fact`**<br>（置顶代码/环境事实） | 经过工具实测确认的客观事实（如「`core/db.py` 使用 SQLite WAL，`runs` 主键为 `TEXT`」） | **必须关联 `anchor_id` 或 `evidence_id`**；底层锚点一旦变 `stale`，该 Fact 自动降级为 `stale` 状态并提示重验 | **否（确定性原样置顶）** |
| **2. `decision`**<br>（已锁定设计决策） | 用户确认或 Architect 锁定的关键选型与接口契约 | 支持显式状态机 `active -> superseded`；当方案变更时，旧决策标 `superseded` 并指向 `superseded_by`，同时保留一行「已废止：禁止回退到 X」警告 | **否（确定性置顶）** |
| **3. `open_question`**<br>（未决问题/待证假设） | 尚未验证的假设、待用户确认的边界条件 | 强标注 `[UNVERIFIED]`；**严禁**压缩器将其改写为已定事实；直到关联任务验证或用户回答后才可标 `resolved` | **否（确定性置顶）** |
| **4. `evidence_ledger`**<br>（结构化证据台账） | 由系统从 `evidence_records` 自动生成的客观执行摘要（`card_id`、`commit_sha`、测试命令与 `exit_code`） | **只允许系统追加，禁止 LLM 自行编辑或伪造数值** | **否（按最近 Wave 确定性截断保留）** |

#### 确定性记忆采集与抗压缩重水合协议（Deterministic Capture & Compaction）
为杜绝「在上下文压缩阶段再调用 LLM 做二次总结时引入新幻觉」的风险，**`working_memory_items` 完全由显式工具与系统生命周期钩子确定性写入**：
- **显式采集入口**：
  1. `devswarm_pin_memory(category, title, content, anchor_id?, evidence_id?, supersedes_id?)`：由 Architect/用户显式调用沉淀 `pinned_fact` / `decision` / `open_question`（其中 `pinned_fact` 强制绑定有效的 `anchor_id` 或 `evidence_id`）；
  2. 系统生命周期钩子确定性采集：`lock_contract` 自动将锁定契约写入 `decision`；`card.done` / `verifier` 裁决自动将实测台账写入 `evidence_ledger`；`context_anchors` 变 `stale` 时自动联动降级关联的 `pinned_fact`。
- **零 LLM 二次改写的折叠协议**：当 `chat_turns` 累计 Token 超过模型上下文预算阈值（例如 70%）时：
  1. **不生成自由文本摘要，不启动二次 LLM 改写**：仅将较早的 `chat_turns` 标记 `is_compacted = 1`，按轮次生成机械索引目录（仅记录 `turn_id` 区间、用户指令标题、关联 `run_id`/`card_id`，供按需回溯检索），**严禁把折叠索引当成代码细节事实源**；
  2. **结构化记忆区确定性原样置顶**：每次 LLM 请求按固定顺序组装：
     - `[1] Role & Guardrails System Prompt`
     - `[2] Session Grounding Header`（当前项目、Worktree、Branch、HEAD SHA、健康度）
     - `[3] Structured Working Memory`（Active Decisions + Fresh/Stale Pinned Facts + Open Questions + Evidence Ledger）
     - `[4] Active Run/Card Snapshot & Board Diff`
     - `[5] Uncompacted Recent Chat Turns`（最近 N 轮原文）
  3. 通过「确定性写入 + 零 LLM 二次摘要」的双重保障，即使对话进行了 100 轮并折叠了 5 次，核心约束、文件事实与决策历史也不会出现漂移和编造。

---

### 4.4 防线四：总控与子角色间的证据驱动汇报

针对多智能体协作链条中的三个薄弱环节设计硬约束：

1. **结构化交卷契约与 Tool Ledger 交叉核验（防子角色虚报）**：
   - `AgentRuntime` 执行每次工具调用时，系统自动把 `tool_name`、`args`、`exit_code`、`duration_ms`、`output_sha256` 写入不可篡改的 `tool_execution_logs` 与 `evidence_records`，并返回唯一 `evidence_id`（如 `ev-88aabb11`）。
   - **强制结构化交卷工具（替代关键词正则猜测）**：所有开发卡片（`frontend` / `backend` / `docs`）与测试卡片（`verifier`）在结束前**必须**调用结构化工具 `devswarm_submit_card_result(card_id, status, summary, evidence_ids, files_changed)`，显式提交绑定的 `evidence_ids` 列表与实际变更文件清单。
   - **Orchestrator Evidence Gate 硬核验**：
     1. **ID 真实性校验**：`evidence_ids` 中的每一项必须真实存在于本 `card_id` + 当前 `attempt` 的 `evidence_records` 中，禁止编造 ID；
     2. **真实 Diff 校验**：对声明完成编码的写卡片，核对工作区真实 `git diff --name-only`（或非 Git 变更记录）与 `ownership` 白名单；
     3. **时序新鲜度校验（Modified-After-Test 拦截）**：对比该卡片最后一次写文件的时间戳与所引用测试类 `evidence_records.created_at`，必须存在发生在最后一次文件修改**之后**且 `exit_code == 0` 的验证记录；
     4. **`dod_commands` 覆盖率校验**：当 Run 或卡片配置了 `dod_commands`（如单测/typecheck/lint）时，核对所引用的 `evidence_records` 是否覆盖了全部必跑命令且全部 `exit_code == 0`；
     - 任一项不满足时，Gate 直接拒绝流转到 `review`/`done`，自动打标 `evidence_status = 'missing' | 'stale'` 并发出 `card.updated` / `[EVIDENCE_GAP]` 退回子智能体补交实测证据。

2. **Architect 防脑补护栏（Anti-Confabulation Coordinator Guard）**：
   - 在现有 [core/orchestrator.py](file:///E:/vscode/hermes-dev-swarm/core/orchestrator.py#L45-L78) 拦截总控直接写代码/执行 Shell（`_ARCHITECT_BLOCKED_EXEC_TOOLS`）和限制直读次数（`_ARCHITECT_READ_LIMIT = 3`）的基础上，新增两项输出约束：
     - **证据引用强制**：注入给 Architect 的 Wave 结算消息（`wake_msg`）不再只给一句笼统的 `done=2`，而是附带每个卡片的**结构化证据摘要行**（`card_id | commit_sha | files_changed | test_exit_code | verifier_verdict`）。
     - **禁止未证断言**：Architect 系统提示词明确要求：向用户汇报任何文件修改、测试结果或审计结论时，必须引用真实的 `card_id` / `evidence_id` / 文件路径；如果某个检查未在 `evidence_ledger` 中出现，必须如实说明「尚未验证」，严禁自行脑补「应该没问题」或编造通过数。

3. **Verifier 独立白纸验收（Clean-Slate Adversarial Verification）**：
   - 继承 [roles/registry.py](file:///E:/vscode/hermes-dev-swarm/roles/registry.py#L136-L150) 中 `verifier` 的 `stateless=True` 与对抗式审查定位：
   - **上下文刻意隔离**：启动 Verifier 时，**不传入**开发子智能体的中间聊天历史或自我辩解文案，只传入：
     1. 锁定的 `contract_md`；
     2. 该卡片的 `goal` 与 `ownership` 白名单；
     3. 当前 Worktree 分支相对于 `base_commit_sha` 的真实 `git diff --stat` / 分支引用；
     4. 项目配置的 `dod_commands`；
     5. `verifier` 私有技能（`verification-before-completion.md` + `dogfood-qa.md`）。
   - **独立检查清单**：Verifier 必须在对应 Worktree 独立核对：(a) 是否越界修改了 `ownership` 之外的文件；(b) 是否符合契约接口字段与错误码；(c) 亲手运行测试/构建/浏览器检查并产出新的 `evidence_records`，最终以客观 `VERDICT: APPROVE` 或 `VERDICT: REJECT: <concrete evidence>` 裁决。

---

### 4.5 防线五：面向用户的上下文可观测与恢复机制

防幻觉不能只靠后台黑盒，必须赋予用户在界面上的**完全知情权与干预权**（与 `03_desktop_ui_ux_design.md` 前端交互对齐）：

1. **顶部上下文健康条（Session Grounding Bar）**：
   - 固定在每个 `SwarmSession` 对话区顶部，实时展示：
     - **工作区绑定**：`Worktree` 路径简写（或 `只读主目录`）、当前分支名（如 `swarm/sess-9f8e`）、绑定 `HEAD SHA`（7 位短哈希）及相对 `base_branch` 的偏移（如 `↑2 commits / ↓1 behind main`）。
     - **上下文健康度徽章**：
       - 🟢 `Healthy`：所有锚点新鲜，工作区无意外冲突。
       - 🟡 `Stale (N files)`：底层有 N 个已读文件被外部或合并推进修改；悬停/点击展开具体过期文件列表，并提供「一键 Re-ground（重新校验锚点并同步差异给 Architect）」。
       - 🔴 `Conflict / Dirty`：合并冲突或主目录存在冲突修改，阻塞合入，点击直接定位冲突卡片/文件。
     - **压缩计数与 Token 水位**：如 `Ctx 42% · Compacted ×1`。

2. **上下文与记忆透视抽屉（Memory & Anchors Inspector）**：
   - 允许用户随时打开查看当前会话背后的 4 类真实记忆：`Pinned Facts`、`Decisions`、`Open Questions`、`Context Anchors`、`Evidence Ledger` 与 `External Refs`。
   - **人工纠偏能力**：如果用户发现模型记录了一条错误决策或过时事实，可直接点击「废止（Supersede）」「编辑置顶」或「标记重新验证」，从根本上切断错误记忆在后续几十轮中的滚雪球效应。

3. **一键干净启动与检查点 Fork（Recovery Primitives）**：
   - **一键新建干净会话（New Clean Session）**：在同项目下 1 秒新建 `SwarmSession`，0 继承任何聊天污染与旧记忆，默认绑定最新 `base_branch` `HEAD`（或复用当前会话分支前先清理）。
   - **从检查点 Fork（Fork from Checkpoint）**：用户可在历史任意一个 **Wave 结算点** 或 **指定 `chat_turn`** 点击「从此检查点 Fork 新会话」：
     - **继承项**：该检查点时刻之前生成的 `Pinned Facts`、`Active Decisions`、`Open Questions` 与（可选）当时对应的 Git Commit 快照（创建新的干净 Worktree 分支）。
     - **丢弃项**：该检查点之后的所有走偏对话、报错噪音、被驳回尝试。
     - **Fork 时强制重锚**：新会话创建瞬间，自动对继承的 `context_anchors` 按最新文件状态重算 `sha256`，把已变动的锚点立即标记为 `stale`，绝不把旧快照伪装成新鲜事实。

---

## 五、核心接口契约与事件流定义（供 `01` 与 `03` 对齐）

为保证后端引擎（`01`）、数据/防幻觉层（`02`）与桌面 UI（`03`）无缝对接，约定以下核心 API 与实时事件模型：

### 5.1 REST / RPC 核心端点补充（统一 `/api/v1` 前缀）

| 资源域 | 端点 | 说明 |
|---|---|---|
| **Auth Ticket** | `POST /api/v1/auth/ws-ticket` | 签发一次性短效 WebSocket 票据（解决浏览器 WS 无法带自定义认证 Header 问题） |
| **Projects** | `GET / POST / DELETE /api/v1/projects` | 添加本地文件夹、自动识别 `vcs_type`（`git`/`plain`）与默认基线分支 |
| **Sessions** | `GET / POST /api/v1/projects/{project_id}/sessions` | 列出项目下所有会话（含状态、分支、健康度、活跃数）；新建会话（指定 `workspace_mode`） |
| **Session Snapshot** | `GET /api/v1/sessions/{session_id}/snapshot` | 获取会话完整快照（Session + Active Run + Cards + BoardMessages + Grounding），用于断线超窗恢复校准 |
| **Session Fork** | `POST /api/v1/sessions/{session_id}/fork` | 参数 `{from_turn_id?, from_wave?, inherit_memory: bool, branch_strategy}`，返回新 `SwarmSession` |
| **Session Grounding** | `GET /api/v1/sessions/{session_id}/grounding` | 返回当前 `head_commit_sha`、与 `base_branch` 偏移、`stale` 锚点列表、健康度 |
| **Re-ground** | `POST /api/v1/sessions/{session_id}/reground` | 批量刷新 `context_anchors` 哈希并向 Architect 注入最新变更摘要 |
| **Working Memory** | `GET / POST / PATCH /api/v1/sessions/{session_id}/memory` | 查看/置顶/废止 `pinned_fact` / `decision` / `open_question` |
| **Cross-Session Ref** | `POST /api/v1/sessions/{session_id}/references` | 从同项目其他会话显式引入只读摘要快照（`session_references`） |
| **Merge Queue** | `GET /api/v1/projects/{project_id}/merges`<br>`POST /api/v1/sessions/{session_id}/merge-to-base` | 查看项目级串行合并队列；触发将已完成会话合入 `base_branch`（含 retry/abort） |
| **Evidence & Tool Logs** | `GET /api/v1/sessions/{session_id}/evidence`<br>`GET /api/v1/runs/{run_id}/cards/{card_id}/tool-logs` | 查询卡片真实工具审计日志与实测证据台账（支撑 `ToolLogsDrawer`） |

### 5.2 实时 WebSocket 事件（统一信封与断线恢复规范）

所有实时推送事件统一使用标准信封：`{ seq, ts, project_id, session_id, run_id?, card_id?, actor, type, payload }`（由 `actor` 区分 `architect` / 子角色 / `system`，前端按 `session_id` 路由更新）：
- 流式推理：`llm.delta`、`llm.done`（高频 `llm.delta` 仅进入内存环形缓冲，不落盘且不计入持久 `seq`；断线重连若超出内存缓冲窗口，客户端通过 `GET /api/v1/sessions/{session_id}/snapshot` 全量校准）
- 会话与工作区：`session.created`、`session.updated`、`session.forked`、`session.archived`、`git.status.changed`
- 上下文防幻觉：`context.health.updated`、`context.stale.detected`、`context.grounded`、`memory.updated`
- 编排与协作：`run.updated`、`wave.updated`、`card.updated`、`board.message.created`、`tool.started`、`tool.completed`、`merge.updated`

---

## 六、关键工程风险与决策摘要

1. **性能与 Token 成本控制**：
   - **增量按需锚定**：只对模型实际读取或修改的文件建立 `context_anchors`，不对整个仓库做全量哈希扫描；Pre-LLM 校验优先比对 `(mtime, size)`，仅变化时才算 `sha256`。
   - **结构化记忆精简上限**：`Pinned Facts` 与 `Active Decisions` 设单会话推荐软上限（如 ≤ 40 条 / ≤ 4,000 tokens），超限时提示用户归档已完成模块记忆，防止 Pinning 区无限膨胀挤占工作窗口。
2. **Windows 稳定性**：
   - Worktree 统一置于短路径 `%LOCALAPPDATA%\DevSwarmDesktop\wt\<proj_8hex>\<sess_8hex>`（支持 `DEV_SWARM_HOME`），每条 Git 命令附带 `-c core.longpaths=true`，消除 `MAX_PATH` 报错且不污染全局配置。
   - 优先通过 `VIRTUAL_ENV` / `NODE_PATH` 只读注入复用依赖；若使用 Junction 兜底，清理前必先识别并用 `os.rmdir()` 剥离再执行删除，结合 `cleanup_worktree_processes()` 终止 PID 树，防止 Windows 占用锁或误删主仓依赖。
3. **默认推荐配置（建议由用户最终确认）**：
   - 同项目写会话默认启用 `isolated_worktree`（Git 仓库）与 `direct_workspace + 排他写锁 + 自动快照`（非 Git 目录）。
   - `Verifier` 强制启用**白纸独立验收模式** + **Evidence Gate 实测核验**（不放松为仅凭开发自述通过）。
   - 跨会话默认**严格零隐式共享**，仅支持用户显式触发只读快照引入。
