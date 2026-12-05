/**
 * Mainline (W1 chat rewrite) — the conversation stream as a work log.
 *
 * Layout rules taken from `docs/ui-redesign/koven-workspace.html`:
 * - one column of body text, a 32px identity rail on the left, never left/right
 *   chat bubbles;
 * - board threads collapse into `ThreadCard` (3 hops by default);
 * - an unanswered `question` row floats up as `DecisionCard`;
 * - each assistant turn with tool calls gets one `TraceLine` (collapsed facts,
 *   no drawer in this pass);
 * - the finished run gets a `ClosureCard` (data from `runSummaryModel`).
 *
 * Data comes from props only: no fetch, no store writes. The sole network call
 * is the pre-existing retry path (`retryTurnFor`), invoked by the user.
 */

import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { ArrowUpRight, ChevronDown, ChevronRight } from 'lucide-react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { BoardMessage, CardRejection, ChatTurn, RoleId } from '@/types/swarm'
import type { SnapshotRun } from '@/api/client'
import RoleAvatar from '@/components/sprites/RoleAvatar'
import { useRelativeLabel } from '@/components/sidebar/format'
import { renderMarkdown } from './markdown'
import { isKnownRole, knownRoleKey } from './roles'
import MessageAttachments from './MessageAttachments'
import { messageAttachmentItems } from './attachmentItems'
import { fetchAttachmentObjectUrl } from './chatApi'
import { formatDuration, isOrchestrateTool, summarizeToolRun, summarizeToolRunText, toolNameOf } from './toolSummary'
import type { ToolRunSummary } from './toolSummary'
import {
  buildTurnBlocks,
  compactionDividerMap,
  decisionPromptOf,
  fillComposerInput,
  isClampable,
  messageTimestampLabel,
  parseTurnSegments,
  retrySourceFor,
  retryTurnFor,
  sendDecisionChoice,
  summarizeToolCalls,
  turnFailureOf,
} from './turnModel'
import type { CompactionGroup, DecisionPrompt } from './turnModel'
import ClosureCard from './ClosureCard'
import { selectFinishedRun } from './runSummaryModel'
import type { SlashLine } from './slash'
import type { WaveCardData } from './waves'
import './chat.css'

/** Production default: attachment bytes with Bearer auth, as an object URL. */
const defaultLoadAttachment = (id: string): Promise<string | null> => fetchAttachmentObjectUrl(id)

export interface MainlineProps {
  sessionId: string | null
  messages: ChatTurn[]
  board: BoardMessage[]
  runs: SnapshotRun[]
  rejections: CardRejection[]
  pendingText?: string | null
  localLines?: SlashLine[]
  empty?: ReactNode
  mode: 'solo' | 'studio'
  onForkTurn?: (turnId: string) => void
  onForkWave?: (wave: WaveCardData) => void
  onLocateCard?: (cardId: string) => void
  onAnswer?: (question: BoardMessage, answer: string) => void
}

/* ------------------------------- time helpers ------------------------------ */

function toMillis(timestamp: number): number {
  return timestamp > 0 && timestamp < 1_000_000_000_000 ? timestamp * 1000 : timestamp
}

function clip(text: string, max: number): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  return flat.length > max ? `${flat.slice(0, Math.max(1, max - 1))}…` : flat
}

/* ------------------------------- board threads ----------------------------- */

export type ThreadStatus = 'waiting' | 'blocked' | 'done'

export interface ThreadHop {
  seq: number
  author: string
  kind: string
  body: string
  createdAt: number
  /** Real `evidence_refs_json.length` (0 when the column is absent). */
  evidence: number
}

export interface ChatThread {
  /** `thread_id`, falling back to `card_id`. */
  id: string
  cardId: string
  title: string
  hops: ThreadHop[]
  status: ThreadStatus
  lastAt: number
  /** Last `question` hop without a later `answer` in the same thread. */
  openQuestion: BoardMessage | null
}

function threadKeyOf(row: BoardMessage): string {
  const threadId = (row.thread_id ?? '').trim()
  if (threadId.length > 0) {
    return threadId
  }
  return (row.card_id ?? '').trim()
}

function metaTitle(row: BoardMessage): string {
  const meta = row.meta_json
  if (typeof meta === 'object' && meta !== null && !Array.isArray(meta)) {
    const title = (meta as Record<string, unknown>).title
    if (typeof title === 'string' && title.trim().length > 0) {
      return title.trim()
    }
  }
  return ''
}

