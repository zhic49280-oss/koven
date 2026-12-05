/**
 * 右栏团队协作面板 store（P4-05）。
 *
 * 边界（03 §4.3）：
 * - 只读缓存：`hydrateSnapshot()` 从 `GET /sessions/{id}/snapshot` 派生卡/波次/成本；
 * - 实时旁路：`ingestEvent()` 消费 WS `tool.started` / `tool.completed`（兼容
 *   `tool.result`）/ `board.message.created`（兼容 `message.created`）/ `merge.updated` /
 *   `context.stale.detected` / `card.updated` / `run.updated`；
 * - 所有动作流文案由真实事件字段生成，不写死演示文案；缺字段时显式降级，
 *   绝不用 `String(object)` 生成 `[object Object]`；
 * - 抽屉状态与会话绑定：`hydrateSnapshot` / `setSession` 改变会话时整体复位
 *   `selectedCardId` / `logsOpen` / `roleFilter`，杜绝跨会话残留。
 */

import { useRef, useSyncExternalStore } from 'react'
import type { ActivityKind, Card, CardStatus, RoleId, Run } from '@/types/swarm'
import { ACTIVITY_KINDS, ACTIVITY_KIND_BY_TOOL, CARD_STATUSES, ROLE_IDS, canonicalToolName } from '@/types/swarm'
import type { MessageKey } from '@/i18n/types'
import type { MemberState, SessionSnapshot, SnapshotRun, SnapshotWave } from '@/api/client'

export type TeamTab = 'overview' | 'board' | 'members'
export type BoardColumn = 'todo' | 'doing' | 'review' | 'done' | 'blocked'
export type BoardView = 'cards' | 'feed'
export type DrawerTab = 'comments' | 'run'
export type LogsFilter = 'all' | 'error' | 'role'

export const TEAM_TABS: readonly TeamTab[] = ['overview', 'board', 'members']

export const BOARD_COLUMN_ORDER: readonly BoardColumn[] = [
  'todo',
  'doing',
  'review',
  'done',
  'blocked',
]

const ROLE_SET = new Set<string>(ROLE_IDS)
const ACTIVITY_SET = new Set<string>(ACTIVITY_KINDS)
const CARD_STATUS_SET = new Set<string>(CARD_STATUSES)

export function isRoleId(value: string): value is RoleId {
  return ROLE_SET.has(value)
}

export function isActivityKind(value: string): value is ActivityKind {
  return ACTIVITY_SET.has(value)
}

export function isCardStatus(value: string): value is CardStatus {
  return CARD_STATUS_SET.has(value)
}

export interface TeamAttachment {
  id: string
  name: string
  /** 仅本地预览 URL；不上传、不写库。 */
  url: string
}

export interface TeamComment {
  id: string
  author: string
  body: string
  attachments: TeamAttachment[]
  at: number
  /** `steer` 表示尚未接通运行器；`local` 表示仅本地时间线。 */
  delivery: 'queued' | 'local'
}

export interface TeamCardView {
  id: string
  title: string
  role: RoleId
  wave: number
  status: CardStatus
  column: BoardColumn
  summary: string
  evidenceCount: number
  attempts: number
  rejections: number
  ownership: string[]
  worktreeBranch: string | null
  worktreePath: string | null
  baseCommit: string | null
  headCommit: string | null
  evidenceStatus: string
  blockedReason: string | null
  lastRejectionReason: string | null
  updatedAt: number
}

export type ActivityKindTag =
  | 'tool-start'
  | 'tool-result'
  | 'message'
  | 'merge'
  | 'stale'
  | 'steer'
  | 'card'
  | 'run'
  | 'wave'

export interface LiveActivity {
  id: string
  seq: number
  ts: number
  tag: ActivityKindTag
  actor: string
  role: RoleId | null
  tool: string | null
  cardId: string | null
  /** 一行原子动作句，例如「researcher 读了 core/db.py」。 */
  summary: string
  /** 去掉成员名后的动作短语（渲染实时动态行用）；缺省时由 `actionFromSummary` 推导。 */
  action?: string
  /** 事件里直接带上来的任务卡标题；没有则渲染层按 `cardId` 从卡片快照解析。 */
  cardTitle?: string | null
  /** 有 i18n 文案时优先用它（store 不写死中文）；`actionVars` 为插值参数。 */
  actionKey?: MessageKey
  actionVars?: Record<string, string | number>
  /** 卡片状态变化的 from/to；渲染层翻成 `task.*` 文案后填入 `actionVars`。 */
  fromStatus?: CardStatus
  toStatus?: CardStatus
  /** 运行阶段 id；渲染层按 `runPhaseKey` 翻译，未知则原样显示。 */
  runPhase?: string
  detail: string | null
  durationMs: number | null
  ok: boolean
}

export type ToolLogStatus = 'running' | 'ok' | 'error' | 'blocked'

export interface ToolLogView {
  id: string
  seq: number
  ts: number
  tool: string
  actor: string
  role: RoleId | null
  cardId: string | null
  status: ToolLogStatus
  target: string | null
  activityKind: ActivityKind
  durationMs: number | null
  /** 原始参数（结构化对象，渲染时 JSON 格式化，绝不 String()）。 */
  args: Record<string, unknown> | null
  resultSummary: string | null
  errorCode: string | null
  startedAt: number
}

export interface TeamMemberView {
  role: RoleId
  activity: ActivityKind
  /** 已本地化的动作句由渲染层翻译 `actionKey`；`action` 只放后端真实文本。 */
  action: string
  /** 没有真实动作时的 i18n 文案（例如 `activity.idle`），store 不写死中文。 */
  actionKey?: MessageKey
  cardId: string | null
  cardCount: number
  doneCount: number
  lastMessageSeq: number | null
  /** 后端 `members[].presence`；旧后端缺字段时按 `online` 降级。 */
  presence: 'online' | 'offline'
  /** 后端 `members[].last_active_at`（epoch 秒）；没有真实记录时为 null，不补 0。 */
  lastActiveAt: number | null
}

export interface MergeQueueView {
  id: number
  branch: string
  targetBranch: string
  status: string
  detail: string
  conflictFiles: string[]
}

export interface TeamRunView {
  id: string
  title: string
  phase: string
  currentWave: number | null
  status: string
  costUsd: number
  budgetUsd: number | null
}

