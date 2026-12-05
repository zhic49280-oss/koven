/**
 * Legacy `TranscriptFeed` entry point (W1 chat rewrite compatibility shim).
 *
 * The real renderer is now `Mainline` (work-log layout). This module keeps the
 * old prop surface so files outside `components/chat/**` keep compiling until
 * they switch: `messages` / `waves` / `rejections` / `pendingText` /
 * `localLines` / `empty` / fork + locate callbacks, plus optional `board` and
 * `mode`. Pure helpers are re-exported from `turnModel` unchanged.
 *
 * Stage (`waves`) rows are the one thing `Mainline` does not own: they are
 * rendered here as compact rows under the stream.
 */

import { useEffect, useRef } from 'react'
import type { JSX, ReactNode } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { BoardMessage, CardRejection, ChatTurn } from '@/types/swarm'
import type { SnapshotRun } from '@/api/client'
import { fetchAttachmentObjectUrl } from './chatApi'
import type { TurnBody } from './chatApi'
import { formatDuration } from './toolSummary'
import Mainline from './Mainline'
import type { WaveCardData } from './waves'
import './chat.css'

export type {
  ToolCallView,
  TurnBlock,
  TurnSegment,
  MessageTimeLabel,
  TurnFailure,
  RetrySend,
  DecisionChoice,
  DecisionPrompt,
  CompactionGroup,
} from './turnModel'

export {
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
  CLAMP_CHARS,
  CLAMP_LINES,
} from './turnModel'

const WAVE_STATUS_KEYS: Record<string, MessageKey> = {
  done: 'task.done',
  completed: 'task.done',
  running: 'task.doing',
  active: 'task.doing',
  pending: 'task.todo',
  blocked: 'task.blocked',
}

const WAVE_STATUS_FALLBACK: MessageKey = 'task.recorded'

export interface TranscriptFeedProps {
  messages: ChatTurn[]
  waves: WaveCardData[]
  /** Rejections in ascending time order; nothing renders when empty. */
  rejections?: CardRejection[]
  /** The optimistic user bubble for a turn that has not landed yet. */
  pendingText?: string | null
  /** Local `/usage`-style output lines (this machine only, not model output). */
  localLines?: ReadonlyArray<{ text: string; ok: boolean }>
  empty?: ReactNode
  /** Board rows (new); absent means no thread cards. */
  board?: BoardMessage[]
  /** Space mode (new): solo hides studio-only identity tags. */
  mode?: 'solo' | 'studio'
  /** Runs (new): enables the closure card; absent means no closure here. */
  runs?: SnapshotRun[]
  sessionId?: string | null
  onForkTurn?: (turnId: string) => void
  onForkWave?: (wave: WaveCardData) => void
  onLocateCard?: (cardId: string) => void
  /**
   * Legacy retry injection. Kept for source compatibility; the new mainline
   * always retries through the real snapshot path (`retryTurnFor`).
   */
  onRetry?: (source: ChatTurn) => Promise<void>
  /** Legacy decision-send injection; same status as `onRetry`. */
  onDecisionSend?: (turn: ChatTurn, label: string) => Promise<void>
  /** Legacy pre-resolved attachment URLs; the new mainline resolves by id. */
  attachmentUrls?: Record<string, string>
  loadAttachment?: (id: string) => Promise<string | null>
  /** Board answers (new). */
  onAnswer?: (question: BoardMessage, answer: string) => void
}

/** Pre-existing production default, kept exported for callers that inject it. */
export const defaultLoadAttachment = (id: string): Promise<string | null> =>
  fetchAttachmentObjectUrl(id)

export type { TurnBody }

function WaveRow({
  wave,
  onForkWave,
}: {
  wave: WaveCardData
  onForkWave?: (wave: WaveCardData) => void
}): JSX.Element {
  const t = useT()
  const duration =
    wave.durationMs === null || wave.durationMs === undefined ? '' : formatDuration(wave.durationMs)
  return (
    <article className="kv-wave" data-testid="wave-card">
      <div className="kv-wave-head">
        <span className="kv-tag">{t('chat.stage', { n: wave.wave })}</span>
        <span className="kv-wave-title">{wave.runTitle}</span>
        <span className="kv-chip kv-chip--accent">{t(WAVE_STATUS_KEYS[wave.status] ?? WAVE_STATUS_FALLBACK)}</span>
      </div>
      <div className="kv-wave-meta">
        <span>{t('chat.tasksDone', { done: wave.doneCards, total: wave.totalCards })}</span>
        {wave.rejected !== undefined && wave.totalCards > 0 ? (
          <span>
            {t('chat.rejected')} {String(wave.rejected)}
          </span>
        ) : null}
        {duration.length > 0 ? (
          <span>
            {t('chat.elapsed')} {duration}
          </span>
        ) : null}
        {onForkWave !== undefined ? (
          <button
            type="button"
            className="kv-btn kv-btn--sm"
            data-testid="fork-from-wave"
            onClick={() => {
              onForkWave(wave)
            }}
          >
            {t('chat.newChatFromStage')}
          </button>
        ) : null}
      </div>
    </article>
  )
}

export default function TranscriptFeed({
  messages,
  waves,
  rejections = [],
  pendingText = null,
  localLines = [],
  empty,
  board = [],
  mode = 'solo',
  runs = [],
  sessionId,
  onForkTurn,
  onForkWave,
  onLocateCard,
  onAnswer,
}: TranscriptFeedProps): JSX.Element {
  const t = useT()
  const wrapRef = useRef<HTMLDivElement>(null)

  // The wrapper owns scrolling so stage rows stay in the same flow.
  useEffect(() => {
    const el = wrapRef.current
    if (el === null) {
      return
    }
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight
    if (distance < 80) {
      el.scrollTop = el.scrollHeight
    }
  }, [messages.length, waves.length, rejections.length, pendingText, localLines.length])

  const resolvedSessionId =
    sessionId ?? (messages.length > 0 ? messages[messages.length - 1]?.session_id ?? null : null)

  return (
    <div className="kv-legacy" ref={wrapRef}>
      <Mainline
        sessionId={resolvedSessionId}
        messages={messages}
        board={board}
        runs={runs}
        rejections={rejections}
        pendingText={pendingText}
        localLines={[...localLines]}
        empty={empty}
        mode={mode}
        onForkTurn={onForkTurn}
        onForkWave={onForkWave}
        onLocateCard={onLocateCard}
        onAnswer={onAnswer}
      />
      {waves.length > 0 ? (
        <section className="kv-waves" aria-label={t('chat.stageSummary')}>
          {waves.map((wave) => (
            <WaveRow key={wave.key} wave={wave} onForkWave={onForkWave} />
          ))}
        </section>
      ) : null}
    </div>
  )
}
