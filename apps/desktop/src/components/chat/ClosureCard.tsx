/**
 * Round closure card (W1 chat rewrite).
 *
 * Same data as the legacy `RunSummary`: everything is read from
 * `snapshot.runs` (`summary` / `files` / `error_code` / wave cards) and a
 * non-terminal run renders nothing at all. Missing data is stated as missing —
 * never zero-filled.
 *
 * Visual: `kv-closure` in `chat.css` (token-only). The old `RunSummary`
 * component still exists for callers outside the stream; this card is what the
 * new mainline renders.
 */

import { useMemo } from 'react'
import type { JSX, ReactNode } from 'react'
import type { SnapshotRun } from '@/api/client'
import type { ChatTurn } from '@/types/swarm'
import { useT } from '@/i18n'
import { selectToolLogs, useTeam } from '@/stores/teamStore'
import {
  PHASE_KEYS,
  runHasWorkspaceWrites,
  summarizeRun,
} from './RunSummary'
import type { RoundToolLog } from './RunSummary'

export interface ClosureCardProps {
  run: SnapshotRun
  /** Conversation turns: writes are attributed by `run_id` only. */
  messages?: readonly ChatTurn[]
  /** Override live tool logs (tests); defaults to this session's real logs. */
  toolLogs?: readonly RoundToolLog[]
  /** Open questions left on the board (rendered as "unresolved N" when > 0). */
  openQuestions?: number
  /** Optional footer actions from the caller (not rendered when absent). */
  actions?: ReactNode
}

const EMPTY_MESSAGES: readonly ChatTurn[] = []

/** Round closure card. Non-terminal runs render `null`. */
export default function ClosureCard({
  run,
  messages = EMPTY_MESSAGES,
  toolLogs,
  openQuestions = 0,
  actions,
}: ClosureCardProps): JSX.Element | null {
  const t = useT()
  const liveToolLogs = useTeam(selectToolLogs)
  const effectiveToolLogs = toolLogs ?? liveToolLogs
  const data = useMemo(() => summarizeRun(run), [run])
  const hasWrites = useMemo(
    () => runHasWorkspaceWrites(run, messages, effectiveToolLogs),
    [run, messages, effectiveToolLogs]
  )
  if (data === null) {
    return null
  }
  const phaseLabel = t(PHASE_KEYS[data.phase])
  const hasError = data.errorCode !== null || data.errorReason !== null
  const showRetained = data.phase === 'interrupted' && hasWrites
  return (
    <section
      className="kv-closure"
      data-testid="run-summary"
      data-phase={data.phase}
      aria-label={t('chat.runSummary.aria')}
    >
      <header className="kv-closure-head">
        <span className={`kv-closure-mark is-${data.phase}`} aria-hidden="true" />
        <h2 className="kv-closure-title">{t('chat.runSummary.title', { phase: phaseLabel })}</h2>
        {openQuestions > 0 ? (
          <span className="kv-closure-open" data-testid="closure-open-questions">
            {t('chat.mainline.closure.open', { n: openQuestions })}
          </span>
        ) : null}
      </header>

      <p className="kv-closure-conclusion" data-testid="run-summary-conclusion">
        {data.conclusion ?? t('chat.runSummary.noSummary')}
      </p>

      {showRetained ? (
        <p className="kv-closure-note" data-testid="run-summary-retained" role="status">
          {t('chat.runSummary.stoppedFilesRetained')}
        </p>
      ) : null}

      {hasError ? (
        <p className="kv-closure-error" data-testid="run-summary-error">
          <span className="kv-closure-error-label">{t('chat.runSummary.error')}</span>
          {data.errorCode !== null ? (
            <code className="kv-mono">{data.errorCode}</code>
          ) : null}
          {data.errorReason !== null ? <span>{data.errorReason}</span> : null}
        </p>
      ) : null}

      <dl className="kv-closure-facts">
        <div className="kv-closure-fact">
          <dt>{t('chat.runSummary.files')}</dt>
          <dd data-testid="run-summary-files">
            {data.files.length > 0
              ? t('chat.runSummary.fileCount', { count: data.files.length })
              : t('chat.runSummary.noFiles')}
          </dd>
        </div>
        <div className="kv-closure-fact">
          <dt>{t('chat.mainline.closure.evidenceLabel')}</dt>
          <dd data-testid="run-summary-evidence-count">
            {t('chat.runSummary.evidence', { count: data.evidenceCount })}
          </dd>
        </div>
      </dl>

      {data.files.length > 0 ? (
        <details className="kv-closure-files" data-testid="run-summary-evidence">
          <summary className="kv-closure-files-head">
            <span>{t('chat.mainline.closure.filesTitle')}</span>
            <span className="kv-dim" aria-hidden="true">
              {data.files.length}
            </span>
          </summary>
          <ul className="kv-closure-file-list">
            {data.files.map((file) => (
              <li key={file} className="kv-mono">
                {file}
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      {actions !== undefined ? <footer className="kv-closure-actions">{actions}</footer> : null}
    </section>
  )
}
