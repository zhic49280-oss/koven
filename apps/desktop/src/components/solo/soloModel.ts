/**
 * Solo space (W2) — pure data shaping for the daily workspace.
 *
 * Everything here reads real snapshot fields and returns *what can be shown*:
 * missing values stay `null` (the side card hides the row) instead of being
 * padded with zeros. No network, no store writes, so it is directly testable
 * without a DOM.
 *
 * Path collection mirrors `components/chat/Mainline.tsx` (`countFiles`) because
 * that helper is not exported; when chat exposes it, W4 should drop this copy.
 */

import type { MessageKey, Locale } from '@/i18n/types'
import type { SnapshotAnchorOverview } from '@/api/client'
import type { SessionUsage } from '@/components/chat/chatApi'
import { setDraft } from '@/components/chat/drafts'
import type { DraftMap } from '@/components/chat/drafts'
import type { ChatTurn } from '@/types/swarm'
import type { MemoryItem, SessionMemory } from '@/stores/workspaceStore'

/* --------------------------------- summary -------------------------------- */

export interface SoloSummary {
  /** Sum of `tool_calls_json` rows across the session's turns. */
  calls: number
  /** Distinct target paths mentioned by tool arguments; `null` when none. */
  files: number | null
  /** Real context usage from `GET /sessions/{id}/usage`; `null` when unknown. */
  tokens: number | null
}

export const EMPTY_SUMMARY: SoloSummary = { calls: 0, files: null, tokens: null }

/** At least one real number exists → the summary block may render. */
export function hasSummary(summary: SoloSummary): boolean {
  return summary.calls > 0 || summary.files !== null || summary.tokens !== null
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

/**
 * Calls / touched files / context tokens for the active session.
 * `usage` is passed in (the component fetches it) so this stays pure.
 */
export function summarizeSession(
  messages: readonly ChatTurn[],
  usage: SessionUsage | null
): SoloSummary {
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

/* ------------------------------ recent files ------------------------------ */

export type SoloAnchorTone = 'fresh' | 'stale' | 'missing' | 'unknown'

export interface SoloAnchorRow {
  path: string
  status: SoloAnchorTone
}

export interface AnchorStatusView {
  key: MessageKey
  tone: SoloAnchorTone
}

const ANCHOR_STATUS: Record<SoloAnchorTone, AnchorStatusView> = {
  fresh: { key: 'solo.file.fresh', tone: 'fresh' },
  stale: { key: 'solo.file.stale', tone: 'stale' },
  missing: { key: 'solo.file.missing', tone: 'missing' },
  unknown: { key: 'solo.file.unknown', tone: 'unknown' },
}

/** Raw `anchors[].status` → display view; unknown values never become "fresh". */
export function anchorStatus(status: string): AnchorStatusView {
  const tone = status.trim().toLowerCase()
  if (tone === 'fresh' || tone === 'stale' || tone === 'missing') {
    return ANCHOR_STATUS[tone]
  }
  return ANCHOR_STATUS.unknown
}

/** Unique target paths in snapshot order (the contract carries no timestamps). */
export function recentFiles(anchors: SnapshotAnchorOverview | null, limit = 6): SoloAnchorRow[] {
  if (anchors === null || !Array.isArray(anchors.items)) {
    return []
  }
  const seen = new Set<string>()
  const rows: SoloAnchorRow[] = []
  for (const item of anchors.items) {
    const path = (item.target_path ?? '').trim()
    if (path.length === 0 || seen.has(path)) {
      continue
    }
    seen.add(path)
    rows.push({ path, status: anchorStatus(item.status ?? '').tone })
    if (rows.length >= limit) {
      break
    }
  }
  return rows
}

/** Unique file count for the section header (same dedupe as `recentFiles`). */
export function anchorCount(anchors: SnapshotAnchorOverview | null): number {
  if (anchors === null || !Array.isArray(anchors.items)) {
    return 0
  }
  const seen = new Set<string>()
  for (const item of anchors.items) {
    const path = (item.target_path ?? '').trim()
    if (path.length > 0) {
      seen.add(path)
    }
  }
  return seen.size
}

/* --------------------------------- memory --------------------------------- */

export const MEMORY_PARTITIONS = [
  'pinned_fact',
  'decision',
  'open_question',
  'evidence_ledger',
] as const

const MEMORY_LABEL: Record<string, MessageKey> = {
  pinned_fact: 'solo.mem.pinned_fact',
  decision: 'solo.mem.decision',
  open_question: 'solo.mem.open_question',
  evidence_ledger: 'solo.mem.evidence_ledger',
}

export interface MemoryPartitionView {
  partition: string
  /** `null` for partitions this build does not know (label falls back to the key). */
  labelKey: MessageKey | null
  items: MemoryItem[]
}

function liveItems(items: readonly MemoryItem[]): MemoryItem[] {
  return items.filter((item) => item.status !== 'superseded')
}

/**
 * Four known partitions first (in product order), then any extra partition the
 * backend adds. Superseded rows are retired and not shown.
 */
export function memoryPartitions(memory: SessionMemory): MemoryPartitionView[] {
  const views: MemoryPartitionView[] = []
  const seen = new Set<string>()
  for (const partition of MEMORY_PARTITIONS) {
    seen.add(partition)
    const items = liveItems(memory[partition] ?? [])
    if (items.length > 0) {
      views.push({ partition, labelKey: MEMORY_LABEL[partition] ?? null, items })
    }
  }
  for (const [partition, items] of Object.entries(memory)) {
    if (seen.has(partition)) {
      continue
    }
    const live = liveItems(items ?? [])
    if (live.length > 0) {
      views.push({ partition, labelKey: MEMORY_LABEL[partition] ?? null, items: live })
    }
  }
  return views
}

export function memoryCount(memory: SessionMemory): number {
  return memoryPartitions(memory).reduce((sum, view) => sum + view.items.length, 0)
}

/* ---------------------------------- date ---------------------------------- */

/**
 * `12月6日 星期日` / `December 6, Sunday`.
 * Built from Intl parts (no hardcoded month names) with one space before the
 * weekday when the locale does not provide its own separator.
 */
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

/* ------------------------------- suggestions ------------------------------- */

/** Chips only fill the composer; they must not claim any file was read. */
export const SOLO_SUGGESTION_KEYS: ReadonlyArray<MessageKey> = [
  'solo.suggest.plan',
  'solo.suggest.review',
  'solo.suggest.report',
]

/**
 * The suggestion chip writes the prompt into the session's composer draft.
 * Kept pure so the chip → composer prefill path is asserted in tests without
 * a browser (the click handler is a single call to this function).
 */
export function prefillSuggestion(
  drafts: DraftMap,
  sessionId: string | null,
  prompt: string
): DraftMap {
  return setDraft(drafts, sessionId, prompt)
}