function hopOf(row: BoardMessage): ThreadHop {
  const refs = row.evidence_refs_json
  return {
    seq: row.seq,
    author: (row.author ?? '').trim(),
    kind: (row.kind ?? '').trim().toLowerCase(),
    body: (row.body ?? '').trim(),
    createdAt: row.created_at,
    evidence: Array.isArray(refs) ? refs.length : 0,
  }
}

/**
 * Aggregate board rows into threads by `thread_id` (fallback `card_id`).
 * Rows with neither id cannot be aggregated and are not turned into cards
 * (never invent a thread).
 */
export function groupThreads(board: readonly BoardMessage[]): ChatThread[] {
  const rows = [...board].sort((a, b) => a.seq - b.seq)
  const threads = new Map<string, { thread: ChatThread; rows: BoardMessage[] }>()
  for (const row of rows) {
    const key = threadKeyOf(row)
    if (key.length === 0) {
      continue
    }
    const existing = threads.get(key)
    if (existing === undefined) {
      threads.set(key, {
        thread: {
          id: key,
          cardId: (row.card_id ?? '').trim(),
          title: '',
          hops: [],
          status: 'done',
          lastAt: row.created_at,
          openQuestion: null,
        },
        rows: [row],
      })
      continue
    }
    existing.rows.push(row)
  }

  const result: ChatThread[] = []
  for (const { thread, rows: threadRows } of threads.values()) {
    thread.hops = threadRows.map(hopOf)
    const last = threadRows[threadRows.length - 1]
    thread.lastAt = last?.created_at ?? thread.lastAt
    if (thread.cardId.length === 0) {
      thread.cardId = (last?.card_id ?? '').trim()
    }
    const titled = threadRows.find((row) => metaTitle(row).length > 0)
    const firstBody = threadRows.find((row) => (row.body ?? '').trim().length > 0)
    thread.title =
      titled !== undefined
        ? metaTitle(titled)
        : firstBody !== undefined
          ? clip(firstBody.body, 42)
          : thread.id

    let pending: BoardMessage | null = null
    for (const row of threadRows) {
      const kind = (row.kind ?? '').trim().toLowerCase()
      if (kind === 'question') {
        pending = row
      } else if (kind === 'answer') {
        pending = null
      }
    }
    thread.openQuestion = pending
    if (pending !== null) {
      thread.status = 'waiting'
    } else if ((last?.kind ?? '').trim().toLowerCase() === 'block') {
      thread.status = 'blocked'
    } else {
      thread.status = 'done'
    }
    result.push(thread)
  }
  return result.sort((a, b) => a.lastAt - b.lastAt)
}

/** Open questions across threads, oldest first (what the user owes an answer). */
export function pendingQuestions(threads: readonly ChatThread[]): ChatThread[] {
  return threads
    .filter((thread) => thread.openQuestion !== null)
    .sort((a, b) => (a.openQuestion?.created_at ?? 0) - (b.openQuestion?.created_at ?? 0))
}

/* ---------------------------------- traces --------------------------------- */

export interface TurnTraceData {
  calls: number
  summary: ToolRunSummary
  /** Distinct paths mentioned by tool arguments; `null` when none can be read. */
  files: number | null
}

const PATH_KEYS = ['path', 'file', 'file_path', 'target', 'files', 'paths', 'changed_files'] as const
const PATH_WRAPPERS = ['args', 'input', 'params', 'parameters', 'arguments'] as const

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
  if (typeof value === 'object') {
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      if ((PATH_KEYS as readonly string[]).includes(key)) {
        collectPaths(item, out, depth + 1)
      }
    }
  }
}

function countFiles(calls: ReturnType<typeof summarizeToolCalls>): number | null {
  const files = new Set<string>()
  for (const call of calls) {
    const payload = call.payload
    for (const key of PATH_KEYS) {
      if (key in payload) {
        collectPaths(payload[key], files)
      }
    }
    for (const wrapper of PATH_WRAPPERS) {
      const nested = payload[wrapper]
      if (typeof nested === 'object' && nested !== null) {
        collectPaths(nested, files)
      }
    }
  }
  return files.size > 0 ? files.size : null
}

function segmentCalls(turn: ChatTurn): ReturnType<typeof summarizeToolCalls> {
  const source = turn as ChatTurn & { segments?: unknown }
  return parseTurnSegments(source.segments_json ?? source.segments)
    .filter((segment) => segment.kind === 'tool')
    .map((segment, index) => ({
      key: segment.kind === 'tool' && segment.call_id.length > 0 ? segment.call_id : `seg-${String(index)}`,
      name: segment.kind === 'tool' ? segment.name : 'tool',
      status: 'done',
      payload: {},
    }))
}