export interface TeamState {
  sessionId: string | null
  loading: boolean
  error: string | null
  connection: 'idle' | 'connecting' | 'open' | 'reconnecting' | 'closed'
  tab: TeamTab
  boardView: BoardView
  roleFilter: RoleId | 'all'
  focusedRole: RoleId | null
  cards: TeamCardView[]
  activities: LiveActivity[]
  toolLogs: ToolLogView[]
  members: TeamMemberView[]
  /** 最近一次快照的成员状态；WS 事件触发重算时沿用，避免 presence 被冲掉。 */
  memberStates: MemberState[]
  mergeQueue: MergeQueueView[]
  run: TeamRunView | null
  selectedCardId: string | null
  cardDrawerTab: DrawerTab
  logsOpen: boolean
  logsFilter: LogsFilter
  logsRole: RoleId | null
  comments: Record<string, TeamComment[]>
  signals: Partial<Record<RoleId, MemberSignal>>
  /** 最近一次本地 steer 的诚实反馈（未接通后端时明确说明）。 */
  steerNotice: string | null
  /** 事件序号游标，供重连 since_seq 与去重使用。 */
  lastSeq: number
}

interface MemberSignal {
  activity: ActivityKind
  action: string
  cardId: string | null
  at: number
}

/** 渲染层最小入站事件；`WsEventEnvelope` 可直接传入。 */
export interface TeamInboundEvent {
  seq?: number
  ts?: number
  project_id?: string
  session_id?: string
  run_id?: string | null
  card_id?: string | null
  actor: string
  /** 允许别名 `tool.result` / `message.created`，内部归一到后端规范名。 */
  type: string
  payload: Record<string, unknown>
}

const MAX_ACTIVITIES = 200
const MAX_TOOL_LOGS = 300
const EMPTY_COMMENTS: Record<string, TeamComment[]> = {}

function createInitialState(): TeamState {
  return {
    sessionId: null,
    loading: false,
    error: null,
    connection: 'idle',
    tab: 'overview',
    boardView: 'cards',
    roleFilter: 'all',
    focusedRole: null,
    cards: [],
    activities: [],
    toolLogs: [],
    members: deriveMembers([], {}),
    memberStates: [],
    mergeQueue: [],
    run: null,
    selectedCardId: null,
    cardDrawerTab: 'comments',
    logsOpen: false,
    logsFilter: 'all',
    logsRole: null,
    comments: EMPTY_COMMENTS,
    signals: {},
    steerNotice: null,
    lastSeq: 0,
  }
}

/* ----------------------------- 纯格式化工具 ----------------------------- */

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function stringValue(value: unknown): string | null {
  if (typeof value === 'string') {
    const trimmed = value.trim()
    return trimmed.length > 0 ? trimmed : null
  }
  if (typeof value === 'number' || typeof value === 'boolean') {
    return String(value)
  }
  if (Array.isArray(value)) {
    const parts = value.map((item) => stringValue(item)).filter((item): item is string => item !== null)
    return parts.length > 0 ? parts.join(' ') : null
  }
  return null
}

function numberValue(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function stringArray(value: unknown): string[] {
  if (!Array.isArray(value)) {
    return []
  }
  return value.map((item) => stringValue(item)).filter((item): item is string => item !== null)
}

/**
 * 安全的单行预览：对象一律 JSON 序列化，永不返回 `[object Object]`。
 */
export function safePreview(value: unknown, maxLength = 160): string {
  if (value === null || value === undefined) {
    return ''
  }
  let text: string
  if (typeof value === 'string') {
    text = value
  } else if (typeof value === 'number' || typeof value === 'boolean' || typeof value === 'bigint') {
    text = String(value)
  } else {
    try {
      text = JSON.stringify(value)
    } catch {
      text = '{…}'
    }
    if (text === undefined) {
      text = String(value)
    }
  }
  const oneLine = text.replace(/\s+/g, ' ').trim()
  return oneLine.length > maxLength ? `${oneLine.slice(0, maxLength - 1)}…` : oneLine
}

/** 供 `<pre>` 展开的结构化参数；循环引用时降级为可读文本而不是抛错。 */
export function formatJsonDetail(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2) ?? 'null'
  } catch {
    return safePreview(value, 4000)
  }
}

export function formatDuration(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms) || ms < 0) {
    return ''
  }
  if (ms < 1000) {
    return `${Math.round(ms)}ms`
  }
  const seconds = ms / 1000
  if (seconds < 60) {
    return `${seconds.toFixed(1)}s`
  }
  const minutes = Math.floor(seconds / 60)
  const rest = Math.round(seconds % 60)
  return `${minutes}m ${rest}s`
}

/** 原子动作句里的耗时：800ms → 0.8s，61ms → 61ms；10s 以上复用时钟格式。 */
export function formatActionDuration(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms) || ms < 0) {
    return ''
  }
  if (ms < 100) {
    return `${String(Math.round(ms))}ms`
  }
  if (ms < 10_000) {
    return `${(ms / 1000).toFixed(1)}s`
  }
  return formatDuration(ms)
}

/** 面板顶部时长样式：「（0.8s）」；无耗时返回空串。 */
export function durationSuffix(ms: number | null): string {
  const formatted = formatActionDuration(ms)
  return formatted.length > 0 ? `（${formatted}）` : ''
}

export function formatUsd(value: number): string {
  return `$${value.toFixed(2)}`
}

export function formatClock(ts: number): string {
  const date = new Date(ts > 10_000_000_000 ? ts : ts * 1000)
  const hh = String(date.getHours()).padStart(2, '0')
  const mm = String(date.getMinutes()).padStart(2, '0')
  const ss = String(date.getSeconds()).padStart(2, '0')
  return `${hh}:${mm}:${ss}`
}

/* ----------------------------- 实时动态行 ----------------------------- */

/** 右栏「实时动态」最多展示 20 条；store 内仍保留更长的历史供抽屉使用。 */
export const LIVE_FEED_LIMIT = 20

/** 取最新 N 条动作流（store 已按最新在前排序，这里只截断，不重排）。 */
export function liveFeedActivities(
  activities: readonly LiveActivity[],
  limit = LIVE_FEED_LIMIT
): LiveActivity[] {
  return activities.slice(0, Math.max(0, limit))
}

/**
 * 从原子句里去掉成员名前缀，得到「动作」短语。
 * 句子里本来就没有成员名（system 合并/变更提示）时原样返回，绝不裁剪内容。
 */
