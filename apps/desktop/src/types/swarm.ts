/**
 * 前后端共享类型（P0-06）。
 *
 * 权威定义：`backend/koven/schemas.py`（Pydantic v2，分层 0）。
 * 本文件是 TS 镜像，由 `scripts/check_schema_sync.py` 门禁校验：
 * 枚举集合、模型字段名/可选性、ACTIVITY_KIND_BY_TOOL 工具映射必须逐项一致。
 * 字段名保持 snake_case，禁止用宽泛类型代替联合事件类型。
 */

export const ACTIVITY_KINDS = [
  'reading',
  'writing',
  'running_cmd',
  'searching',
  'thinking',
  'blocked',
  'idle',
  'done',
] as const
export type ActivityKind = (typeof ACTIVITY_KINDS)[number]

export const BOARD_MESSAGE_KINDS = [
  'handoff',
  'question',
  'answer',
  'block',
  'unblock',
  'review_request',
  'review_result',
  'decision',
  'progress',
  'note',
] as const
export type BoardMessageKind = (typeof BOARD_MESSAGE_KINDS)[number]

export const WS_EVENT_TYPES = [
  'llm.delta',
  'llm.done',
  'llm.fallback.used',
  'session.created',
  'session.updated',
  'session.forked',
  'session.archived',
  'git.status.changed',
  'context.health.updated',
  'context.stale.detected',
  'context.grounded',
  'memory.updated',
  'run.updated',
  'wave.updated',
  'card.updated',
  'board.message.created',
  'board.thread.updated',
  'board.question.overdue',
  'tool.started',
  'tool.completed',
  'merge.updated',
  'evolution.proposal.ready',
  'evolution.proposal.applied',
  'evolution.proposal.rolled_back',
  'sync.snapshot_required',
  'approval.requested',
  'approval.decided',
] as const
export type WsEventType = (typeof WS_EVENT_TYPES)[number]

export const CARD_STATUSES = [
  'contract',
  'developing',
  'review',
  'done',
  'blocked',
  'interrupted',
] as const
export type CardStatus = (typeof CARD_STATUSES)[number]

export const ROLE_IDS = [
  'architect',
  'researcher',
  'frontend',
  'backend',
  'security',
  'docs',
  'verifier',
] as const
export type RoleId = (typeof ROLE_IDS)[number]

export const WORKSPACE_MODES = [
  'readonly_head',
  'isolated_worktree',
  'direct_workspace',
  'mirror_sandbox',
] as const
export type WorkspaceMode = (typeof WORKSPACE_MODES)[number]

export const RUN_MODES = ['audit', 'collab', 'goal', 'batch'] as const
export type RunMode = (typeof RUN_MODES)[number]

/** 10 个原子工具 + llm.delta 的唯一活动语义映射；前端不得自行推断。 */
export const ACTIVITY_KIND_BY_TOOL: Record<string, ActivityKind> = {
  read_file: 'reading',
  list_dir: 'reading',
  git_inspect: 'reading',
  write_file: 'writing',
  edit_file: 'writing',
  delete_file: 'writing',
  run_command: 'running_cmd',
  search_code: 'searching',
  web_search: 'searching',
  // 注册表只认 web_extract；web_fetch 是历史入参别名，见 TOOL_NAME_ALIASES。
  web_extract: 'searching',
  'llm.delta': 'thinking',
}

/**
 * 历史工具名 → 当前注册名（只服务渲染层，不用于新工具声明）。
 *
 * `web_fetch` 已从后端注册表下线，但旧会话的 `tool_calls_json` / tool log 仍会
 * 带旧名；渲染前先归一到 `web_extract`，历史消息才不会掉成「其他工具」。
 */
export const TOOL_NAME_ALIASES: Readonly<Record<string, string>> = {
  web_fetch: 'web_extract',
}

/** 把历史工具名折叠成当前注册名；没有别名就原样返回。 */
export function canonicalToolName(name: string): string {
  return TOOL_NAME_ALIASES[name] ?? name
}

export interface Project {
  id: string
  name: string
  root_path: string
  vcs_type?: string
  default_base_branch?: string
  default_dod_commands_json?: string[]
  agents_md_sha256?: string
  icon?: string
  color?: string
  created_at: number
  updated_at: number
}

/** P2-03：`GET /api/v1/projects/{id}/git-status` 的实时探测结果。 */
export interface ProjectGitStatus {
  project_id: string
  name: string
  root_path: string
  vcs_type: string
  current_branch: string
  default_base_branch: string
  is_dirty: boolean
  head_sha: string
  unborn_head: boolean
  agents_md_sha256: string
  registered_vcs_type: string
  registered_agents_md_sha256: string
}

/** P2-03：`DELETE /api/v1/projects/{id}` 结果——只移除记录，磁盘源码保留。 */
export interface ProjectDeleteResult {
  id: string
  name: string
  root_path: string
  deleted: boolean
  source_preserved: boolean
}

