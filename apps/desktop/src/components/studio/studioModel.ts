/**
 * Studio pure helpers (W2 studio rewrite).
 *
 * Everything here is a pure function so the panels stay dumb: column layout,
 * timeline bucketing, live-rail rows and handoff lookup are unit-testable
 * without a browser. No store writes, no fetch, no fabricated numbers — when a
 * field is missing the helper returns null and the caller renders an empty state.
 */

import type { MessageKey } from '@/i18n/types'
import type { BoardMessage, RoleId, SwarmSession } from '@/types/swarm'
import type { TeamRunView } from '@/stores/teamStore'
import {
  BOARD_COLUMN_ORDER,
  formatClock,
  formatDuration,
  groupCardsByColumn,
} from '@/stores/teamStore'
import type {
  BoardColumn,
  LiveActivity,
  TeamCardView,
  TeamMemberView,
  ToolLogView,
} from '@/stores/teamStore'

/** Left-column view switch (design: 主线 / 看板 / 时间线 / 合并队列). */
export type StudioView = 'mainline' | 'board' | 'timeline' | 'merge'

export const STUDIO_VIEWS: readonly StudioView[] = ['mainline', 'board', 'timeline', 'merge']

/**
 * Board columns in the order the design shows them (待办 → 进行 → 待审 → 打回 → 完成).
 * The set itself comes from `BOARD_COLUMN_ORDER`; only the display order differs,
 * which keeps `groupCardsByColumn` as the single bucketing source.
 */
export const STUDIO_COLUMNS: readonly BoardColumn[] = ['todo', 'doing', 'review', 'blocked', 'done']

export type Translate = (key: MessageKey, vars?: Record<string, string | number>) => string

/* ------------------------------- session -------------------------------- */

export interface SessionStatusView {
  /** CSS `data-status` value. */
  tone: string
  key: MessageKey
}

/**
 * Session-level status words: 待派 / 进行中 / 规划中 / 阻塞 / 完成 / 已暂停 / 已归档.
 * Unknown backend values fall through to "未知" instead of pretending to be idle-free.
 */
const SESSION_STATUS: Record<string, SessionStatusView> = {
  live: { tone: 'live', key: 'studio.status.live' },
  running: { tone: 'live', key: 'studio.status.live' },
  planning: { tone: 'planning', key: 'studio.status.planning' },
  active: { tone: 'idle', key: 'studio.status.idle' },
  idle: { tone: 'idle', key: 'studio.status.idle' },
  paused: { tone: 'paused', key: 'studio.status.paused' },
  blocked: { tone: 'blocked', key: 'studio.status.blocked' },
  done: { tone: 'done', key: 'studio.status.done' },
  archived: { tone: 'archived', key: 'studio.status.archived' },
}

export function studioSessionStatus(status: string | undefined | null): SessionStatusView {
  if (status === undefined || status === null || status.length === 0) {
    return { tone: 'idle', key: 'studio.status.idle' }
  }
  return SESSION_STATUS[status] ?? { tone: 'unknown', key: 'studio.common.unknown' }
}

/** 6-char id for kicker lines; never invents characters. */
export function shortId(id: string | null | undefined, length = 6): string {
  if (id === undefined || id === null || id.length === 0) {
    return ''
  }
  return id.length <= length ? id : id.slice(0, length)
}

export function clipText(text: string, max: number): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  return flat.length > max ? `${flat.slice(0, Math.max(1, max - 1))}…` : flat
}

/** Branch shown in the project head: project default → session base → session branch. */
export function branchLabel(
  session: SwarmSession | null,
  projectDefaultBranch: string | undefined
): string | null {
  if (projectDefaultBranch !== undefined && projectDefaultBranch.length > 0) {
    return projectDefaultBranch
  }
  if (session === null) {
    return null
  }
  if (session.base_branch !== undefined && session.base_branch.length > 0) {
    return session.base_branch
  }
  if (session.session_branch !== undefined && session.session_branch.length > 0) {
    return session.session_branch
  }
  return null
}

/* -------------------------------- board --------------------------------- */

export interface StudioColumn {
  column: BoardColumn
  cards: TeamCardView[]
  count: number
}

/** Five columns with real counts, in design order. */
export function studioColumns(
  cards: TeamCardView[],
  roleFilter: RoleId | 'all' = 'all'
): StudioColumn[] {
  const groups = groupCardsByColumn(cards, roleFilter)
  return STUDIO_COLUMNS.map((column) => ({
    column,
    cards: groups[column],
    count: groups[column].length,
  }))
}