export function actionFromSummary(summary: string, actor: string): string {
  const trimmed = summary.trim()
  if (actor.length === 0 || !trimmed.startsWith(actor)) {
    return trimmed
  }
  const rest = trimmed.slice(actor.length).trim()
  return rest.length > 0 ? rest : trimmed
}

/** 任务卡标题：优先用事件自带标题，其次按 cardId 从快照解析；都没有返回 null。 */
export function resolveActivityCardTitle(
  activity: Pick<LiveActivity, 'cardId' | 'cardTitle'>,
  cards: readonly TeamCardView[]
): string | null {
  if (activity.cardTitle !== undefined && activity.cardTitle !== null && activity.cardTitle.length > 0) {
    return activity.cardTitle
  }
  if (activity.cardId === null) {
    return null
  }
  return cards.find((card) => card.id === activity.cardId)?.title ?? null
}

const CARD_STATUS_KEYS: Record<CardStatus, MessageKey> = {
  contract: 'task.todo',
  developing: 'task.doing',
  review: 'task.review',
  done: 'task.done',
  blocked: 'task.blocked',
  interrupted: 'activity.cardStatus.interrupted',
}

/** 运行阶段 label key；未知阶段一律原样显示 phase id，不猜。 */
const RUN_PHASE_KEYS: Record<string, MessageKey> = {
  planning: 'activity.phase.planning',
  contract_locked: 'activity.phase.contract_locked',
  running: 'activity.phase.running',
  paused: 'activity.phase.paused',
  completed: 'activity.phase.completed',
  cancelled: 'activity.phase.cancelled',
  interrupted: 'activity.phase.interrupted',
  verifying: 'activity.phase.verifying',
}

export function cardStatusKey(status: CardStatus): MessageKey {
  return CARD_STATUS_KEYS[status]
}

/** 运行阶段 → i18n key；未知阶段返回 null（渲染层显示原始 id）。 */
export function runPhaseKey(phase: string): MessageKey | null {
  return RUN_PHASE_KEYS[phase] ?? null
}

/* ----------------------------- 卡片映射 ----------------------------- */

export function boardColumnFor(status: CardStatus | undefined): BoardColumn {
  switch (status) {
    case 'done':
      return 'done'
    case 'review':
      return 'review'
    case 'blocked':
    case 'interrupted':
      return 'blocked'
    case 'developing':
      return 'doing'
    case 'contract':
    default:
      return 'todo'
  }
}

function evidenceCountOf(handle: Record<string, unknown> | undefined): number {
  if (handle === undefined) {
    return 0
  }
  const direct = numberValue(handle.evidence_count)
  if (direct !== null) {
    return Math.max(0, Math.round(direct))
  }
  for (const key of ['evidence_ids', 'evidence', 'evidence_records']) {
    const value = handle[key]
    if (Array.isArray(value)) {
      return value.length
    }
  }
  return 0
}

function cardToView(card: Card): TeamCardView {
  const status = card.status ?? 'contract'
  return {
    id: card.id,
    title: card.title,
    role: card.role,
    wave: card.wave ?? 0,
    status,
    column: boardColumnFor(status),
    summary: card.summary ?? card.goal ?? '',
    evidenceCount: Number((card as unknown as Record<string, unknown>).evidence_count ?? 0) || evidenceCountOf(card.handle_json),
    attempts: card.attempt ?? 0,
    rejections: card.rejections ?? 0,
    ownership: card.ownership_json ?? [],
    worktreeBranch: card.worktree_branch ?? null,
    worktreePath: card.worktree_path ?? null,
    baseCommit: card.base_commit_sha ?? null,
    headCommit: card.head_commit_sha ?? null,
    evidenceStatus: card.evidence_status ?? 'unknown',
    blockedReason: card.blocked_reason ?? null,
    lastRejectionReason: card.last_rejection_reason ?? null,
    updatedAt: card.updated_at,
  }
}

/* ----------------------------- 成员派生 ----------------------------- */

function activityFromCards(cards: TeamCardView[]): { activity: ActivityKind; card: TeamCardView | null } {
  if (cards.length === 0) {
    return { activity: 'idle', card: null }
  }
  const blocked = cards.find((card) => card.column === 'blocked')
  if (blocked !== undefined) {
    return { activity: 'blocked', card: blocked }
  }
  const doing = cards.find((card) => card.column === 'doing')
  if (doing !== undefined) {
    return { activity: doing.status === 'contract' ? 'thinking' : 'writing', card: doing }
  }
  const review = cards.find((card) => card.column === 'review')
  if (review !== undefined) {
    return { activity: 'reading', card: review }
  }
  const todo = cards.find((card) => card.column === 'todo')
  if (todo !== undefined) {
    return { activity: 'thinking', card: todo }
  }
  const done = cards[0]
  return { activity: 'done', card: done ?? null }
}

export function deriveMembers(
  cards: TeamCardView[],
  signals: Partial<Record<RoleId, MemberSignal>>,
  memberStates: readonly MemberState[] = []
): TeamMemberView[] {
  // 只认合法 role + 合法 presence；其余脏数据忽略，落入 online 降级。
  const states = new Map<RoleId, MemberState>()
  for (const state of memberStates) {
    if (isRoleId(state.role) && (state.presence === 'online' || state.presence === 'offline')) {
      states.set(state.role, state)
    }
  }
  return ROLE_IDS.map((role) => {
    const roleCards = cards.filter((card) => card.role === role)
    const detected = activityFromCards(roleCards)
    const signal = signals[role]
    const activity = signal?.activity ?? detected.activity
    const action = signal?.action ?? detected.card?.title ?? ''
    const cardId = signal?.cardId ?? detected.card?.id ?? null
    const state = states.get(role)
    const rawActive = state?.last_active_at
    return {
      role,
      activity,
      action,
      // 没有真实动作时交给 i18n（「待命」），store 不再写死「待命中」。
      actionKey: action.length > 0 ? undefined : 'activity.idle',
      cardId,
      cardCount: roleCards.length,
      doneCount: roleCards.filter((card) => card.column === 'done').length,
      lastMessageSeq: null,
      // 已有快照数据优先；旧后端没有 members 字段时按 online 降级，不猜离线。
      presence: state?.presence ?? 'online',
      lastActiveAt: typeof rawActive === 'number' && Number.isFinite(rawActive) ? rawActive : null,
    }
  })
}