/** REST 错误 `detail`（400 PATH_NOT_FOUND/PERMISSION_DENIED、409 PROJECT_EXISTS 等）。 */
export interface ApiErrorDetail {
  code: string
  message: string
  hint: string
  path?: string
}

export interface SessionCardStats {
  done: number
  total: number
}

export interface SwarmSession {
  id: string
  project_id: string
  title: string
  status?: string
  /** 会话运行模式：`chat` 普通对话（默认）/ `collab` 多智能体协作（迁移 v10）。 */
  agent_mode?: 'chat' | 'collab'
  /** 会话工作区路径（迁移 v10，默认 `<home>/workspaces/<session_id>`）。 */
  workspace_path?: string
  /** 会话级模型选择（迁移 v14）：空 provider = 未选；空 model = 供应商默认模型。 */
  provider_id?: string
  model?: string
  workspace_mode?: WorkspaceMode
  worktree_path?: string
  session_branch?: string
  base_branch?: string
  base_commit_sha?: string
  head_commit_sha?: string
  grounding_status?: string
  stale_anchor_count?: number
  parent_session_id?: string
  forked_from_turn_id?: string
  forked_from_wave?: number | null
  compaction_count?: number
  archived_at?: number | null
  created_at: number
  updated_at: number
  /** B-A3：会话卡任务进度（snapshot / 会话列表实时聚合）；缺省 = 未知，不显示。 */
  cards?: SessionCardStats | null
}

export interface Run {
  id: string
  project_id: string
  session_id: string
  title: string
  goal: string
  mode?: RunMode
  phase?: string
  repo_path?: string
  base_branch?: string
  base_commit_sha?: string
  controller_session_key?: string
  controller_session_id?: string
  contract_md?: string
  dod_commands_json?: string[]
  plan_approved?: number
  current_wave?: number
  max_concurrent_workers?: number
  max_card_rejections?: number
  max_run_cost_usd?: number
  estimated_cost_usd?: number
  /** v8 收口摘要（`runs.summary_json` 拍平；未收口的 Run 三项为空，不渲染）。 */
  summary?: string
  files?: string[]
  error_code?: string
  created_at: number
  updated_at: number
}

export interface Wave {
  run_id: string
  wave: number
  status?: string
  advance_claimed?: number
  created_at: number
  updated_at: number
}

export interface Card {
  id: string
  session_id: string
  run_id: string
  wave?: number
  role: RoleId
  stage?: string
  ui_mode?: string
  title: string
  goal: string
  ownership_json?: string[]
  depends_on_json?: string[]
  status?: CardStatus
  attempt?: number
  rejections?: number
  last_rejection_reason?: string
  blocked_reason?: string
  human_reply?: string
  subagent_id?: string
  verifier_subagent_id?: string
  child_session_id?: string
  correlation_id?: string
  worktree_path?: string
  worktree_branch?: string
  base_commit_sha?: string
  head_commit_sha?: string
  evidence_status?: string
  handle_json?: Record<string, unknown>
  summary?: string
  last_activity_at: number
  created_at: number
  updated_at: number
}

/**
 * `card_rejections` 事件（B-A4）：快照 `rejections[]` 的 TS 镜像。
 * `reason` / `by` 后端有默认空串，故可选；`at` 是 Unix 秒。
 */
export interface CardRejection {
  card_id: string
  reason?: string
  at: number
  by?: string
}

/**
 * `chat_turns.segments_json` 的有序片段：正文与工具调用按模型真实输出顺序交错。
 * 旧行 / 旧调用该列为空串，读边界解析为空数组后回退「一轮一组」的旧渲染。
 */
export type ChatTurnSegment =
  | { kind: 'text'; text: string }
  | { kind: 'tool'; name: string; call_id?: string }

/**
 * ``snapshot.messages`` 单条：后端 `SnapshotMessageOut` 契约的 TS 镜像。
 *
 * 最小契约 `id` / `role` / `content` / `created_at` 由后端保证；前端直接渲染，
 * **不做 author→role / body→content 改名**。`*_json` 字段是同一行的渲染载荷。
 */
export interface ChatTurn {
  id: string
  role: string
  content: string
  created_at: number
  session_id: string
  run_id?: string
  seq: number
  attachments_json?: Array<Record<string, unknown>>
  tool_calls_json?: Array<Record<string, unknown>>
  /** v11 有序片段；空数组/缺失 = 旧数据，渲染层回退旧格式。 */
  segments_json?: ChatTurnSegment[] | string
  token_count?: number
  is_compacted?: number
  compacted_group_id?: string
  /** 折叠摘要（可选）：空/缺失表示没有可展开内容，分隔行只显示轮数。 */
  compacted_summary?: string
}

