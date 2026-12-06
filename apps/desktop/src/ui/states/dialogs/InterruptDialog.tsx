/**
 * 04 · Interrupt a run — `docs/ui-redesign/koven-states.html` §04.
 *
 * The design offers three ways to end a run. The real endpoint
 * (`POST /sessions/{id}/runs/{id}/interrupt`) takes **no parameters**: it cancels
 * the session's workers and marks unfinished cards interrupted. It cannot keep the
 * run in the background and cannot discard the run, so those two options stay
 * visible but `data-wired="false"` + disabled; the selected (and only executable)
 * option is «停止运行», which is what the endpoint actually does.
 */

import { useState } from 'react'
import type { JSX } from 'react'
import Dialog from '../Dialog'
import { interruptRun } from '@/api/client'
import { useToast } from '../Toast'
import { useT } from '@/i18n'

export interface InterruptPayload {
  sessionId: string
  runId: string
  /** Real number of tasks still running. */
  runningCount: number
  /** Files already changed by this run, when known. */
  filesChanged?: number
  onStopped?: (result: { cancelledWorkers: number; stoppedCards: string[] }) => void
}

export interface InterruptDialogProps extends InterruptPayload {
  open: boolean
  onClose: () => void
}

type StopMode = 'background' | 'stop' | 'discard'

export default function InterruptDialog({
  open,
  onClose,
  sessionId,
  runId,
  runningCount,
  filesChanged,
  onStopped,
}: InterruptDialogProps): JSX.Element | null {
  const t = useT()
  const toast = useToast()
  const [mode, setMode] = useState<StopMode>('stop')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (!open) {
    return null
  }

  const submit = (): void => {
    if (busy || mode !== 'stop') {
      return
    }
    setBusy(true)
    setError(null)
    void (async () => {
      try {
        const result = await interruptRun(sessionId, runId)
        toast.success(
          t('states.interrupt.stoppedTitle'),
          t('states.interrupt.stoppedDesc', {
            workers: result.cancelled_workers,
            cards: result.stopped_cards.length,
          })
        )
        onStopped?.({ cancelledWorkers: result.cancelled_workers, stoppedCards: result.stopped_cards })
        setBusy(false)
        onClose()
      } catch (failure) {
        const message = failure instanceof Error ? failure.message : String(failure)
        setError(message)
        setBusy(false)
        toast.error(t('states.interrupt.failedTitle'), message)
      }
    })()
  }

  const options: Array<{ id: StopMode; title: string; desc: string; wired: boolean; k?: string }> = [
    {
      id: 'background',
      title: t('states.interrupt.background'),
      desc: t('states.interrupt.backgroundDesc'),
      wired: false,
      k: '—',
    },
    { id: 'stop', title: t('states.interrupt.stop'), desc: t('states.interrupt.stopDesc'), wired: true },
    {
      id: 'discard',
      title: t('states.interrupt.discard'),
      desc: t('states.interrupt.discardDesc'),
      wired: false,
      k: '—',
    },
  ]

  const footerLabel =
    mode === 'background'
      ? t('states.interrupt.backgroundGo')
      : mode === 'discard'
        ? t('states.interrupt.discardGo')
        : t('states.interrupt.stopGo')

  return (
    <Dialog
      open={open}
      onClose={onClose}
      tone="warn"
      icon={
        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7">
          <rect x="5.4" y="5.4" width="9.2" height="9.2" rx="1.6" />
        </svg>
      }
      title={t('states.interrupt.title', { count: runningCount })}
      subtitle={t('states.interrupt.sub')}
      dismissible={!busy}
      testId="kv-interrupt-run"
      actions={
        <>
          <button type="button" className="btn ghost" data-close="" disabled={busy} onClick={onClose}>
            {t('common.cancel')}
          </button>
          <button
            type="button"
            className={mode === 'discard' ? 'btn danger' : 'btn'}
            disabled={busy || mode !== 'stop'}
            data-wired={mode === 'stop' ? 'true' : 'false'}
            data-testid="kv-interrupt-run-confirm"
            onClick={submit}
          >
            {footerLabel}
          </button>
        </>
      }
    >
      <div role="radiogroup" aria-label={t('states.interrupt.group')} style={{ display: 'grid', gap: 6 }}>
        {options.map((option) => (
          <button
            key={option.id}
            type="button"
            className="opt"
            role="radio"
            aria-checked={mode === option.id}
            data-stop={option.id}
            data-wired={option.wired ? 'true' : 'false'}
            disabled={!option.wired}
            onClick={() => {
              setMode(option.id)
            }}
          >
            <span className="radio" />
            <span>
              <b>{option.title}</b>
              <small>{option.desc}</small>
            </span>
            <span className="k">{option.wired ? '' : option.k}</span>
          </button>
        ))}
      </div>

      {mode === 'discard' && filesChanged !== undefined ? (
        <div className="warnbox" data-testid="kv-interrupt-discard-warn">
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7">
            <path d="M8 2.6 14 13H2z" />
            <path d="M8 6v3M8 11h.01" />
          </svg>
          <span>{t('states.interrupt.discardWarn', { count: filesChanged })}</span>
        </div>
      ) : null}

      <p className="hint" data-testid="kv-unwired-note">
        {t('states.interrupt.unwired')}
      </p>
      {error === null ? null : <span className="hint err">{error}</span>}
    </Dialog>
  )
}
