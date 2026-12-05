/**
 * Chat turn model (W1 chat rewrite).
 *
 * Pure logic moved out of the old `TranscriptFeed.tsx` so the new `Mainline`
 * renderer and the legacy wrapper can share it without an import cycle.
 * Nothing here touches network or store state except the two retry helpers,
 * which keep their original behaviour (`POST /turns` + snapshot reload).
 */

import type { ChatTurn, ChatTurnSegments, CardRejection } from '@/types/swarm'
import { fetchSessionSnapshot } from '@/api/client'
import { workspaceStore } from '@/stores/workspaceStore'
import { buildTurnBody, sendTurn } from './chatApi'
import type { TurnBody } from './chatApi'
import { relativeTime } from '@/components/sidebar/format'
import type { MessageKey } from '@/i18n/types'
import { messageAttachmentItems } from './attachmentItems'

export interface ToolCallView {
  key: string
  name: string
  status: string
  payload: Record<string, unknown>
}

function pickString(row: Record<string, unknown>, keys: string[]): string {
  for (const key of keys) {
    const value = row[key]
    if (typeof value === 'string' && value.length > 0) {
      return value
    }
  }
  return ''
}

/** Narrow `tool_calls_json` (backend fields are still loose); missing names stay neutral. */
export function summarizeToolCalls(raw: Array<Record<string, unknown>> | undefined): ToolCallView[] {
  if (!Array.isArray(raw)) {
    return []
  }
  return raw.map((row, index) => {
    const id = pickString(row, ['id', 'tool_call_id', 'call_id'])
    return {
      key: id.length > 0 ? id : `tool-${String(index)}`,
      name: pickString(row, ['name', 'tool_name', 'tool']) || 'tool',
      status: pickString(row, ['status', 'state']) || 'done',
      payload: row,
    }
  })
}

/**
 * A turn's render segments: text blocks and tool groups in real order.
 *
 * New rows carry `chat_turns.segments_json`
 * (`[{"kind":"text","text":...},{"kind":"tool","name":...,"call_id":...}]`).
 * Rows written before that column exist fall back to "text first, all tools
 * collapsed after it".
 */
export type TurnBlock =
  | { kind: 'text'; key: string; content: string }
  | { kind: 'tools'; key: string; tools: ToolCallView[] }

export type TurnSegment =
  | { kind: 'text'; text: string }
  | { kind: 'tool'; name: string; call_id: string }

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function normalizeSegment(value: unknown): TurnSegment | null {
  if (!isRecord(value)) {
    return null
  }
  const kind = typeof value.kind === 'string' ? value.kind.trim().toLowerCase() : ''
  if (kind === 'text') {
    const text = typeof value.text === 'string' ? value.text : ''
    // Whitespace-only text produces no segment: two tool calls separated by an
    // empty text block must stay in one group.
    return text.trim().length > 0 ? { kind: 'text', text } : null
  }
  if (kind === 'tool') {
    const name = typeof value.name === 'string' ? value.name.trim() : ''
    if (name.length === 0) {
      return null
    }
    const callId = typeof value.call_id === 'string' ? value.call_id.trim() : ''
    return { kind: 'tool', name, call_id: callId }
  }
  return null
}

/**
 * `segments_json` adapter: array or JSON string both accepted; missing, empty
 * or broken values return `[]` so callers fall back to the legacy layout and
 * never blank out a turn.
 */
export function parseTurnSegments(value: unknown): TurnSegment[] {
  let raw = value
  if (typeof raw === 'string') {
    if (raw.trim().length === 0) {
      return []
    }
    try {
      raw = JSON.parse(raw) as unknown
    } catch {
      return []
    }
  }
  if (!Array.isArray(raw)) {
    return []
  }
  const segments: TurnSegment[] = []
  for (const item of raw) {
    const segment = normalizeSegment(item)
    if (segment !== null) {
      segments.push(segment)
    }
  }
  return segments
}

type TurnBlockSource = Pick<ChatTurn, 'id' | 'content' | 'tool_calls_json'> & ChatTurnSegments

function legacyTurnBlocks(turn: TurnBlockSource): TurnBlock[] {
  const blocks: TurnBlock[] = []
  if (turn.content.length > 0) {
    blocks.push({ kind: 'text', key: `${turn.id}:text`, content: turn.content })
  }
  const tools = summarizeToolCalls(turn.tool_calls_json)
  if (tools.length > 0) {
    blocks.push({ kind: 'tools', key: `${turn.id}:tools`, tools })
  }
  return blocks
}