/** One per-turn trace, or `null` when the turn ran no tools. */
export function traceOf(turn: ChatTurn): TurnTraceData | null {
  const flat = summarizeToolCalls(turn.tool_calls_json)
  const calls = flat.length > 0 ? flat : segmentCalls(turn)
  if (calls.length === 0) {
    return null
  }
  return { calls: calls.length, summary: summarizeToolRun(calls), files: countFiles(calls) }
}

/* ------------------------------- identity tag ------------------------------ */

function identityOf(turn: ChatTurn, board: readonly BoardMessage[], mode: MainlineProps['mode']): MessageKey | null {
  if (turn.role !== 'architect') {
    return null
  }
  const orchestrates = (turn.tool_calls_json ?? []).some((call) => isOrchestrateTool(toolNameOf(call)))
  if (orchestrates) {
    return 'chat.mainline.identity.orchestrator'
  }
  if (mode === 'studio' && board.length > 0) {
    return 'chat.mainline.identity.captain'
  }
  return null
}

/* --------------------------------- atoms ---------------------------------- */

const KIND_KEYS: Record<string, MessageKey> = {
  handoff: 'chat.mainline.kind.handoff',
  question: 'chat.mainline.kind.question',
  answer: 'chat.mainline.kind.answer',
  review_request: 'chat.mainline.kind.review_request',
  review_result: 'chat.mainline.kind.review_result',
  block: 'chat.mainline.kind.block',
  unblock: 'chat.mainline.kind.unblock',
  decision: 'chat.mainline.kind.decision',
  progress: 'chat.mainline.kind.progress',
  note: 'chat.mainline.kind.note',
}

const KIND_CLASS: Record<string, string> = {
  handoff: 'is-handoff',
  question: 'is-question',
  answer: 'is-answer',
  review_result: 'is-review',
  review_request: 'is-review',
  block: 'is-block',
  decision: 'is-decision',
}

function kindKey(kind: string): MessageKey {
  return KIND_KEYS[kind] ?? 'chat.mainline.kind.other'
}

/** Thread status → global chip modifier (index.css primitives). */
const STATUS_CHIP: Record<ThreadStatus, string> = {
  waiting: 'kv-chip--warn',
  blocked: 'kv-chip--danger',
  done: 'kv-chip--ok',
}

/** Identity rail: user glyph, role portrait, or a neutral dot (never a fake role). */
function Portrait({ role, user }: { role: RoleId | null; user: boolean }): JSX.Element {
  if (user) {
    return (
      <span className="kv-you" aria-hidden="true">
        <span className="kv-you-dot" />
      </span>
    )
  }
  if (role !== null) {
    return <RoleAvatar role={role} size={32} activity="idle" />
  }
  return <span className="kv-you kv-you--plain" aria-hidden="true" />
}

function MessageText({ content }: { content: string }): JSX.Element {
  const t = useT()
  const [expanded, setExpanded] = useState(false)
  const clampable = isClampable(content)
  return (
    <div className="kv-msg-textwrap">
      <div
        className="kv-msg-md"
        data-clamped={clampable && !expanded ? 'true' : 'false'}
        // Safe: renderMarkdown escapes all HTML first, then restores a whitelist.
        dangerouslySetInnerHTML={{ __html: renderMarkdown(content) }}
      />
      {clampable ? (
        <button
          type="button"
          className="kv-link kv-msg-more"
          data-testid="message-toggle"
          onClick={() => {
            setExpanded((value) => !value)
          }}
        >
          {t(expanded ? 'chat.msg.collapse' : 'chat.msg.expand')}
        </button>
      ) : null}
    </div>
  )
}

/* --------------------------------- trace ---------------------------------- */

function TraceLine({ trace }: { trace: TurnTraceData }): JSX.Element {
  const t = useT()
  const parts: string[] = [t('chat.mainline.traceCalls', { n: trace.calls })]
  const summary = summarizeToolRunText(trace.summary, t)
  if (summary.length > 0) {
    parts.push(summary)
  }
  if (trace.files !== null) {
    parts.push(t('chat.mainline.traceFiles', { n: trace.files }))
  }
  return (
    <div className="kv-trace" data-testid="trace-line" data-calls={trace.calls} role="note">
      <span className="kv-trace-lead">{t('chat.mainline.trace')}</span>
      <span className="kv-trace-facts">{parts.join(' · ')}</span>
    </div>
  )
}