/**
 * 队列表排序：工作中 → 在线待命 → 离线。三个档位内部保持 `ROLE_IDS` 的原始顺序
 * （`deriveMembers` 已按 ROLE_ORDER 产出，稳定排序不会打乱）。
 */
export function sortMembersForRoster(members: readonly TeamMemberView[]): TeamMemberView[] {
  const tier = (member: TeamMemberView): number => {
    if (member.presence === 'offline') {
      return 2
    }
    return member.activity === 'idle' ? 1 : 0
  }
  return [...members].sort((left, right) => tier(left) - tier(right))
}

export interface RosterSplit {
  /** 当前折叠状态下应渲染的成员（展开时就是全部 7 个）。 */
  shown: TeamMemberView[]
  /** 被折叠的离线成员；无论展开与否都返回，便于显示计数。 */
  folded: TeamMemberView[]
}

/** 离线成员默认折叠；展开后原样返回全部成员，顺序不变。 */
export function splitRosterByPresence(
  members: readonly TeamMemberView[],
  showOffline: boolean
): RosterSplit {
  const folded = members.filter((member) => member.presence === 'offline')
  return {
    shown: showOffline ? [...members] : members.filter((member) => member.presence !== 'offline'),
    folded,
  }
}

/* ----------------------------- 动作句 ----------------------------- */

interface VerbPair {
  start: string
  done: string
}

const VERBS: Record<string, VerbPair> = {
  read_file: { start: '正在读', done: '读了' },
  list_dir: { start: '正在列目录', done: '列了目录' },
  git_inspect: { start: '正在查 git', done: '查了 git' },
  write_file: { start: '正在写', done: '写了' },
  edit_file: { start: '正在改', done: '改了' },
  delete_file: { start: '正在删除', done: '删除了' },
  run_command: { start: '正在跑', done: '跑了' },
  search_code: { start: '正在搜', done: '搜了' },
  web_search: { start: '正在查', done: '查了' },
  // 历史名 web_fetch 由 canonicalToolName 折叠到这里，表里只留当前名。
  web_extract: { start: '正在提取', done: '提取了' },
  llm: { start: '正在思考', done: '思考了' },
}

export function activityForTool(tool: string): ActivityKind {
  return ACTIVITY_KIND_BY_TOOL[canonicalToolName(tool)] ?? 'thinking'
}

export function extractToolTarget(payload: Record<string, unknown>): string | null {
  const args =
    (isRecord(payload.args) && payload.args) ||
    (isRecord(payload.arguments) && payload.arguments) ||
    (isRecord(payload.arguments_json) && payload.arguments_json) ||
    null
  const candidates: unknown[] = [
    args?.path,
    args?.file_path,
    args?.command,
    args?.query,
    args?.url,
    args?.pattern,
    payload.path,
    payload.target,
    payload.command,
    payload.query,
    payload.url,
    payload.pattern,
    payload.file_path,
  ]
  for (const candidate of candidates) {
    const text = stringValue(candidate)
    if (text !== null) {
      return text
    }
  }
  return null
}

export interface ToolActionInput {
  actor: string
  tool: string
  target: string | null
  /** `start` = tool.started；`result` = tool.completed/tool.result。 */
  phase: 'start' | 'result'
  durationMs?: number | null
  ok?: boolean
  errorCode?: string | null
}

/** 「researcher 读了 core/db.py」「backend 跑了 pytest（0.8s）」。 */
export function describeToolAction(input: ToolActionInput): string {
  const verb = VERBS[canonicalToolName(input.tool)] ?? {
    start: '正在调用',
    done: '调用了',
  }
  const object = input.target ?? '（目标未上报）'
  const base = `${input.actor} ${input.phase === 'start' ? verb.start : verb.done} ${object}`
  if (input.phase === 'start') {
    return base
  }
  const duration = durationSuffix(input.durationMs ?? null)
  const failure =
    input.ok === false
      ? ` · 失败${input.errorCode !== null && input.errorCode !== undefined ? `（${input.errorCode}）` : ''}`
      : ''
  return `${base}${duration}${failure}`
}

/** ToolLogsDrawer / 折叠行标题：`read_file @researcher src/api/session.ts · 61ms`。 */
export function formatToolLogLine(log: ToolLogView): string {
  const target = log.target ?? log.cardId ?? '—'
  const duration =
    log.status === 'running' ? '进行中' : formatDuration(log.durationMs) || log.status.toUpperCase()
  const prefix = `${log.tool} @${log.actor} ${target} · ${duration}`
  return log.status === 'error' || log.status === 'blocked' ? `${prefix} · ${log.status.toUpperCase()}` : prefix
}

const MESSAGE_VERBS: Record<string, string> = {
  handoff: '交接',
  question: '提问',
  answer: '答复',
  block: '报告阻塞',
  unblock: '解除阻塞',
  review_request: '请求验收',
  review_result: '给出验收结论',
  decision: '记录决策',
  progress: '同步进度',
  note: '留言',
}

export function describeMessage(payload: Record<string, unknown>, actor: string): string {
  const kind = stringValue(payload.kind) ?? 'note'
  const body = stringValue(payload.body) ?? '(空消息)'
  const to = stringArray(payload.to_roles)
  const verb = MESSAGE_VERBS[kind] ?? '留言'
  const target = to.length > 0 ? ` → ${to.join(', ')}` : ''
  return `${actor}${target} ${verb}：${safePreview(body, 90)}`
}

/* ----------------------------- 归一化事件 ----------------------------- */

export interface NormalizedToolEvent {
  tool: string
  target: string | null
  activityKind: ActivityKind
  args: Record<string, unknown> | null
  ok: boolean
  errorCode: string | null
  durationMs: number | null
}

function normalizeToolPayload(payload: Record<string, unknown>): NormalizedToolEvent {
  // 历史记录里的 web_fetch 先归一到 web_extract；新事件本来就是注册名。
  const tool = canonicalToolName(
    stringValue(payload.tool) ?? stringValue(payload.tool_name) ?? 'tool'
  )
  const args =
    (isRecord(payload.args) && payload.args) ||
    (isRecord(payload.arguments) && payload.arguments) ||
    (isRecord(payload.arguments_json) && payload.arguments_json) ||
    null
  const activityRaw = stringValue(payload.activity_kind)
  const activityKind =
    activityRaw !== null && isActivityKind(activityRaw) ? activityRaw : activityForTool(tool)
  return {
    tool,
    target: extractToolTarget(payload),
    activityKind,
    args,
    ok: payload.ok !== false,
    errorCode: stringValue(payload.error_code),
    durationMs: numberValue(payload.duration_ms),
  }
}