export function buildTurnBlocks(turn: TurnBlockSource): TurnBlock[] {
  const segments = parseTurnSegments(turn.segments_json ?? turn.segments)
  if (segments.length === 0) {
    return legacyTurnBlocks(turn)
  }

  // Segments only carry name/call_id; reuse the flat tool_calls_json details
  // (status, arguments) when the call ids match.
  const detailsByCallId = new Map<string, ToolCallView>()
  for (const tool of summarizeToolCalls(turn.tool_calls_json)) {
    detailsByCallId.set(tool.key, tool)
  }

  const blocks: TurnBlock[] = []
  let pending: ToolCallView[] = []
  const flushTools = (): void => {
    if (pending.length === 0) {
      return
    }
    blocks.push({
      kind: 'tools',
      key: `${turn.id}:segtools${String(blocks.length)}`,
      tools: pending,
    })
    pending = []
  }

  segments.forEach((segment, index) => {
    if (segment.kind === 'text') {
      flushTools()
      blocks.push({
        kind: 'text',
        key: `${turn.id}:segtext${String(index)}`,
        content: segment.text,
      })
      return
    }
    const detail = segment.call_id.length > 0 ? detailsByCallId.get(segment.call_id) : undefined
    pending.push({
      key: segment.call_id.length > 0 ? segment.call_id : `tool-seg-${String(index)}`,
      name: segment.name,
      status: detail?.status ?? 'done',
      payload:
        detail?.payload ??
        ({ kind: 'tool', name: segment.name, ...(segment.call_id ? { call_id: segment.call_id } : {}) } as Record<
          string,
          unknown
        >),
    })
  })
  flushTools()

  // Defense: segments exist but no text block — never lose the real body.
  if (turn.content.length > 0 && !blocks.some((block) => block.kind === 'text')) {
    blocks.unshift({ kind: 'text', key: `${turn.id}:text`, content: turn.content })
  }
  return blocks
}

/** Backend timestamps are Unix seconds; the renderer works in milliseconds. */
function timeMillis(timestamp: number): number {
  return timestamp > 0 && timestamp < 1_000_000_000_000 ? timestamp * 1000 : timestamp
}

export interface MessageTimeLabel {
  key: MessageKey
  vars: Record<string, string>
}

/**
 * Message time grading:
 * - within an hour → relative (`8 minutes ago`);
 * - same day → `14:32`;
 * - yesterday → `yesterday 14:32`;
 * - older → `10-03 14:32`.
 */
export function messageTimestampLabel(timestamp: number, now = Date.now()): MessageTimeLabel {
  const millis = timeMillis(timestamp)
  const ageMs = Math.max(0, now - millis)
  if (ageMs < 60 * 60 * 1000) {
    const rel = relativeTime(timestamp, now)
    return { key: rel.key, vars: rel.vars }
  }
  const date = new Date(millis)
  const pad = (value: number): string => String(value).padStart(2, '0')
  const clock = `${pad(date.getHours())}:${pad(date.getMinutes())}`
  const today = new Date(now)
  const startOfToday = new Date(today.getFullYear(), today.getMonth(), today.getDate()).getTime()
  if (millis >= startOfToday) {
    return { key: 'chat.time.clock', vars: { time: clock } }
  }
  if (millis >= startOfToday - 24 * 60 * 60 * 1000) {
    return { key: 'chat.time.yesterday', vars: { time: clock } }
  }
  return {
    key: 'chat.time.date',
    vars: { date: `${pad(date.getMonth() + 1)}-${pad(date.getDate())}`, time: clock },
  }
}

/* ------------------------------ failed rounds ------------------------------ */

export interface TurnFailure {
  code: string
  reasonKey: MessageKey
}

const FAILED_STATUSES: ReadonlySet<string> = new Set(['error', 'failed', 'fail', 'blocked'])

const CODE_REASON_KEYS: Record<string, MessageKey> = {
  CONTEXT_WINDOW_EXCEEDED: 'chat.fail.contextWindow',
  AUTH_FAILED: 'chat.fail.auth',
  INVALID_API_KEY: 'chat.fail.auth',
  UNAUTHORIZED: 'chat.fail.auth',
  NETWORK_TIMEOUT: 'chat.fail.network',
  NETWORK_ERROR: 'chat.fail.network',
  CONNECTION_ERROR: 'chat.fail.network',
  RATE_LIMIT: 'chat.fail.rateLimit',
  RATE_LIMITED: 'chat.fail.rateLimit',
  BRAIN_ERROR: 'chat.fail.brain',
  INVALID_TOOL_CALL: 'chat.fail.tool',
  GUARDRAIL: 'chat.fail.guardrail',
  GATE_BLOCKED: 'chat.fail.blocked',
  MAX_TURNS: 'chat.fail.maxTurns',
}