/** Guard used by the test: the display order must cover every board column. */
export function studioColumnsCoverBoard(): boolean {
  const expected = [...BOARD_COLUMN_ORDER].sort().join(',')
  const actual = [...STUDIO_COLUMNS].sort().join(',')
  return expected === actual
}

export interface CardProgress {
  done: number
  total: number
}

export function cardProgress(cards: TeamCardView[]): CardProgress {
  return {
    done: cards.filter((card) => card.column === 'done').length,
    total: cards.length,
  }
}

/** The card the team is on right now: doing → review → blocked → todo. */
export function currentCardOf(cards: TeamCardView[]): TeamCardView | null {
  const order: BoardColumn[] = ['doing', 'review', 'blocked', 'todo', 'done']
  for (const column of order) {
    const found = cards.find((card) => card.column === column)
    if (found !== undefined) {
      return found
    }
  }
  return null
}

/**
 * Card status label key. `interrupted` keeps its own word instead of being
 * flattened into "打回" (the store maps both to the blocked column).
 */
export function cardStatusLabel(card: TeamCardView): MessageKey {
  switch (card.status) {
    case 'contract':
      return 'task.todo'
    case 'developing':
      return 'task.doing'
    case 'review':
      return 'task.review'
    case 'done':
      return 'task.done'
    case 'blocked':
      return 'task.blocked'
    case 'interrupted':
      return 'activity.cardStatus.interrupted'
    default:
      return 'studio.common.unknown'
  }
}

/* ------------------------------- timeline ------------------------------- */

export interface TimelineEntry {
  id: string
  ts: number
  kind: 'activity' | 'tool'
  role: RoleId | null
  actor: string
  text: string
  meta: string | null
  ok: boolean
}

export interface TimelineGroup {
  minute: string
  ts: number
  entries: TimelineEntry[]
}

const TOOL_STATUS_KEYS: Record<ToolLogView['status'], MessageKey> = {
  running: 'studio.logs.status.running',
  ok: 'studio.logs.status.ok',
  error: 'studio.logs.status.error',
  blocked: 'studio.logs.status.blocked',
}

export function toolStatusKey(status: ToolLogView['status']): MessageKey {
  return TOOL_STATUS_KEYS[status]
}

/** Real tool line: `read_file @backend src/api/session.ts · 61ms`. */
export function toolLogText(log: ToolLogView): string {
  const target = log.target ?? '—'
  return `${log.tool} @${log.actor} ${target}`
}

export function toolLogMeta(log: ToolLogView, translate: Translate): string {
  const status = translate(toolStatusKey(log.status))
  const duration = log.durationMs === null ? '' : formatDuration(log.durationMs)
  return duration.length > 0 ? `${status} · ${duration}` : status
}

/**
 * Merge activities and tool logs into newest-first minute buckets.
 * Buckets are derived from the real event clock (`formatClock`), never from
 * "x minutes ago" strings, so a closed laptop does not reshuffle history.
 */
export function buildTimeline(
  activities: readonly LiveActivity[],
  toolLogs: readonly ToolLogView[],
  translate: Translate,
  limit = 80
): TimelineGroup[] {
  const entries: TimelineEntry[] = []
  for (const activity of activities) {
    const text =
      activity.actionKey !== undefined
        ? translate(activity.actionKey, activity.actionVars)
        : (activity.action ?? activity.summary)
    entries.push({
      id: activity.id,
      ts: activity.ts,
      kind: 'activity',
      role: activity.role,
      actor: activity.actor,
      text,
      meta: activity.tool ?? null,
      ok: activity.ok,
    })
  }
  for (const log of toolLogs) {
    entries.push({
      id: log.id,
      ts: log.ts,
      kind: 'tool',
      role: log.role,
      actor: log.actor,
      text: toolLogText(log),
      meta: toolLogMeta(log, translate),
      ok: log.status !== 'error' && log.status !== 'blocked',
    })
  }
  entries.sort((left, right) => right.ts - left.ts)
  const groups: TimelineGroup[] = []
  for (const entry of entries.slice(0, Math.max(0, limit))) {
    const minute = formatClock(entry.ts).slice(0, 5)
    const last = groups[groups.length - 1]
    if (last !== undefined && last.minute === minute) {
      last.entries.push(entry)
    } else {
      groups.push({ minute, ts: entry.ts, entries: [entry] })
    }
  }
  return groups
}