function normalizeEventType(type: string): string {
  if (type === 'tool.result') {
    return 'tool.completed'
  }
  if (type === 'message.created') {
    return 'board.message.created'
  }
  return type
}

function envelopeTimestamp(event: TeamInboundEvent): number {
  const ts = numberValue(event.ts)
  return ts !== null ? ts : Date.now() / 1000
}

function mergeQueueStatusLabel(status: string): string {
  switch (status) {
    case 'queued':
      return '排队中'
    case 'merging':
      return '合并中'
    case 'merged':
      return '已合并'
    case 'conflict':
      return '冲突'
    case 'failed':
      return '失败'
    default:
      return status
  }
}

/* ----------------------------- store ----------------------------- */

type Listener = () => void

export class TeamStore {
  private state: TeamState = createInitialState()
  private readonly listeners = new Set<Listener>()
  private eventCounter = 0

  getState = (): TeamState => this.state

  subscribe = (listener: Listener): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  private emit(): void {
    for (const listener of this.listeners) {
      listener()
    }
  }

  private commit(patch: Partial<TeamState>): void {
    const next: TeamState = { ...this.state, ...patch }
    if (patch.cards !== undefined || patch.signals !== undefined || patch.memberStates !== undefined) {
      next.members = deriveMembers(next.cards, next.signals, next.memberStates)
    }
    this.state = next
    this.emit()
  }

  reset(): void {
    this.state = createInitialState()
    this.eventCounter = 0
    this.emit()
  }

  setSession(sessionId: string | null): void {
    if (this.state.sessionId === sessionId) {
      return
    }
    // 原子切换：上一切片的卡/动作流/日志/选中态全部作废，避免跨会话串台。
    this.commit({
      sessionId,
      cards: [],
      activities: [],
      toolLogs: [],
      members: deriveMembers([], {}),
      memberStates: [],
      mergeQueue: [],
      run: null,
      signals: {},
      comments: EMPTY_COMMENTS,
      selectedCardId: null,
      cardDrawerTab: 'comments',
      logsOpen: false,
      logsRole: null,
      roleFilter: 'all',
      focusedRole: null,
      steerNotice: null,
      error: null,
      lastSeq: 0,
    })
  }

  setLoading(loading: boolean): void {
    this.commit({ loading })
  }

  setError(error: string | null): void {
    this.commit({ error })
  }

  setConnection(connection: TeamState['connection']): void {
    this.commit({ connection })
  }

  setTab(tab: TeamTab): void {
    this.commit({ tab })
  }

  setBoardView(boardView: BoardView): void {
    this.commit({ boardView })
  }

  setRoleFilter(roleFilter: RoleId | 'all'): void {
    this.commit({ roleFilter })
  }

  focusMember(role: RoleId): void {
    this.commit({ tab: 'members', focusedRole: role })
  }

  openCard(cardId: string): void {
    this.commit({ selectedCardId: cardId, cardDrawerTab: 'comments' })
  }

  closeCard(): void {
    this.commit({ selectedCardId: null })
  }

  setCardDrawerTab(cardDrawerTab: DrawerTab): void {
    this.commit({ cardDrawerTab })
  }

  openLogs(role: RoleId | null = null): void {
    this.commit({ logsOpen: true, logsRole: role, logsFilter: role === null ? 'all' : 'role' })
  }

  closeLogs(): void {
    this.commit({ logsOpen: false })
  }

  setLogsFilter(logsFilter: LogsFilter): void {
    this.commit({ logsFilter })
  }

  setLogsRole(logsRole: RoleId | null): void {
    this.commit({ logsRole, logsFilter: logsRole === null ? 'all' : 'role' })
  }

  clearToolLogs(): void {
    this.commit({ toolLogs: [] })
  }

  clearSteerNotice(): void {
    this.commit({ steerNotice: null })
  }

  /** `GET /sessions/{id}/snapshot` 全量校准（卡/波次/成本/成员）。 */
  hydrateSnapshot(snapshot: SessionSnapshot): void {
    const cards: TeamCardView[] = []
    let currentRun: SnapshotRun | null = null
    for (const run of snapshot.runs) {
      if (currentRun === null || run.created_at > currentRun.created_at) {
        currentRun = run
      }
      for (const wave of run.waves as SnapshotWave[]) {
        for (const card of wave.cards) {
          cards.push(cardToView(card))
        }
      }
    }

    const runView = currentRun === null ? null : runToView(currentRun)
    const signals: Partial<Record<RoleId, MemberSignal>> = {}
    for (const role of ROLE_IDS) {
      const roleCards = cards.filter((card) => card.role === role)
      if (roleCards.length === 0) {
        continue
      }
      const detected = activityFromCards(roleCards)
      signals[role] = {
        activity: detected.activity,
        action: detected.card?.title ?? '',
        cardId: detected.card?.id ?? null,
        at: detected.card?.updatedAt ?? Date.now(),
      }
    }

    // 同会话的 snapshot_required 重拉只校准服务端切片，保留本地评论与实时合并态。
    // 旧后端没有 `members` 字段：空数组 → 全部按 online 降级，不折叠、不编时间。
    const memberStates: MemberState[] = Array.isArray(snapshot.members) ? snapshot.members : []
    const sameSession = this.state.sessionId === snapshot.session.id
    this.commit({
      sessionId: snapshot.session.id,
      loading: false,
      error: null,
      cards,
      run: runView,
      signals,
      memberStates,
      members: deriveMembers(cards, signals, memberStates),
      selectedCardId: sameSession ? this.state.selectedCardId : null,
      cardDrawerTab: 'comments',
      logsOpen: sameSession ? this.state.logsOpen : false,
      comments: sameSession ? this.state.comments : EMPTY_COMMENTS,
      mergeQueue: sameSession ? this.state.mergeQueue : [],
      lastSeq: Math.max(this.state.lastSeq, snapshot.snapshot_seq),
    })
  }