/*
 * Exact sentences the backend writes into `chat_turns.content` when a round
 * dies. Escaped so the i18n gate does not read backend protocol text as UI copy.
 */
const OVERFLOW_MARKER = '\u8d85\u51fa\u6a21\u578b\u4e0a\u4e0b\u6587\u7a97\u53e3'
const NO_BODY_MARKER = '\u672c\u8f6e\u6ca1\u6709\u751f\u6210\u6b63\u6587'
const BLOCKED_MARKER = /^\s*\[blocked:\s*([A-Za-z0-9_]+)\]/m
const EMPTY_TURN_MARKER = /^\s*\[(error|max_turns|guardrail|stop)\]/m
const EMPTY_TURN_CODES: Record<string, string> = {
  max_turns: 'MAX_TURNS',
  guardrail: 'GUARDRAIL',
}

function failureReasonFor(code: string, status: string): MessageKey {
  const byCode = CODE_REASON_KEYS[code]
  if (byCode !== undefined) {
    return byCode
  }
  if (status === 'blocked') {
    return 'chat.fail.blocked'
  }
  return code.length > 0 ? 'chat.fail.unknown' : 'chat.fail.noReply'
}

/** Missing fields mean success: a normal turn never gets a failure bar. */
export function turnFailureOf(turn: ChatTurn): TurnFailure | null {
  const record = turn as unknown as Record<string, unknown>
  const status = typeof record.status === 'string' ? record.status.trim().toLowerCase() : ''
  const codeField =
    typeof record.error_code === 'string' ? record.error_code.trim().toUpperCase() : ''
  if (FAILED_STATUSES.has(status) || codeField.length > 0) {
    return { code: codeField, reasonKey: failureReasonFor(codeField, status) }
  }

  // User text can quote anything; only model output is inspected for markers.
  if (turn.role === 'user') {
    return null
  }
  const content = turn.content ?? ''
  if (content.includes(OVERFLOW_MARKER)) {
    return { code: 'CONTEXT_WINDOW_EXCEEDED', reasonKey: 'chat.fail.contextWindow' }
  }
  const blocked = BLOCKED_MARKER.exec(content)
  if (blocked !== null) {
    return { code: (blocked[1] ?? '').toUpperCase(), reasonKey: failureReasonFor(blocked[1] ?? '', 'blocked') }
  }
  const empty = EMPTY_TURN_MARKER.exec(content)
  if (empty !== null && content.includes(NO_BODY_MARKER)) {
    const code = EMPTY_TURN_CODES[empty[1] ?? ''] ?? ''
    return { code, reasonKey: failureReasonFor(code, '') }
  }
  return null
}

/** The user turn to resend: the failed turn itself when it is a user message, else nearest previous one. */
export function retrySourceFor(messages: readonly ChatTurn[], index: number): ChatTurn | null {
  for (let cursor = Math.min(index, messages.length - 1); cursor >= 0; cursor -= 1) {
    const candidate = messages[cursor]
    if (candidate === undefined) {
      continue
    }
    if (candidate.role === 'user' && candidate.content.trim().length > 0) {
      return candidate
    }
  }
  return null
}

export type RetrySend = (sessionId: string, body: TurnBody) => Promise<unknown>

async function reloadActiveSession(sessionId: string): Promise<void> {
  if (workspaceStore.getState().activeSessionId !== sessionId) {
    return
  }
  const snapshot = await fetchSessionSnapshot(sessionId)
  workspaceStore.hydrateSnapshot(snapshot)
}

/**
 * Resend the user content behind a failed round through the normal send
 * endpoint. No local optimistic bubble: the feed reloads from the snapshot.
 */
export async function retryTurnFor(
  source: ChatTurn,
  deps: { send?: RetrySend; reload?: (sessionId: string) => Promise<void> } = {}
): Promise<void> {
  const sessionId = source.session_id.trim()
  if (sessionId.length === 0) {
    throw new Error('retry needs a session id')
  }
  const send = deps.send ?? sendTurn
  const reload = deps.reload ?? reloadActiveSession
  await send(sessionId, buildTurnBody(source.content, messageAttachmentItems(source.attachments_json)))
  await reload(sessionId)
}

/* ----------------------------- A2: clamped text ---------------------------- */

export const CLAMP_CHARS = 420
export const CLAMP_LINES = 6

export function isClampable(content: string): boolean {
  return content.trim().length > CLAMP_CHARS || content.split(/\r?\n/).length > CLAMP_LINES
}

/* ----------------------------- A4: decision card --------------------------- */