/* ------------------------------- turn decision ----------------------------- */

function TurnDecisionCard({ turn, prompt }: { turn: ChatTurn; prompt: DecisionPrompt }): JSX.Element {
  const t = useT()
  const [busy, setBusy] = useState('')
  const [failed, setFailed] = useState('')
  const choices = prompt.choices.slice(0, 3)
  return (
    <div className="kv-decision" data-testid="decision-card">
      <div className="kv-decision-head">
        <span className="kv-dot is-blocked" aria-hidden="true" />
        <b>{t('chat.mainline.needsYou')}</b>
      </div>
      <p className="kv-decision-q">{prompt.title}</p>
      <div className="kv-decision-answers" role="group" aria-label={t('chat.decision.aria')}>
        {choices.map((choice, index) => (
          <button
            key={choice.key}
            type="button"
            className={`kv-btn${index === 0 ? ' kv-btn--primary' : ''}`}
            data-testid="decision-choice"
            data-choice={choice.label}
            disabled={busy !== ''}
            onClick={() => {
              setBusy(choice.key)
              setFailed('')
              void sendDecisionChoice(turn, choice.label)
                .catch((error: unknown) => {
                  setFailed(error instanceof Error ? error.message : String(error))
                })
                .finally(() => {
                  setBusy('')
                })
            }}
          >
            {choice.label}
          </button>
        ))}
      </div>
      {failed.length > 0 ? (
        <div className="kv-decision-error" data-testid="decision-error">
          {t('chat.decision.failed', { message: failed })}
        </div>
      ) : null}
    </div>
  )
}

/* -------------------------------- decision -------------------------------- */

