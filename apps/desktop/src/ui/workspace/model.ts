/**
 * Pure shaping for the workspace shell (`ui/workspace`).
 *
 * Everything here takes real snapshot / team-store rows and returns *what can be
 * shown*. There is no network, no store mutation and no JSX, so every rule is
 * testable without a DOM and cannot invent data: a field the backend does not
 * send stays `null` and the caller hides the row instead of printing a zero.
 */

import type { BoardMessage, ChatTurn, RoleId } from '@/types/swarm'
import { isRoleId } from '@/stores/teamStore'
import type { BoardColumn, LiveActivity, MergeQueueView, TeamCardView, TeamMemberView } from '@/stores/teamStore'
import type { SessionUsage } from '@/components/chat/chatApi'
import type { MessageKey, Locale } from '@/i18n/types'
import type { SnapshotRun } from '@/api/client'

/* ---------------------------------- time ---------------------------------- */

/** Backend timestamps are seconds; WS events are seconds too, tests use ms. */
export function toMillis(ts: number): number {
  return ts > 10_000_000_000 ? ts : ts * 1000
}

/** `10:02` — the design's `<time>` format. */
export function clockLabel(ts: number): string {
  const date = new Date(toMillis(ts))
  return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
}

/** `4m` / `2h` / `18m` — the compact ages used in card feet and columns. */
export function ageLabel(ts: number, now = Date.now()): string {
  const minutes = Math.max(0, Math.floor((now - toMillis(ts)) / 60_000))
  if (minutes < 1) {
    return '<1m'
  }
  if (minutes < 60) {
    return `${minutes}m`
  }
  const hours = Math.floor(minutes / 60)
  if (hours < 24) {
    return `${hours}h`
  }
  return `${Math.floor(hours / 24)}d`
}

/** `已等 4 分钟` 的时间片段；不足一分钟显示秒。 */
export function waitedLabel(ts: number, now = Date.now()): string {
  const seconds = Math.max(0, Math.floor((now - toMillis(ts)) / 1000))
  if (seconds < 60) {
    return `${seconds}s`
  }
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) {
    return `${minutes}m ${seconds % 60}s`
  }
  return ageLabel(ts, now)
}

/** `12 月 5 日 星期五`（跟随界面语言，不写死中文）。 */
export function todayLabel(locale: Locale, now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat(locale, {
    month: 'long',
    day: 'numeric',
    weekday: 'long',
  }).formatToParts(now)
  let out = ''
  for (const part of parts) {
    if (part.type === 'weekday' && out.length > 0 && !/\s$/.test(out)) {
      out += ' '
    }
    out += part.value
  }
  return out.trim()
}

/** `C-03` style short id for the nav; ids shorter than 4 chars are kept as-is. */
export function shortId(id: string | null | undefined, length = 4): string {
  if (id === null || id === undefined || id.length === 0) {
    return ''
  }
  return id.length > length ? id.slice(0, length).toUpperCase() : id.toUpperCase()
}

/* ---------------------------------- runs ---------------------------------- */

const ACTIVE_PHASES = ['planning', 'contract_locked', 'running', 'paused', 'verifying']

/** The run the title bar / composer should talk about: newest non-final run. */
export function activeRunOf(runs: readonly SnapshotRun[]): SnapshotRun | null {
  let found: SnapshotRun | null = null
  for (const run of runs) {
    const phase = String(run.phase ?? '')
    if (!ACTIVE_PHASES.includes(phase)) {
      continue
    }
    if (found === null || run.created_at > found.created_at) {
      found = run
    }
  }
  return found
}

/** Newest run regardless of phase (the studio shows the last round). */
export function latestRunOf(runs: readonly SnapshotRun[]): SnapshotRun | null {
  let found: SnapshotRun | null = null
  for (const run of runs) {
    if (found === null || run.created_at > found.created_at) {
      found = run
    }
  }
  return found
}

const PHASE_KEYS: Record<string, MessageKey> = {
  planning: 'activity.phase.planning',
  contract_locked: 'activity.phase.contract_locked',
  running: 'activity.phase.running',
  paused: 'activity.phase.paused',
  verifying: 'activity.phase.verifying',
  completed: 'activity.phase.completed',
  cancelled: 'activity.phase.cancelled',
  interrupted: 'activity.phase.interrupted',
}

export function phaseKey(phase: string | null | undefined): MessageKey | null {
  if (phase === null || phase === undefined) {
    return null
  }
  return PHASE_KEYS[phase] ?? null
}

