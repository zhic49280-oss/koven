/**
 * Round-closure data model (moved out of the retired `RunSummary.tsx`).
 *
 * The old result card is gone; its data rules are not. Everything here reads
 * `snapshot.runs` only and states what is missing as missing:
 * no summary → `null` (the card writes "no summary generated"), no files → `[]`,
 * no error code/reason → `null`. Nothing is zero-filled or synthesised.
 *
 * `ClosureCard` renders this model; `Mainline` uses `selectFinishedRun` to decide
 * whether the latest round is closed at all.
 */

import type { SnapshotRun } from '@/api/client'
import type { Card, ChatTurn } from '@/types/swarm'
import type { MessageKey } from '@/i18n/types'
import { isWorkspaceWriteTool, toolNameOf } from './toolSummary'

export const TERMINAL_PHASES = ['completed', 'interrupted', 'blocked', 'failed'] as const
export type TerminalPhase = (typeof TERMINAL_PHASES)[number]

export const PHASE_KEYS: Record<TerminalPhase, MessageKey> = {
  completed: 'chat.runSummary.phase.completed',
  interrupted: 'chat.runSummary.phase.interrupted',
  blocked: 'chat.runSummary.phase.blocked',
  failed: 'chat.runSummary.phase.failed',
}

/** Cards may come from old snapshots; unknown fields are treated as absent. */
type UnknownRecord = Record<string, unknown>

const FILE_KEYS = ['changed_files', 'files_touched'] as const
/** Flattened file field on the run row (`files`, v8); cards still only use FILE_KEYS. */
const RUN_FILE_KEYS = [...FILE_KEYS, 'files'] as const
const SUMMARY_KEYS = ['summary', 'final_summary', 'result_summary', 'outcome_summary'] as const

function asRecord(value: unknown): UnknownRecord | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as UnknownRecord)
    : null
}

function readText(record: UnknownRecord | null, keys: readonly string[]): string | null {
  if (record === null) {
    return null
  }
  for (const key of keys) {
    const value = record[key]
    if (typeof value === 'string' && value.trim().length > 0) {
      return value.trim()
    }
  }
  return null
}

function readStringList(record: UnknownRecord | null, keys: readonly string[]): string[] {
  if (record === null) {
    return []
  }
  const out: string[] = []
  for (const key of keys) {
    const value = record[key]
    if (!Array.isArray(value)) {
      continue
    }
    for (const item of value) {
      if (typeof item === 'string' && item.trim().length > 0) {
        out.push(item.trim())
      }
    }
  }
  return out
}

/** The same file may appear on the run, on several cards and in a handle: keep order, dedupe. */
function uniqueFiles(lists: readonly string[][]): string[] {
  const seen = new Set<string>()
  const files: string[] = []
  for (const list of lists) {
    for (const file of list) {
      if (!seen.has(file)) {
        seen.add(file)
        files.push(file)
      }
    }
  }
  return files
}

export function terminalPhaseOf(phase: string | undefined | null): TerminalPhase | null {
  const value = String(phase ?? '').trim().toLowerCase()
  return (TERMINAL_PHASES as readonly string[]).includes(value) ? (value as TerminalPhase) : null
}

function runClock(run: SnapshotRun): number {
  const updated = typeof run.updated_at === 'number' ? run.updated_at : 0
  const created = typeof run.created_at === 'number' ? run.created_at : 0
  return Math.max(updated, created)
}

/** The session's most recent round; while it is still running no closure card is shown. */
export function selectFinishedRun(runs: readonly SnapshotRun[]): SnapshotRun | null {
  let latest: SnapshotRun | null = null
  for (const run of runs) {
    if (latest === null || runClock(run) >= runClock(latest)) {
      latest = run
    }
  }
  return latest !== null && terminalPhaseOf(latest.phase) !== null ? latest : null
}

function cardsOf(run: SnapshotRun): Card[] {
  const cards: Card[] = []
  for (const wave of run.waves ?? []) {
    for (const card of wave.cards ?? []) {
      cards.push(card)
    }
  }
  return cards
}

function cardFiles(card: Card): string[] {
  const record = card as unknown as UnknownRecord
  const handle = asRecord(record.handle_json)
  return [...readStringList(record, FILE_KEYS), ...readStringList(handle, FILE_KEYS)]
}

function cardEvidenceCount(card: Card): number {
  const record = card as unknown as UnknownRecord
  const direct = record.evidence_count
  if (typeof direct === 'number' && Number.isFinite(direct)) {
    return Math.max(0, Math.round(direct))
  }
  const handle = asRecord(record.handle_json)
  const fromHandle = handle?.evidence_count
  if (typeof fromHandle === 'number' && Number.isFinite(fromHandle)) {
    return Math.max(0, Math.round(fromHandle))
  }
  return 0
}