function decisionOptions(question: BoardMessage): string[] {
  const meta = question.meta_json
  if (typeof meta !== 'object' || meta === null || Array.isArray(meta)) {
    return []
  }
  const record = meta as Record<string, unknown>
  const raw = record.options ?? record.choices
  if (!Array.isArray(raw)) {
    return []
  }
  const out: string[] = []
  for (const item of raw) {
    if (typeof item === 'string' && item.trim().length > 0) {
      out.push(item.trim())
    } else if (typeof item === 'object' && item !== null && !Array.isArray(item)) {
      const row = item as Record<string, unknown>
      const label = row.label ?? row.text ?? row.title ?? row.value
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

export interface DecisionCardProps {
  question: BoardMessage
  thread?: ChatThread | null
  onAnswer?: (question: BoardMessage, answer: string) => void
}

/**
 * A board `question` with no later `answer` floats into the mainline.
 * Submitting calls `onAnswer` only — no request is made from this component.
 */
export function DecisionCard({ question, thread, onAnswer }: DecisionCardProps): JSX.Element {
  const t = useT()
  const [text, setText] = useState('')
  const [submitted, setSubmitted] = useState('')
  const options = decisionOptions(question)
  const authorKey = knownRoleKey((question.author ?? '').trim())
  const waited = formatDuration(Math.max(0, Date.now() - toMillis(question.created_at)))
  const body = (question.body ?? '').trim()
  const done = submitted.length > 0

  const submit = (answer: string): void => {
    const value = answer.trim()
    if (value.length === 0 || onAnswer === undefined || done) {
      return
    }
    onAnswer(question, value)
    setSubmitted(value)
    setText('')
  }

  return (
    <section
      className={`kv-decision${done ? ' is-answered' : ''}`}
      data-testid="decision-card"
      data-thread-id={thread?.id ?? question.thread_id ?? undefined}
      aria-label={t('chat.mainline.needsYou')}
    >
      <header className="kv-decision-head">
        <span className="kv-dot is-blocked" aria-hidden="true" />
        <b>{t('chat.mainline.needsYou')}</b>
        {authorKey !== null ? <span className="kv-decision-who">{t(authorKey)}</span> : null}
        {done ? (
          <span className="kv-chip kv-chip--ok" data-testid="decision-answered">
            {t('chat.mainline.answered')}
          </span>
        ) : (
          <time className="kv-decision-time">{t('chat.mainline.waited', { time: waited })}</time>
        )}
      </header>
      {body.length > 0 ? <p className="kv-decision-q">{body}</p> : null}

      {onAnswer === undefined ? null : (
        <>
          {options.length > 0 ? (
            <div className="kv-decision-answers" role="group" aria-label={t('chat.decision.aria')}>
              {options.map((option, index) => (
                <button
                  key={option}
                  type="button"
                  className={`kv-btn${index === 0 ? ' kv-btn--primary' : ''}`}
                  data-testid="decision-choice"
                  data-choice={option}
                  disabled={done}
                  onClick={() => {
                    submit(option)
                  }}
                >
                  {option}
                </button>
              ))}
            </div>
          ) : (
            <div className="kv-decision-answers">
              <button
                type="button"
                className="kv-btn kv-btn--primary"
                data-testid="decision-answer"
                disabled={done}
                onClick={() => {
                  const input = document.querySelector<HTMLInputElement>(
                    '[data-testid="decision-free-input"]'
                  )
                  input?.focus()
                }}
              >
                {t('chat.mainline.answer')}
              </button>
            </div>
          )}
          <form
            className="kv-decision-form"
            onSubmit={(event) => {
              event.preventDefault()
              submit(text)
            }}
          >
            <input
              className="kv-decision-free"
              data-testid="decision-free-input"
              value={text}
              placeholder={t('chat.mainline.answerPlaceholder')}
              aria-label={t('chat.mainline.answerPlaceholder')}
              disabled={done}
              onChange={(event) => {
                setText(event.target.value)
              }}
            />
            <button
              type="submit"
              className="kv-btn kv-btn--sm"
              data-testid="decision-submit"
              disabled={done || text.trim().length === 0}
            >
              {t('chat.mainline.answerSubmit')}
            </button>
          </form>
        </>
      )}
    </section>
  )
}

/* -------------------------------- thread ---------------------------------- */

const THREAD_VISIBLE_HOPS = 3

function Hop({ hop, last }: { hop: ThreadHop; last: boolean }): JSX.Element {
  const t = useT()
  const authorKey = knownRoleKey(hop.author)
  const roleId = isKnownRole(hop.author) ? hop.author : null
  const time = messageTimestampLabel(hop.createdAt)
  return (
    <div className="kv-hop" data-testid="thread-hop">
      <div className="kv-hop-rail">
        {roleId === null ? (
          <span className="kv-hop-dot" aria-hidden="true" />
        ) : (
          <RoleAvatar role={roleId} size={24} activity="idle" />
        )}
        {last ? null : <span className="kv-hop-line" aria-hidden="true" />}
      </div>
      <div className="kv-hop-body">
        <div className="kv-hop-head">
          {authorKey === null ? null : <b>{t(authorKey)}</b>}
          {hop.kind.length > 0 ? (
            <span className={`kv-kind ${KIND_CLASS[hop.kind] ?? ''}`}>{t(kindKey(hop.kind))}</span>
          ) : null}
          <time className="kv-hop-time">{t(time.key, time.vars)}</time>
          {hop.evidence > 0 ? (
            <span className="kv-hop-evidence" data-testid="thread-hop-evidence">
              {t('chat.mainline.evidenceCount', { n: hop.evidence })}
            </span>
          ) : null}
        </div>
        {hop.body.length > 0 ? <p className="kv-hop-text">{clip(hop.body, 220)}</p> : null}
      </div>
    </div>
  )
}

export interface ThreadCardProps {
  thread: ChatThread
  onOpenBoard?: (cardId: string) => void
}

/** Board thread: header + handoff chain (last 3 hops, expand for all). */
export function ThreadCard({ thread, onOpenBoard }: ThreadCardProps): JSX.Element {
  const t = useT()
  const [expanded, setExpanded] = useState(false)
  const hiddenCount = Math.max(0, thread.hops.length - THREAD_VISIBLE_HOPS)
  const visible = expanded || hiddenCount === 0 ? thread.hops : thread.hops.slice(-THREAD_VISIBLE_HOPS)
  const evidence = thread.hops.reduce((sum, hop) => sum + hop.evidence, 0)
  const statusKey: MessageKey =
    thread.status === 'waiting'
      ? 'chat.mainline.threadWaiting'
      : thread.status === 'blocked'
        ? 'chat.mainline.threadBlocked'
        : 'chat.mainline.threadDone'
  return (
    <article
      className="kv-thread"
      data-testid="thread-card"
      data-thread-id={thread.id}
      data-status={thread.status}
    >
      <header className="kv-thread-head">
        <span className="kv-tag">{t('chat.mainline.threadTag')}</span>
        <h2 className="kv-thread-title">{thread.title}</h2>
        <span className={`kv-chip ${STATUS_CHIP[thread.status]}`}>{t(statusKey)}</span>
        {hiddenCount > 0 ? (
          <button
            type="button"
            className="kv-btn kv-btn--ghost kv-btn--sm kv-thread-toggle"
            data-testid="thread-toggle"
            aria-expanded={expanded}
            onClick={() => {
              setExpanded((value) => !value)
            }}
          >
            {t(expanded ? 'chat.mainline.threadCollapse' : 'chat.mainline.threadExpand')}
            {expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          </button>
        ) : null}
      </header>
      <div className="kv-thread-body">
        {visible.map((hop, index) => (
          <Hop key={`${String(hop.seq)}:${String(index)}`} hop={hop} last={index === visible.length - 1} />
        ))}
        {hiddenCount > 0 && !expanded ? (
          <button
            type="button"
            className="kv-link kv-thread-more"
            data-testid="thread-more"
            onClick={() => {
              setExpanded(true)
            }}
          >
            {t('chat.mainline.threadMore', { n: hiddenCount })}
          </button>
        ) : null}
      </div>
      <footer className="kv-thread-foot">
        {evidence > 0 ? <span>{t('chat.mainline.evidenceCount', { n: evidence })}</span> : null}
        <span className="kv-dim">{t('chat.mainline.hopCount', { n: thread.hops.length })}</span>
        {onOpenBoard !== undefined && thread.cardId.length > 0 ? (
          <button
            type="button"
            className="kv-link kv-thread-open"
            data-testid="thread-open-board"
            onClick={() => {
              onOpenBoard(thread.cardId)
            }}
          >
            {t('chat.mainline.openInBoard')}
            <ArrowUpRight size={12} />
          </button>
        ) : null}
      </footer>
    </article>
  )
}

/* ------------------------------- message row ------------------------------ */

function MessageRow({
  turn,
  index,
  messages,
  board,
  mode,
  onForkTurn,
}: {
  turn: ChatTurn
  index: number
  messages: readonly ChatTurn[]
  board: readonly BoardMessage[]
  mode: MainlineProps['mode']
  onForkTurn?: (turnId: string) => void
}): JSX.Element {
  const t = useT()
  const time = messageTimestampLabel(turn.created_at)
  const mine = turn.role === 'user'
  const roleLabel = knownRoleKey(turn.role)
  const avatarRole = isKnownRole(turn.role) ? turn.role : null
  const identity = identityOf(turn, board, mode)
  const blocks = buildTurnBlocks(turn)
  const textBlocks = blocks.filter((block) => block.kind === 'text')
  const trace = traceOf(turn)
  const decision = decisionPromptOf(turn)
  const attachments = messageAttachmentItems(turn.attachments_json)
  const failure = turnFailureOf(turn)
  const retrySource = failure !== null ? retrySourceFor(messages, index) : null
  const [retrying, setRetrying] = useState(false)
  const [retryError, setRetryError] = useState('')

  const handleRetry = (): void => {
    if (retrying || retrySource === null) {
      return
    }
    setRetrying(true)
    setRetryError('')
    void retryTurnFor(retrySource)
      .catch((error: unknown) => {
        setRetryError(error instanceof Error ? error.message : String(error))
      })
      .finally(() => {
        setRetrying(false)
      })
  }

  return (
    <article className={`kv-msg${mine ? ' is-user' : ''}`} data-testid="message-row" data-role={turn.role || undefined}>
      <div className="kv-msg-rail">
        <Portrait role={avatarRole} user={mine} />
      </div>
      <div className="kv-msg-main">
        <header className="kv-msg-head">
          {roleLabel !== null ? (
            <b className="kv-msg-who" data-testid="message-role-label">
              {t(roleLabel)}
            </b>
          ) : null}
          {identity !== null ? <span className="kv-msg-ident">{t(identity)}</span> : null}
          <time className="kv-msg-time" data-testid="message-time">
            {t(time.key, time.vars)}
          </time>
        </header>

        {decision !== null ? (
          <TurnDecisionCard turn={turn} prompt={decision} />
        ) : (
          textBlocks.map((block) =>
            block.kind === 'text' ? <MessageText key={block.key} content={block.content} /> : null
          )
        )}

        {trace !== null ? <TraceLine trace={trace} /> : null}

        {attachments.length > 0 ? (
          <MessageAttachments items={attachments} load={defaultLoadAttachment} />
        ) : null}

        {failure === null ? null : (
          <div
            className="kv-turn-failure"
            data-testid="turn-failure"
            data-error-code={failure.code}
            role="alert"
          >
            <span className="kv-turn-failure-icon" aria-hidden="true">
              !
            </span>
            <span data-testid="turn-failure-reason">{t(failure.reasonKey)}</span>
            {failure.code.length > 0 ? (
              <code className="kv-mono" data-testid="turn-failure-code">
                {failure.code}
              </code>
            ) : null}
            {retrySource === null ? null : (
              <button
                type="button"
                className="kv-btn kv-btn--sm"
                data-testid="turn-retry"
                disabled={retrying}
                onClick={handleRetry}
              >
                {retrying ? t('chat.fail.retrying') : t('chat.fail.retry')}
              </button>
            )}
            {retryError.length > 0 ? (
              <span className="kv-turn-failure-note" data-testid="turn-retry-error">
                {t('chat.fail.retryFailed', { message: retryError })}
              </span>
            ) : null}
          </div>
        )}

        {onForkTurn !== undefined ? (
          <div className="kv-msg-actions">
            <details className="kv-msg-menu" data-testid="message-actions-menu">
              <summary aria-label={t('chat.messageActions')} title={t('chat.messageActionsHint')}>
                ⋯
              </summary>
              <button
                type="button"
                className="kv-btn kv-btn--sm"
                data-testid="fork-from-turn"
                onClick={() => {
                  onForkTurn(turn.id)
                }}
              >
                {t('chat.newChatFromTurn')}
              </button>
            </details>
          </div>
        ) : null}
      </div>
    </article>
  )
}

/* ------------------------------ small blocks ------------------------------ */

function CompactionDivider({ group }: { group: CompactionGroup }): JSX.Element {
  const t = useT()
  const label = t('chat.compaction.divider', { n: group.count })
  if (group.summary.length === 0) {
    return (
      <div className="kv-compaction" data-testid="compaction-divider" role="separator">
        <span className="kv-compaction-rule" aria-hidden="true" />
        <span className="kv-compaction-label">{label}</span>
        <span className="kv-compaction-rule" aria-hidden="true" />
      </div>
    )
  }
  return (
    <details className="kv-compaction is-expandable" data-testid="compaction-divider">
      <summary className="kv-compaction-row">
        <span className="kv-compaction-rule" aria-hidden="true" />
        <span className="kv-compaction-label">{label}</span>
        <span className="kv-compaction-rule" aria-hidden="true" />
        <ChevronRight size={11} aria-hidden="true" />
      </summary>
      <div className="kv-compaction-body" data-testid="compaction-summary">
        {group.summary}
      </div>
    </details>
  )
}

function RejectionList({
  rejections,
  onLocateCard,
}: {
  rejections: readonly CardRejection[]
  onLocateCard?: (cardId: string) => void
}): JSX.Element {
  const t = useT()
  const timeLabel = useRelativeLabel()
  return (
    <div className="kv-rejection-list" aria-label={t('chat.rejected')}>
      {rejections.map((rejection, index) => {
        const reason = (rejection.reason ?? '').trim()
        const by = (rejection.by ?? '').trim()
        const cardId = rejection.card_id
        return (
          <button
            key={`${cardId}:${String(index)}`}
            type="button"
            className="kv-rejection"
            data-testid="rejection-card"
            data-card-id={cardId}
            aria-label={t('chat.rejectionAria', { id: cardId })}
            onClick={() => {
              if (onLocateCard !== undefined && cardId.length > 0) {
                onLocateCard(cardId)
              }
            }}
          >
            <span className="kv-rejection-head">
              <span className="kv-chip kv-chip--danger">{t('chat.rejected')}</span>
              <span className="kv-mono kv-dim">#{cardId}</span>
              <span className="kv-rejection-time">{timeLabel(rejection.at)}</span>
            </span>
            {reason.length > 0 ? <span className="kv-rejection-reason">{reason}</span> : null}
            {by.length > 0 ? (
              <span className="kv-rejection-foot">{t('chat.rejectionBy', { who: by })}</span>
            ) : null}
          </button>
        )
      })}
    </div>
  )
}

function CommandLog({ lines }: { lines: readonly SlashLine[] }): JSX.Element {
  return (
    <div className="kv-command-log" role="log" aria-live="polite" data-testid="command-log">
      {lines.map((line, index) => (
        <div
          key={`command-${String(index)}`}
          className={`kv-command-line${line.ok ? '' : ' is-error'}`}
          data-testid="command-line"
          data-ok={line.ok ? 'true' : 'false'}
        >
          <span className="kv-command-marker" aria-hidden="true">
            {line.ok ? '·' : '!'}
          </span>
          <span>{line.text}</span>
        </div>
      ))}
    </div>
  )
}

const STARTER_EXAMPLES: ReadonlyArray<MessageKey> = [
  'chat.empty.example1',
  'chat.empty.example2',
  'chat.empty.example3',
]

function MainlineStarter({ showTitle, mode }: { showTitle: boolean; mode: MainlineProps['mode'] }): JSX.Element {
  const t = useT()
  return (
    <div className="kv-starter" data-testid="chat-starter" data-mode={mode}>
      {showTitle ? <span className="kv-starter-title">{t('chat.empty.title')}</span> : null}
      <span className="kv-starter-hint">{t('chat.mainline.starterHint')}</span>
      <div className="kv-starter-examples">
        {STARTER_EXAMPLES.map((key) => (
          <button
            key={key}
            type="button"
            className="kv-starter-example"
            data-testid="starter-example"
            onClick={() => {
              fillComposerInput(t(key))
            }}
          >
            {t(key)}
          </button>
        ))}
      </div>
    </div>
  )
}

/* ---------------------------------- feed ---------------------------------- */

export default function Mainline({
  sessionId,
  messages,
  board,
  runs,
  rejections,
  pendingText = null,
  localLines = [],
  empty,
  mode,
  onForkTurn,
  onLocateCard,
  onAnswer,
}: MainlineProps): JSX.Element {
  const t = useT()
  const feedRef = useRef<HTMLDivElement>(null)
  const ordered = useMemo(() => [...messages].sort((a, b) => a.seq - b.seq), [messages])
  const threads = useMemo(() => groupThreads(board), [board])
  const questions = useMemo(() => pendingQuestions(threads), [threads])
  const dividers = useMemo(() => compactionDividerMap(ordered), [ordered])
  const finishedRun = useMemo(() => selectFinishedRun(runs), [runs])
  const isEmpty =
    ordered.length === 0 &&
    threads.length === 0 &&
    rejections.length === 0 &&
    localLines.length === 0 &&
    pendingText === null

  // Stick to the bottom on new content; keep the user's scroll position otherwise.
  useEffect(() => {
    const el = feedRef.current
    if (el === null) {
      return
    }
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight
    if (distance < 80) {
      el.scrollTop = el.scrollHeight
    }
  }, [ordered.length, threads.length, pendingText, localLines.length, rejections.length])

  return (
    <div
      className="kv-feed"
      data-testid="transcript-feed"
      data-session={sessionId ?? undefined}
      data-mode={mode}
      ref={feedRef}
    >
      <div className="kv-stream">
        {isEmpty ? (empty ?? <MainlineStarter showTitle mode={mode} />) : null}
        {/* A caller-provided empty state still gets the starter examples, without a second title. */}
        {isEmpty && empty !== undefined ? <MainlineStarter showTitle={false} mode={mode} /> : null}

        {ordered.map((turn, index) => {
          const group = dividers.get(turn.id)
          return (
            <Fragment key={turn.id}>
              {group === undefined ? null : <CompactionDivider group={group} />}
              <MessageRow
                turn={turn}
                index={index}
                messages={ordered}
                board={board}
                mode={mode}
                onForkTurn={onForkTurn}
              />
            </Fragment>
          )
        })}

        {pendingText === null ? null : (
          <article className="kv-msg is-user is-pending" data-testid="message-row-pending">
            <div className="kv-msg-rail">
              <Portrait role={null} user />
            </div>
            <div className="kv-msg-main">
              <header className="kv-msg-head">
                <b className="kv-msg-who">{t('roles.you')}</b>
                <time className="kv-msg-time">{t('chat.sending')}</time>
              </header>
              <div className="kv-msg-plain">{pendingText}</div>
            </div>
          </article>
        )}

        {threads.length > 0 ? (
          <section className="kv-threads" aria-label={t('chat.mainline.threadTag')}>
            {threads.map((thread) => (
              <ThreadCard key={thread.id} thread={thread} onOpenBoard={onLocateCard} />
            ))}
          </section>
        ) : null}

        {questions.map((thread) =>
          thread.openQuestion === null ? null : (
            <DecisionCard
              key={`q-${thread.id}`}
              question={thread.openQuestion}
              thread={thread}
              onAnswer={onAnswer}
            />
          )
        )}

        {rejections.length > 0 ? (
          <RejectionList rejections={rejections} onLocateCard={onLocateCard} />
        ) : null}

        {localLines.length > 0 ? <CommandLog lines={localLines} /> : null}

        {finishedRun === null ? null : (
          <ClosureCard run={finishedRun} messages={ordered} openQuestions={questions.length} />
        )}
      </div>
    </div>
  )
}