  /** 消费一条 WS 事件；未知类型直接忽略，不制造假动作。 */
  ingestEvent(event: TeamInboundEvent): void {
    const type = normalizeEventType(event.type)
    const payload = event.payload
    const ts = envelopeTimestamp(event)
    const seq = numberValue(event.seq) ?? this.state.lastSeq + 1
    this.eventCounter += 1
    const actor = stringValue(event.actor) ?? 'system'
    const cardId = stringValue(event.card_id) ?? null
    const card = cardId === null ? undefined : this.state.cards.find((item) => item.id === cardId)
    const role: RoleId | null = isRoleId(actor) ? actor : (card?.role ?? null)

    switch (type) {
      case 'tool.started': {
        const info = normalizeToolPayload(payload)
        this.recordToolStart({ event, ts, seq, actor, role, cardId, info, card })
        break
      }
      case 'tool.completed': {
        const info = normalizeToolPayload(payload)
        this.recordToolResult({ event, ts, seq, actor, role, cardId, info, card })
        break
      }
      case 'board.message.created': {
        const summary = describeMessage(payload, actor)
        const body = stringValue(payload.body)
        this.pushActivity({
          seq,
          ts,
          tag: 'message',
          actor,
          role,
          tool: null,
          cardId,
          summary,
          action: actionFromSummary(summary, actor),
          cardTitle: card?.title ?? null,
          detail: body,
          durationMs: null,
          ok: true,
        })
        if (role !== null) {
          this.touchRole(role, 'thinking', summary, cardId, ts)
        }
        break
      }
      case 'merge.updated': {
        this.applyMerge(payload, seq, ts)
        break
      }
      case 'context.stale.detected': {
        const paths = collectStalePaths(payload)
        const summary =
          paths.length > 0
            ? `检测到 ${paths.length} 个已读文件有改动：${paths.slice(0, 3).join('、')}`
            : '检测到工作区变更，已读文件需要重新读取'
        this.pushActivity({
          seq,
          ts,
          tag: 'stale',
          actor,
          role,
          tool: null,
          cardId,
          summary,
          detail: paths.length > 0 ? paths.join('\n') : null,
          durationMs: null,
          ok: false,
        })
        break
      }
      case 'card.updated': {
        const change = this.applyCardUpdate(payload)
        if (change !== null) {
          const title = change.card.title
          const changed = change.previousStatus !== change.card.status
          // Locale-neutral summary; the UI renders `actionKey` through i18n.
          this.pushActivity({
            seq,
            ts,
            tag: 'card',
            actor,
            role,
            tool: null,
            cardId: change.card.id,
            summary: `${actor} ${title}`,
            actionKey: changed ? 'activity.card.moved' : 'activity.card.updated',
            actionVars: { title },
            fromStatus: change.previousStatus,
            toStatus: change.card.status,
            cardTitle: title,
            detail: null,
            durationMs: null,
            ok: change.card.column !== 'blocked',
          })
        }
        break
      }
      case 'run.updated': {
        this.applyRunUpdate(payload)
        const phase = stringValue(payload.phase)
        this.pushActivity({
          seq,
          ts,
          tag: 'run',
          actor,
          role,
          tool: null,
          cardId,
          summary: phase === null ? `${actor} run updated` : `${actor} run ${phase}`,
          actionKey: phase === null ? 'activity.run.updated' : 'activity.run.phase',
          actionVars: {},
          runPhase: phase ?? undefined,
          detail: null,
          durationMs: null,
          ok: true,
        })
        break
      }
      case 'wave.updated': {
        const wave = numberValue(payload.wave)
        const status = stringValue(payload.status)
        const waveNumber = wave === null ? null : Math.round(wave)
        let actionKey: MessageKey
        const actionVars: Record<string, string | number> = {}
        if (waveNumber === null) {
          if (status === null) {
            actionKey = 'activity.wave.updated'
          } else {
            actionKey = 'activity.wave.status'
            actionVars.status = status
          }
        } else {
          actionVars.wave = waveNumber
          if (status === null) {
            actionKey = 'activity.wave.line'
          } else {
            actionKey = 'activity.wave.lineStatus'
            actionVars.status = status
          }
        }
        this.pushActivity({
          seq,
          ts,
          tag: 'wave',
          actor,
          role,
          tool: null,
          cardId,
          summary:
            waveNumber === null
              ? `${actor} wave updated`
              : `${actor} wave ${String(waveNumber)}${status === null ? '' : ` ${status}`}`,
          actionKey,
          actionVars,
          detail: null,
          durationMs: null,
          ok: true,
        })
        break
      }
      default:
        break
    }

    this.commit({ lastSeq: Math.max(this.state.lastSeq, seq) })
  }

  private recordToolStart(input: {
    event: TeamInboundEvent
    ts: number
    seq: number
    actor: string
    role: RoleId | null
    cardId: string | null
    info: NormalizedToolEvent
    card: TeamCardView | undefined
  }): void {
    const { ts, seq, actor, role, cardId, info, card } = input
    const target = info.target ?? card?.title ?? null
    const summary = describeToolAction({
      actor,
      tool: info.tool,
      target,
      phase: 'start',
    })
    const log: ToolLogView = {
      id: `log-${String(seq)}-${String(this.eventCounter)}`,
      seq,
      ts,
      tool: info.tool,
      actor,
      role,
      cardId,
      status: 'running',
      target,
      activityKind: info.activityKind,
      durationMs: null,
      args: info.args ?? payloadSnapshot(input.event.payload),
      resultSummary: null,
      errorCode: null,
      startedAt: ts,
    }
    this.commit({
      toolLogs: [log, ...this.state.toolLogs].slice(0, MAX_TOOL_LOGS),
      ...this.activityPatch({
        seq,
        ts,
        tag: 'tool-start',
        actor,
        role,
        tool: info.tool,
        cardId,
        summary,
        action: actionFromSummary(summary, actor),
        cardTitle: card?.title ?? null,
        detail: null,
        durationMs: null,
        ok: true,
      }),
    })
    if (role !== null) {
      this.touchRole(role, info.activityKind, summary, cardId, ts)
    }
  }