/** Parse a JSON-text field from the backend (v8 `summary_json` is a string). Bad JSON → null. */
function parseJsonRecord(value: unknown): UnknownRecord | null {
  if (typeof value !== 'string' || value.trim() === '') {
    return null
  }
  try {
    return asRecord(JSON.parse(value))
  } catch {
    return null
  }
}

function summaryRecordOf(run: SnapshotRun): UnknownRecord | null {
  // The snapshot now flattens `summary/files/error_code`; `summary_json` is the old-backend fallback.
  return parseJsonRecord((run as unknown as UnknownRecord).summary_json)
}

function runConclusion(run: SnapshotRun): string | null {
  const record = run as unknown as UnknownRecord
  const summary = summaryRecordOf(run)
  const direct = readText(record, SUMMARY_KEYS) ?? readText(summary, SUMMARY_KEYS)
  if (direct !== null) {
    return direct
  }
  // Tolerate a `result: { summary }` shape; absent stays absent.
  return readText(asRecord(record.result), ['summary', 'message', 'conclusion'])
}

function runFiles(run: SnapshotRun, cards: readonly Card[]): string[] {
  const record = run as unknown as UnknownRecord
  const summary = summaryRecordOf(run)
  return uniqueFiles([
    readStringList(record, RUN_FILE_KEYS),
    readStringList(summary, RUN_FILE_KEYS),
    ...cards.map(cardFiles),
  ])
}

function runError(
  run: SnapshotRun,
  cards: readonly Card[]
): { code: string | null; reason: string | null } {
  const record = run as unknown as UnknownRecord
  const summary = summaryRecordOf(run)
  const errorRecord = asRecord(record.error)
  let code = readText(record, ['error_code', 'failure_code', 'blocked_code']) ?? readText(summary, ['error_code'])
  let reason = readText(record, ['error_message', 'blocked_reason', 'failure_reason', 'error'])
  if (errorRecord !== null) {
    code = code ?? readText(errorRecord, ['code', 'error_code'])
    reason = reason ?? readText(errorRecord, ['message', 'detail', 'reason'])
  }
  if (reason === null) {
    // No reason on the run: fall back to the card's real blocked / rejection reason.
    for (const card of cards) {
      const cardReason = readText(card as unknown as UnknownRecord, [
        'blocked_reason',
        'last_rejection_reason',
      ])
      if (cardReason !== null) {
        reason = cardReason
        break
      }
    }
  }
  return { code, reason }
}

export interface RunSummaryData {
  phase: TerminalPhase
  /** null = the snapshot has no summary field (the card says "no summary generated"). */
  conclusion: string | null
  files: string[]
  evidenceCount: number
  errorCode: string | null
  errorReason: string | null
}

/** Minimal shape of a live tool log (`ToolLogView` compatible; tests only need these two). */
export interface RoundToolLog {
  tool: string
  cardId: string | null
}

/**
 * Did this round actually write (write/edit/delete a file or run a command)?
 *
 * Both sources only count records that belong to this round; missing ownership is
 * never counted:
 * - `chat_turns`: only turns whose `run_id` equals this run's id;
 * - live tool logs: only entries whose `cardId` is one of this run's cards.
 */
export function runHasWorkspaceWrites(
  run: SnapshotRun,
  messages: readonly ChatTurn[],
  toolLogs: readonly RoundToolLog[]
): boolean {
  const runId = String(run.id ?? '')
  if (runId.length > 0) {
    for (const turn of messages) {
      if (String(turn.run_id ?? '') !== runId) {
        continue
      }
      for (const call of turn.tool_calls_json ?? []) {
        if (isWorkspaceWriteTool(toolNameOf(call))) {
          return true
        }
      }
    }
  }

  const cardIds = new Set(cardsOf(run).map((card) => String(card.id)))
  for (const log of toolLogs) {
    if (log.cardId === null || !cardIds.has(String(log.cardId))) {
      continue
    }
    if (isWorkspaceWriteTool(log.tool)) {
      return true
    }
  }
  return false
}

export function summarizeRun(run: SnapshotRun): RunSummaryData | null {
  const phase = terminalPhaseOf(run.phase)
  if (phase === null) {
    return null
  }
  const cards = cardsOf(run)
  const evidenceCount = cards.reduce((sum, card) => sum + cardEvidenceCount(card), 0)
  const failure = phase === 'completed' ? { code: null, reason: null } : runError(run, cards)
  return {
    phase,
    conclusion: runConclusion(run),
    files: runFiles(run, cards),
    evidenceCount,
    errorCode: failure.code,
    errorReason: failure.reason,
  }
}