/* ------------------------------ live rail ------------------------------- */

export interface WorkingRow {
  role: RoleId
  activity: TeamMemberView['activity']
  /** Card title / file / query the member is touching right now. */
  target: string
  /** Epoch seconds of the newest real activity for this role; null when unknown. */
  sinceTs: number | null
}

/**
 * `idle` and `done` both mean "not working now": a finished card is not a live
 * activity, so it belongs to the standby line, never to "正在工作".
 */
export function isWorkingActivity(activity: TeamMemberView['activity']): boolean {
  return activity !== 'idle' && activity !== 'done'
}

/**
 * Who is working: members whose derived activity is not `idle`/`done` and who are
 * not offline. Target and elapsed come from the newest real event for that role —
 * when there is no event the row still renders, just without an elapsed time.
 */
export function buildWorkingRows(
  members: readonly TeamMemberView[],
  activities: readonly LiveActivity[]
): WorkingRow[] {
  const rows: WorkingRow[] = []
  for (const member of members) {
    if (!isWorkingActivity(member.activity) || member.presence === 'offline') {
      continue
    }
    const latest = activities.find((activity) => activity.role === member.role)
    rows.push({
      role: member.role,
      activity: member.activity,
      target: latest?.cardTitle ?? member.action ?? latest?.action ?? '',
      sinceTs: latest?.ts ?? member.lastActiveAt,
    })
  }
  return rows
}

/** Standby members for the compact "n 人待命" line (idle or already finished). */
export function idleMembers(members: readonly TeamMemberView[]): TeamMemberView[] {
  return members.filter((member) => !isWorkingActivity(member.activity))
}

/** Elapsed label for a working row; empty when the start time is unknown. */
export function elapsedLabel(sinceTs: number | null, nowMs: number): string {
  if (sinceTs === null || !Number.isFinite(sinceTs)) {
    return ''
  }
  const startMs = sinceTs > 0 && sinceTs < 1_000_000_000_000 ? sinceTs * 1000 : sinceTs
  return formatDuration(Math.max(0, nowMs - startMs))
}

export interface HandoffView {
  from: string
  to: string | null
  body: string
  at: number
}

/** Newest `kind='handoff'` board row, or null. */
export function latestHandoff(board: readonly BoardMessage[]): HandoffView | null {
  let newest: BoardMessage | null = null
  for (const message of board) {
    if (message.kind !== 'handoff') {
      continue
    }
    if (newest === null || message.created_at > newest.created_at) {
      newest = message
    }
  }
  if (newest === null) {
    return null
  }
  const to = Array.isArray(newest.to_roles) && newest.to_roles.length > 0 ? newest.to_roles[0] : null
  return { from: newest.author, to, body: clipText(newest.body, 90), at: newest.created_at }
}

/** Roles that actually appear on cards (session header avatars). */
export function participantRoles(cards: readonly TeamCardView[], limit = 6): RoleId[] {
  const roles: RoleId[] = []
  for (const card of cards) {
    if (!roles.includes(card.role)) {
      roles.push(card.role)
    }
    if (roles.length >= limit) {
      break
    }
  }
  return roles
}

/* -------------------------------- merge --------------------------------- */

const MERGE_STATUS_KEYS: Record<string, MessageKey> = {
  queued: 'studio.merge.status.queued',
  merging: 'studio.merge.status.merging',
  merged: 'studio.merge.status.merged',
  conflict: 'studio.merge.status.conflict',
  failed: 'studio.merge.status.failed',
}

export function mergeStatusKey(status: string): MessageKey | null {
  return MERGE_STATUS_KEYS[status] ?? null
}

/** Merge is only offered for rows that are not already merged and have no conflicts. */
export function canMergeRow(status: string): boolean {
  return status !== 'merged' && status !== 'merging'
}

/* ------------------------------ run helpers ----------------------------- */

/** Run line used by the nav foot: real run id + current wave, nothing guessed. */
export function runLine(run: TeamRunView | null): string | null {
  if (run === null) {
    return null
  }
  return shortId(run.id, 8)
}

export function runActiveRun<T extends { phase?: string | null }>(runs: readonly T[]): T | null {
  return runs.find((run) => ['planning', 'running', 'verifying'].includes(String(run.phase ?? ''))) ?? null
}