  private recordToolResult(input: {
    event: TeamInboundEvent
    ts: number
    seq: number
    actor: string
    role: RoleId | null
    cardId: string | null
    info: NormalizedToolEvent
    card: TeamCardView | undefined
  }): void {
    const { ts, seq, actor, role, cardId, info, card } = input
    const running = this.state.toolLogs.find(
      (log) =>
        log.status === 'running' &&
        log.tool === info.tool &&
        log.actor === actor &&
        (cardId === null || log.cardId === cardId)
    )
    const observedMs =
      info.durationMs ?? (running === undefined ? null : Math.max(0, Math.round((ts - running.startedAt) * 1000)))
    const target = info.target ?? running?.target ?? card?.title ?? null
    const status: ToolLogStatus = info.ok ? 'ok' : info.errorCode === 'BLOCKED' ? 'blocked' : 'error'
    const summary = describeToolAction({
      actor,
      tool: info.tool,
      target,
      phase: 'result',
      durationMs: observedMs,
      ok: info.ok,
      errorCode: info.errorCode,
    })

    let toolLogs: ToolLogView[]
    if (running === undefined) {
      toolLogs = [
        {
          id: `log-${String(seq)}-${String(this.eventCounter)}`,
          seq,
          ts,
          tool: info.tool,
          actor,
          role,
          cardId,
          status,
          target,
          activityKind: info.activityKind,
          durationMs: observedMs,
          args: info.args ?? payloadSnapshot(input.event.payload),
          resultSummary: null,
          errorCode: info.errorCode,
          startedAt: ts,
        },
        ...this.state.toolLogs,
      ].slice(0, MAX_TOOL_LOGS)
    } else {
      toolLogs = this.state.toolLogs.map((log) =>
        log.id === running.id
          ? {
              ...log,
              status,
              durationMs: observedMs,
              resultSummary: info.ok ? '完成' : (info.errorCode ?? '失败'),
              errorCode: info.errorCode,
              args: log.args ?? info.args,
            }
          : log
      )
    }

    this.commit({
      toolLogs,
      ...this.activityPatch({
        seq,
        ts,
        tag: 'tool-result',
        actor,
        role,
        tool: info.tool,
        cardId,
        summary,
        action: actionFromSummary(summary, actor),
        cardTitle: card?.title ?? null,
        detail: null,
        durationMs: observedMs,
        ok: info.ok,
      }),
    })
    if (role !== null) {
      this.touchRole(role, info.ok ? 'thinking' : 'blocked', summary, cardId, ts)
    }
  }

  private applyMerge(payload: Record<string, unknown>, seq: number, ts: number): void {
    const id = numberValue(payload.merge_id)
    const branch = stringValue(payload.branch) ?? 'unknown'
    const targetBranch = stringValue(payload.target_branch) ?? 'main'
    const status = stringValue(payload.status) ?? 'queued'
    const conflictFiles = stringArray(payload.conflict_files)
    const changedFiles = stringArray(payload.changed_files)
    const detail = stringValue(payload.detail) ?? ''
    const summary = `合并队列：${branch} → ${targetBranch} · ${mergeQueueStatusLabel(status)}${
      conflictFiles.length > 0 ? `（${String(conflictFiles.length)} 个冲突文件）` : ''
    }`
    const existing =
      id === null ? undefined : this.state.mergeQueue.find((item) => item.id === id)
    const item: MergeQueueView = {
      id: id ?? this.state.mergeQueue.length + 1,
      branch,
      targetBranch,
      status,
      detail: detail.length > 0 ? detail : conflictFiles.concat(changedFiles).join('、'),
      conflictFiles,
    }
    const mergeQueue =
      existing === undefined
        ? [item, ...this.state.mergeQueue]
        : this.state.mergeQueue.map((entry) => (entry.id === existing.id ? item : entry))

    this.commit({
      mergeQueue,
      ...this.activityPatch({
        seq,
        ts,
        tag: 'merge',
        actor: 'system',
        role: null,
        tool: null,
        cardId: null,
        summary,
        detail: item.detail.length > 0 ? item.detail : null,
        durationMs: null,
        ok: status !== 'conflict' && status !== 'failed',
      }),
    })
  }

  private applyCardUpdate(
    payload: Record<string, unknown>
  ): { card: TeamCardView; previousStatus: CardStatus } | null {
    const raw = isRecord(payload.card) ? payload.card : payload
    const id = stringValue(raw.id)
    if (id === null) {
      return null
    }
    const existing = this.state.cards.find((card) => card.id === id)
    if (existing === undefined) {
      return null
    }
    const statusRaw = stringValue(raw.status)
    const status = statusRaw !== null && isCardStatus(statusRaw) ? statusRaw : existing.status
    const updated: TeamCardView = {
      ...existing,
      title: stringValue(raw.title) ?? existing.title,
      status,
      column: boardColumnFor(status),
      summary: stringValue(raw.summary) ?? existing.summary,
      blockedReason: stringValue(raw.blocked_reason) ?? existing.blockedReason,
      lastRejectionReason: stringValue(raw.last_rejection_reason) ?? existing.lastRejectionReason,
      worktreeBranch: stringValue(raw.worktree_branch) ?? existing.worktreeBranch,
      evidenceStatus: stringValue(raw.evidence_status) ?? existing.evidenceStatus,
    }
    this.commit({
      cards: this.state.cards.map((card) => (card.id === id ? updated : card)),
    })
    return { card: updated, previousStatus: existing.status }
  }

  private applyRunUpdate(payload: Record<string, unknown>): void {
    const current = this.state.run
    if (current === null) {
      return
    }
    const wave = numberValue(payload.current_wave)
    const cost = numberValue(payload.estimated_cost_usd)
    this.commit({
      run: {
        ...current,
        phase: stringValue(payload.phase) ?? current.phase,
        status: stringValue(payload.status) ?? current.status,
        currentWave: wave ?? current.currentWave,
        costUsd: cost ?? current.costUsd,
      },
    })
  }

  private activityPatch(activity: Omit<LiveActivity, 'id'>): Pick<TeamState, 'activities'> {
    const entry: LiveActivity = {
      ...activity,
      id: `act-${String(activity.seq)}-${String(this.eventCounter)}`,
    }
    return { activities: [entry, ...this.state.activities].slice(0, MAX_ACTIVITIES) }
  }

  private pushActivity(activity: Omit<LiveActivity, 'id'>): void {
    this.commit(this.activityPatch(activity))
  }

  private touchRole(
    role: RoleId,
    activity: ActivityKind,
    action: string,
    cardId: string | null,
    at: number
  ): void {
    const signals: Partial<Record<RoleId, MemberSignal>> = {
      ...this.state.signals,
      [role]: { activity, action, cardId, at },
    }
    this.commit({ signals })
  }