/* --------------------------------- turns ---------------------------------- */

export interface TurnSummary {
  /** Sum of `tool_calls_json` rows across the session's turns. */
  calls: number
  /** Distinct paths mentioned inside tool arguments; `null` when none. */
  files: number | null
  /** Context window usage from `GET /sessions/{id}/usage`; `null` when unknown. */
  tokens: number | null
}

const PATH_KEYS = ['path', 'file', 'file_path', 'target', 'files', 'paths', 'changed_files'] as const
const PATH_WRAPPERS = ['args', 'input', 'params', 'parameters', 'arguments'] as const

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function collectPaths(value: unknown, out: Set<string>, depth = 0): void {
  if (depth > 2 || value === null || value === undefined) {
    return
  }
  if (typeof value === 'string') {
    const text = value.trim()
    if (text.length > 0 && /[\\/.]/.test(text) && text.length <= 240) {
      out.add(text)
    }
    return
  }
  if (Array.isArray(value)) {
    for (const item of value) {
      collectPaths(item, out, depth + 1)
    }
    return
  }
  if (isRecord(value)) {
    for (const [key, item] of Object.entries(value)) {
      if ((PATH_KEYS as readonly string[]).includes(key)) {
        collectPaths(item, out, depth + 1)
      }
    }
  }
}

export function summarizeTurns(
  messages: readonly ChatTurn[],
  usage: SessionUsage | null
): TurnSummary {
  let calls = 0
  const files = new Set<string>()
  for (const turn of messages) {
    const rows = Array.isArray(turn.tool_calls_json) ? turn.tool_calls_json : []
    calls += rows.length
    for (const row of rows) {
      if (!isRecord(row)) {
        continue
      }
      for (const key of PATH_KEYS) {
        if (key in row) {
          collectPaths(row[key], files)
        }
      }
      for (const wrapper of PATH_WRAPPERS) {
        const nested = row[wrapper]
        if (isRecord(nested)) {
          collectPaths(nested, files)
        }
      }
    }
  }
  return {
    calls,
    files: files.size > 0 ? files.size : null,
    tokens: usage?.context.used_tokens ?? null,
  }
}

/** Compact token count for the summary tile: `1.0k`, `12k`, `845`. */
export function compactCount(value: number): string {
  if (!Number.isFinite(value) || value < 0) {
    return '—'
  }
  if (value < 1000) {
    return String(Math.round(value))
  }
  if (value < 10_000) {
    return `${(value / 1000).toFixed(1)}k`
  }
  if (value < 1_000_000) {
    return `${Math.round(value / 1000)}k`
  }
  return `${(value / 1_000_000).toFixed(1)}M`
}

/* --------------------------------- board ---------------------------------- */

export interface ThreadGroup {
  id: string
  /** `meta_json.title`, else the first message's first line (never invented). */
  title: string
  messages: BoardMessage[]
  /** Newest unanswered `question` in this thread. */
  question: BoardMessage | null
  lastAt: number
}

function bodyTitle(message: BoardMessage): string {
  const meta = message.meta_json
  if (isRecord(meta)) {
    const raw = meta.title
    if (typeof raw === 'string' && raw.trim().length > 0) {
      return raw.trim()
    }
  }
  const first = (message.body ?? '').split('\n')[0]?.trim() ?? ''
  return first.length > 48 ? `${first.slice(0, 47)}…` : first
}

/**
 * Board rows → thread cards. Rows without `thread_id` form their own
 * single-message group keyed by seq, so nothing is silently dropped.
 */
export function groupThreads(board: readonly BoardMessage[]): ThreadGroup[] {
  const groups = new Map<string, BoardMessage[]>()
  for (const message of board) {
    const key =
      typeof message.thread_id === 'string' && message.thread_id.length > 0
        ? message.thread_id
        : `seq:${message.seq}`
    const bucket = groups.get(key)
    if (bucket === undefined) {
      groups.set(key, [message])
    } else {
      bucket.push(message)
    }
  }

  const out: ThreadGroup[] = []
  for (const [id, messages] of groups) {
    const sorted = [...messages].sort((a, b) => a.seq - b.seq)
    const answered = new Set<number>()
    for (const message of sorted) {
      if (typeof message.reply_to_seq === 'number') {
        answered.add(message.reply_to_seq)
      }
    }
    let question: BoardMessage | null = null
    for (const message of sorted) {
      if (message.kind === 'question' && !answered.has(message.seq)) {
        question = message
      }
    }
    const last = sorted[sorted.length - 1]
    out.push({
      id,
      title: bodyTitle(sorted[0]),
      messages: sorted,
      question,
      lastAt: last === undefined ? 0 : last.created_at,
    })
  }
  return out.sort((a, b) => a.lastAt - b.lastAt)
}