export interface DecisionChoice {
  key: string
  label: string
}

export interface DecisionPrompt {
  title: string
  choices: DecisionChoice[]
}

function parseJsonUnknown(value: string): unknown {
  try {
    return JSON.parse(value) as unknown
  } catch {
    return null
  }
}

function decisionChoiceOf(value: unknown, index: number): DecisionChoice | null {
  if (typeof value === 'string') {
    const label = value.trim()
    return label.length > 0 ? { key: `choice-${String(index)}`, label } : null
  }
  if (isRecord(value)) {
    const label = pickString(value, ['label', 'text', 'title', 'value'])
    if (label.length > 0) {
      return { key: pickString(value, ['key', 'id']) || `choice-${String(index)}`, label }
    }
  }
  return null
}

/** Explicit `kind === 'decision'` turns only; no options means no card. */
export function decisionPromptOf(turn: ChatTurn): DecisionPrompt | null {
  const record = turn as unknown as Record<string, unknown>
  const kind = typeof record.kind === 'string' ? record.kind.trim().toLowerCase() : ''
  if (kind !== 'decision') {
    return null
  }
  let raw: unknown = record.options ?? record.choices ?? record.decision_options ?? record.decisions
  if (typeof raw === 'string') {
    raw = parseJsonUnknown(raw)
  }
  if (!Array.isArray(raw)) {
    return null
  }
  const choices = raw
    .map((item, index) => decisionChoiceOf(item, index))
    .filter((item): item is DecisionChoice => item !== null)
  if (choices.length === 0) {
    return null
  }
  const title = pickString(record, ['title', 'prompt']).trim() || turn.content.trim()
  return { title, choices }
}

/** A decision choice is just a normal reply (existing turn endpoint + reload). */
export async function sendDecisionChoice(
  turn: ChatTurn,
  label: string,
  deps: { send?: RetrySend; reload?: (sessionId: string) => Promise<void> } = {}
): Promise<void> {
  const sessionId = turn.session_id.trim()
  if (sessionId.length === 0) {
    throw new Error('decision needs a session id')
  }
  const send = deps.send ?? sendTurn
  const reload = deps.reload ?? reloadActiveSession
  await send(sessionId, buildTurnBody(label, []))
  await reload(sessionId)
}

/* ----------------------------- empty-state helper -------------------------- */

/**
 * Fill the composer textarea through the stable `composer-input` testid: native
 * setter to trigger React's onChange, then focus. Returns false when absent.
 */
export function fillComposerInput(
  text: string,
  doc: Document | null = typeof document === 'undefined' ? null : document
): boolean {
  const input = doc?.querySelector<HTMLTextAreaElement>('[data-testid="composer-input"]') ?? null
  if (input === null) {
    return false
  }
  const descriptor = Object.getOwnPropertyDescriptor(
    Object.getPrototypeOf(input) as object,
    'value'
  )
  if (descriptor?.set !== undefined) {
    descriptor.set.call(input, text)
  } else {
    input.value = text
  }
  input.dispatchEvent(new Event('input', { bubbles: true }))
  input.focus()
  return true
}

/* ----------------------------- compaction divider -------------------------- */

export interface CompactionGroup {
  id: string
  count: number
  summary: string
}

function compactedGroupKey(turn: ChatTurn): string | null {
  if ((turn.is_compacted ?? 0) <= 0) {
    return null
  }
  return (turn.compacted_group_id ?? '').trim()
}

/**
 * Each compaction group gets exactly one divider at its first compacted turn;
 * count is the real number of folded turns in that group.
 */
export function compactionDividerMap(
  messages: readonly ChatTurn[]
): Map<string, CompactionGroup> {
  const groups = new Map<string, CompactionGroup>()
  const firstTurnByGroup = new Map<string, string>()
  for (const turn of messages) {
    const key = compactedGroupKey(turn)
    if (key === null) {
      continue
    }
    const existing = groups.get(key)
    if (existing === undefined) {
      groups.set(key, {
        id: key,
        count: 1,
        summary: (turn.compacted_summary ?? '').trim(),
      })
      firstTurnByGroup.set(key, turn.id)
      continue
    }
    existing.count += 1
    if (existing.summary.length === 0) {
      existing.summary = (turn.compacted_summary ?? '').trim()
    }
  }
  const dividers = new Map<string, CompactionGroup>()
  for (const [key, group] of groups) {
    const firstTurnId = firstTurnByGroup.get(key)
    if (firstTurnId !== undefined) {
      dividers.set(firstTurnId, group)
    }
  }
  return dividers
}

export type RejectionRow = CardRejection