  /**
   * 本地评论 / steer：先落时间线，是否真正投递由调用方注入的 `onSteer` 决定。
   * `delivery` 明确标记 `queued`（有通道）或 `local`（尚未接通），不留假成功。
   */
  addSteer(params: {
    cardId: string | null
    role: RoleId | null
    body: string
    attachments: TeamAttachment[]
    delivered: boolean
  }): TeamComment {
    const comment: TeamComment = {
      id: `cmt-${String(Date.now())}-${String(this.eventCounter + 1)}`,
      author: 'user',
      body: params.body,
      attachments: params.attachments,
      at: Date.now(),
      delivery: params.delivered ? 'queued' : 'local',
    }
    const key = params.cardId ?? (params.role === null ? 'session' : `role:${params.role}`)
    const comments: Record<string, TeamComment[]> = {
      ...this.state.comments,
      [key]: [...(this.state.comments[key] ?? []), comment],
    }
    const summary =
      params.cardId === null
        ? `你向 @${params.role ?? 'team'} 发送 steer：${safePreview(params.body, 80)}`
        : `你在 ${params.cardId} 留下评论：${safePreview(params.body, 80)}`
    this.eventCounter += 1
    const localActivity: LiveActivity = {
      id: `act-local-${String(this.eventCounter)}`,
      seq: this.state.lastSeq,
      ts: Date.now() / 1000,
      tag: 'steer',
      actor: 'user',
      role: params.role,
      tool: null,
      cardId: params.cardId,
      summary,
      detail: params.body.length > 0 ? params.body : null,
      durationMs: null,
      ok: true,
    }
    this.commit({
      comments,
      activities: [localActivity, ...this.state.activities].slice(0, MAX_ACTIVITIES),
      steerNotice: params.delivered
        ? '已投递到运行中的 Worker steer 队列'
        : '已保存到本地时间线；运行器 steer 通道未接通，尚未投递',
    })
    if (params.role !== null) {
      this.touchRole(params.role, 'thinking', summary, params.cardId, Date.now())
    }
    return comment
  }
}

function payloadSnapshot(payload: Record<string, unknown>): Record<string, unknown> {
  return payload
}

function collectStalePaths(payload: Record<string, unknown>): string[] {
  const direct = stringArray(payload.paths)
  if (direct.length > 0) {
    return direct
  }
  const changed = stringArray(payload.changed_files)
  if (changed.length > 0) {
    return changed
  }
  const files = stringArray(payload.files)
  if (files.length > 0) {
    return files
  }
  const single = stringValue(payload.target_path) ?? stringValue(payload.path)
  if (single !== null) {
    return [single]
  }
  return stringArray(payload.stale_paths)
}

function runToView(run: Run): TeamRunView {
  return {
    id: run.id,
    title: run.title,
    phase: run.phase ?? '',
    currentWave: run.current_wave ?? null,
    status: run.phase ?? '',
    costUsd: typeof run.estimated_cost_usd === 'number' ? run.estimated_cost_usd : 0,
    budgetUsd: typeof run.max_run_cost_usd === 'number' && run.max_run_cost_usd > 0 ? run.max_run_cost_usd : null,
  }
}

export const teamStore = new TeamStore()

/* ----------------------------- selectors ----------------------------- */

export const selectTeamTab = (state: TeamState): TeamTab => state.tab
export const selectTeamCards = (state: TeamState): TeamCardView[] => state.cards
export const selectTeamActivities = (state: TeamState): LiveActivity[] => state.activities
/** 右栏实时动态：最新在前，最多 20 条。 */
export const selectLiveFeed = (state: TeamState): LiveActivity[] =>
  liveFeedActivities(state.activities, LIVE_FEED_LIMIT)
export const selectTeamMembers = (state: TeamState): TeamMemberView[] => state.members
export const selectToolLogs = (state: TeamState): ToolLogView[] => state.toolLogs
export const selectTeamRun = (state: TeamState): TeamRunView | null => state.run
export const selectMergeQueue = (state: TeamState): MergeQueueView[] => state.mergeQueue
export const selectSelectedCardId = (state: TeamState): string | null => state.selectedCardId
export const selectCardDrawerTab = (state: TeamState): DrawerTab => state.cardDrawerTab
export const selectLogsOpen = (state: TeamState): boolean => state.logsOpen
export const selectLogsFilter = (state: TeamState): LogsFilter => state.logsFilter
export const selectLogsRole = (state: TeamState): RoleId | null => state.logsRole

export const EMPTY_COMMENT_LIST: TeamComment[] = []

export function selectSelectedCardComments(state: TeamState): TeamComment[] {
  if (state.selectedCardId === null) {
    return EMPTY_COMMENT_LIST
  }
  return state.comments[state.selectedCardId] ?? EMPTY_COMMENT_LIST
}
export const selectConnection = (state: TeamState): TeamState['connection'] => state.connection
export const selectTeamLoading = (state: TeamState): boolean => state.loading
export const selectTeamError = (state: TeamState): string | null => state.error
export const selectRoleFilter = (state: TeamState): RoleId | 'all' => state.roleFilter
export const selectFocusedRole = (state: TeamState): RoleId | null => state.focusedRole
export const selectSteerNotice = (state: TeamState): string | null => state.steerNotice

export function selectSelectedCard(state: TeamState): TeamCardView | null {
  return state.selectedCardId === null
    ? null
    : (state.cards.find((card) => card.id === state.selectedCardId) ?? null)
}

/** 卡片按 5 状态分列（纯函数；组件用 useMemo 缓存）。 */
export function groupCardsByColumn(
  cards: TeamCardView[],
  roleFilter: RoleId | 'all'
): Record<BoardColumn, TeamCardView[]> {
  const groups: Record<BoardColumn, TeamCardView[]> = {
    todo: [],
    doing: [],
    review: [],
    done: [],
    blocked: [],
  }
  for (const card of cards) {
    if (roleFilter !== 'all' && card.role !== roleFilter) {
      continue
    }
    groups[card.column].push(card)
  }
  return groups
}

export function useTeam<T>(selector: (state: TeamState) => T): T {
  const cache = useRef<{
    state: TeamState
    selector: (state: TeamState) => T
    value: T
  } | null>(null)

  const getSnapshot = (): T => {
    const state = teamStore.getState()
    const current = cache.current
    if (current !== null && current.state === state && current.selector === selector) {
      return current.value
    }
    const value = selector(state)
    cache.current = { state, selector, value }
    return value
  }

  return useSyncExternalStore(teamStore.subscribe, getSnapshot, getSnapshot)
}