/** Every unanswered `question` on the board, oldest first (what you owe). */
export function pendingQuestions(board: readonly BoardMessage[]): BoardMessage[] {
  const answered = new Set<number>()
  for (const message of board) {
    if (typeof message.reply_to_seq === 'number') {
      answered.add(message.reply_to_seq)
    }
  }
  return board
    .filter((message) => message.kind === 'question' && !answered.has(message.seq))
    .sort((a, b) => a.created_at - b.created_at)
}

/** `meta_json.options` / `choices`, max 3 (the mock's three answers). */
export function decisionOptions(question: BoardMessage): string[] {
  const meta = question.meta_json
  if (!isRecord(meta)) {
    return []
  }
  const raw = meta.options ?? meta.choices
  if (!Array.isArray(raw)) {
    return []
  }
  const out: string[] = []
  for (const item of raw) {
    if (typeof item === 'string' && item.trim().length > 0) {
      out.push(item.trim())
    } else if (isRecord(item)) {
      const label = item.label ?? item.text ?? item.title ?? item.value
      if (typeof label === 'string' && label.trim().length > 0) {
        out.push(label.trim())
      }
    }
    if (out.length >= 3) {
      break
    }
  }
  return out
}

const KIND_KEYS: Record<string, MessageKey> = {
  handoff: 'chat.mainline.kind.handoff',
  question: 'chat.mainline.kind.question',
  answer: 'chat.mainline.kind.answer',
  review_result: 'chat.mainline.kind.review_result',
  review_request: 'chat.mainline.kind.review_request',
  block: 'chat.mainline.kind.block',
  unblock: 'chat.mainline.kind.unblock',
  decision: 'chat.mainline.kind.decision',
  progress: 'chat.mainline.kind.progress',
  note: 'chat.mainline.kind.note',
}

export function boardKindKey(kind: string | undefined): MessageKey {
  if (kind === undefined) {
    return 'chat.mainline.kind.note'
  }
  return KIND_KEYS[kind] ?? 'chat.mainline.kind.other'
}

/** `kind-question` / `kind-handoff` / `kind-review` — the mock's tinted tags. */
export function boardKindTone(kind: string | undefined): string {
  if (kind === 'question') {
    return 'kind-question'
  }
  if (kind === 'handoff') {
    return 'kind-handoff'
  }
  if (kind === 'review_result' || kind === 'review_request') {
    return 'kind-review'
  }
  return ''
}

/* ---------------------------------- cards --------------------------------- */

export interface BoardColumnSpec {
  id: BoardColumn
  /** `data-col` on the mock's column wrapper. */
  dom: string
  labelKey: MessageKey
}

/** The five columns of `#view-board`, in mock order (blocked = 打回). */
export const BOARD_COLUMNS: readonly BoardColumnSpec[] = [
  { id: 'todo', dom: 'todo', labelKey: 'studio.board.col.todo' },
  { id: 'doing', dom: 'doing', labelKey: 'studio.board.col.doing' },
  { id: 'review', dom: 'review', labelKey: 'studio.board.col.review' },
  { id: 'blocked', dom: 'rejected', labelKey: 'studio.board.col.blocked' },
  { id: 'done', dom: 'done', labelKey: 'studio.board.col.done' },
]

export function cardsByColumn(
  cards: readonly TeamCardView[]
): Record<BoardColumn, TeamCardView[]> {
  const out: Record<BoardColumn, TeamCardView[]> = {
    todo: [],
    doing: [],
    review: [],
    done: [],
    blocked: [],
  }
  for (const card of cards) {
    out[card.column].push(card)
  }
  return out
}

/** `kcard.warn` for rejected cards, `kcard.ok` for finished ones. */
export function cardTone(card: TeamCardView): string {
  if (card.column === 'blocked' || card.rejections > 0) {
    return 'warn'
  }
  if (card.column === 'done') {
    return 'ok'
  }
  return ''
}

/** Foot note: blocked reason / rejection count / evidence / last update. */
export function cardFootNote(card: TeamCardView, now = Date.now()): string {
  if (card.blockedReason !== null && card.blockedReason.length > 0) {
    return card.blockedReason
  }
  if (card.rejections > 0) {
    return `${card.rejections}×`
  }
  if (card.evidenceCount > 0) {
    return `${card.evidenceCount}`
  }
  return ageLabel(card.updatedAt, now)
}