/**
 * 读边界追加在 `ChatTurn` 上的有序片段别名（DB 直出时叫 `segments`）。
 * 缺失/空串表示旧行；后端契约里对应字段名固定为 `segments_json`。
 */
export interface ChatTurnSegments {
  segments_json?: ChatTurnSegment[] | string
  /** DB 层 `segments` 别名（`list_turns` 解析后的数组）。 */
  segments?: ChatTurnSegment[]
}

export type SegmentedChatTurn = ChatTurn & ChatTurnSegments

export interface BoardMessage {
  seq: number
  session_id: string
  run_id?: string
  card_id?: string
  thread_id?: string
  author: string
  to_roles?: string[]
  kind?: BoardMessageKind
  reply_to_seq?: number | null
  body: string
  attachments_json?: Array<Record<string, unknown>>
  evidence_refs_json?: string[]
  meta_json?: Record<string, unknown>
  created_at: number
}

export interface ContextAnchor {
  id: string
  project_id: string
  session_id: string
  run_id?: string
  workspace_key?: string
  anchor_type: string
  target_path: string
  symbol_name?: string
  line_start?: number
  line_end?: number
  repo_commit_sha?: string
  content_sha256?: string
  file_mtime?: number
  file_size?: number
  status?: string
  stale_reason?: string
  last_verified_at: number
  created_at: number
}

export interface WorkingMemoryItem {
  id: string
  project_id: string
  session_id: string
  run_id?: string
  category: string
  title: string
  content: string
  status?: string
  anchor_id?: string
  evidence_id?: string
  source_role?: string
  source_turn_id?: string
  superseded_by?: string
  pinned_by_user?: number
  created_at: number
  updated_at: number
}

export interface EvidenceRecord {
  id: string
  session_id: string
  run_id: string
  card_id: string
  attempt?: number
  actor_role: string
  kind: string
  command?: string
  cwd?: string
  exit_code?: number | null
  output_excerpt?: string
  output_sha256?: string
  files_touched_json?: string[]
  commit_sha?: string
  created_at: number
}

export interface ToolExecutionLog {
  id: number
  session_id: string
  run_id?: string
  card_id?: string
  subagent_id?: string
  actor_role: string
  tool_name: string
  args_json?: Record<string, unknown>
  result_summary?: string
  status?: string
  duration_ms?: number
  created_at: number
}

export interface SessionReference {
  id: string
  project_id: string
  target_session_id: string
  source_session_id: string
  source_run_id?: string
  ref_type: string
  title: string
  snapshot_md: string
  source_commit_sha?: string
  status?: string
  created_at: number
}

export interface MergeQueueItem {
  id: number
  project_id: string
  session_id: string
  run_id: string
  card_id?: string
  merge_level?: string
  branch: string
  target_branch?: string
  base_commit_sha?: string
  head_commit_sha?: string
  merged_commit_sha?: string
  status?: string
  detail?: string
  created_at: number
  updated_at: number
}

export interface RoleProfile {
  role_id: RoleId
  title?: string
  accent?: string
  silhouette?: string
  tools?: string[]
  skills?: string[]
  provider_id?: string
  model?: string
  reasoning_effort?: string
  max_concurrent?: number
  timeout_seconds?: number
  max_turns?: number
  skill_budget_chars?: number
  tool_overrides?: Record<string, boolean>
  mcp_server_ids?: string[]
  custom_instructions?: string
  max_context_chars?: number
}

export interface TeamPreset {
  id: string
  name: string
  description?: string
  role_profiles?: Record<string, RoleProfile>
  builtin?: boolean
  is_default?: boolean
}

export interface EvolutionProposal {
  id: string
  version?: number
  status?: string
  title: string
  summary?: string
  target_path: string
  base_sha256: string
  unified_diff: string
  risk_note?: string
  source_signal_ids?: number[]
  created_at: number
  applied_at?: number | null
  rolled_back_at?: number | null
}

export interface ProjectFileTreeNode {
  name: string
  path: string
  kind: 'file' | 'dir'
  size?: number | null
  children?: ProjectFileTreeNode[]
}

export interface ProjectFileContent {
  project_id: string
  path: string
  content: string
  size: number
  truncated?: boolean
  binary?: boolean
}

export interface DiffComment {
  id: string
  session_id: string
  file_path: string
  line_number: number
  author?: string
  body: string
  created_at: number
}

export interface RoleUsageSummary {
  role: string
  requests: number
  prompt_tokens?: number | null
  completion_tokens?: number | null
  cached_tokens?: number | null
  total_tokens?: number | null
}

/** 统一 WS 信封；run_id / card_id 可缺省或显式 null。 */
export interface WsEventEnvelope {
  seq: number
  ts: number
  project_id: string
  session_id: string
  run_id?: string | null
  card_id?: string | null
  actor: string
  type: WsEventType
  payload: Record<string, unknown>
}