/** Oldest card age in a column, used by `.col-head .age`. */
export function oldestAge(cards: readonly TeamCardView[], now = Date.now()): string | null {
  let oldest: number | null = null
  for (const card of cards) {
    if (oldest === null || card.updatedAt < oldest) {
      oldest = card.updatedAt
    }
  }
  return oldest === null ? null : ageLabel(oldest, now)
}

/* --------------------------------- members -------------------------------- */

/** Members currently doing something (the rail's 「正在工作」 list). */
export function workingMembers(members: readonly TeamMemberView[]): TeamMemberView[] {
  return members.filter((member) => member.activity !== 'idle')
}

/** Idle members copy for `.idle-row`. */
export function idleMembers(members: readonly TeamMemberView[]): TeamMemberView[] {
  return members.filter((member) => member.activity === 'idle')
}

/** `12s` / `4m` — how long the member has been in the current state. */
export function memberElapsed(member: TeamMemberView, now = Date.now()): string | null {
  if (member.lastActiveAt === null) {
    return null
  }
  return ageLabel(member.lastActiveAt, now)
}

export function roleOf(actor: string | null | undefined): RoleId | null {
  if (actor === null || actor === undefined) {
    return null
  }
  const trimmed = actor.trim()
  return isRoleId(trimmed) ? trimmed : null
}

/** Newest handoff pair on the activity stream (the rail's signature block). */
export interface HandoffPair {
  from: RoleId | null
  to: RoleId | null
  at: number
  actor: string
}

export function lastHandoff(activities: readonly LiveActivity[]): HandoffPair | null {
  for (const activity of activities) {
    if (activity.tag !== 'message') {
      continue
    }
    const detail = activity.detail ?? ''
    if (!detail.includes('→')) {
      continue
    }
    const [fromRaw, toRaw] = detail.split('→')
    return {
      from: roleOf(fromRaw?.trim() === '' ? activity.actor : fromRaw?.trim()),
      to: roleOf(toRaw?.split(/[：:]/)[0]?.trim()),
      at: activity.ts,
      actor: activity.actor,
    }
  }
  return null
}

/* ---------------------------------- merge --------------------------------- */

export type MergeTone = 'ok' | 'block'

/** The mock's two merge states: 可合并 / 阻塞. */
export function mergeTone(merge: MergeQueueView): MergeTone {
  if (merge.status === 'merged' || merge.conflictFiles.length === 0) {
    return 'ok'
  }
  return 'block'
}

export function mergeStatusKey(status: string): MessageKey {
  switch (status) {
    case 'queued':
      return 'studio.merge.status.queued'
    case 'merging':
      return 'studio.merge.status.merging'
    case 'merged':
      return 'studio.merge.status.merged'
    case 'conflict':
      return 'studio.merge.status.conflict'
    case 'failed':
      return 'studio.merge.status.failed'
    default:
      return 'studio.common.unknown'
  }
}

/* -------------------------------- dynamics -------------------------------- */

/** Activity tags the rail shows as 「正在写 / 正在检索」. */
export function activityVerbKey(activity: TeamMemberView['activity']): MessageKey {
  switch (activity) {
    case 'reading':
      return 'activity.reading'
    case 'writing':
      return 'activity.writing'
    case 'running_cmd':
      return 'activity.running_cmd'
    case 'searching':
      return 'activity.searching'
    case 'blocked':
      return 'activity.blocked'
    case 'done':
      return 'activity.done'
    default:
      return 'activity.thinking'
  }
}

/** `.tl-row .meta`: tool · duration · card, only the parts that exist. */
export function formatToolMeta(activity: LiveActivity): string {
  const parts: string[] = []
  if (activity.tool !== null && activity.tool.length > 0) {
    parts.push(activity.tool)
  }
  if (activity.durationMs !== null && Number.isFinite(activity.durationMs)) {
    parts.push(`${Math.round(activity.durationMs)}ms`)
  }
  if (activity.cardId !== null) {
    parts.push(shortId(activity.cardId, 8))
  }
  return parts.join(' · ')
}

/** Presence class for `.pt-frame .presence`: busy / blocked / idle. */
export function presenceClass(member: TeamMemberView): string {
  if (member.activity === 'blocked') {
    return 'blocked'
  }
  if (member.activity === 'idle') {
    return 'idle'
  }
  return 'busy'
}
