/**
 * 06 · Merge gate — `docs/ui-redesign/koven-states.html` §06.
 *
 * Gate items, conflicting files and (when needed) the forced-merge gesture all sit
 * on one screen. When every check passes the primary button is a plain merge; when
 * one fails the button becomes "强制合并" and stays locked until the user types
 * `merge`. With no gate results at all it refuses to merge — the design says run
 * the checks first, and inventing a green button would be a lie.
 */

import { useState } from 'react'
import type { JSX } from 'react'
import ConfirmDialog from '../ConfirmDialog'
import { useToast } from '../Toast'
import { useT } from '@/i18n'

export type MergeCheckState = 'pass' | 'fail' | 'skip'

export interface MergeCheck {
  id: string
  /** Already localised by the caller (类型检查 / 单元测试 / ...). */
  label: string
  state: MergeCheckState
  /** Right-hand mono detail (`0 error`, `142 pass`, `2 diff`). */
  meta?: string
}

export interface MergeGatePayload {
  /** Branch the merge lands on, e.g. `main`. */
  target: string
  branch: string
  /** Unknown → the subtitle omits it instead of printing a fake 0. */
  commitCount?: number
  memberCount?: number
  checks: MergeCheck[]
  /** Real conflicting paths; empty → the block is not rendered. */
  conflictFiles?: string[]
  conflictNote?: string
  /** The real merge call (e.g. `mergeSession`); absent → cannot submit. */
  onMerge?: () => Promise<unknown> | unknown
  onMerged?: () => void
}

export interface MergeGateDialogProps extends MergeGatePayload {
  open: boolean
  onClose: () => void
}

const FORCE_TEXT = 'merge'

function checkIcon(state: MergeCheckState): JSX.Element {
  if (state === 'pass') {
    return (
      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
        <path d="M2.5 8.5 6 12l7.5-8" />
      </svg>
    )
  }
  if (state === 'fail') {
    return (
      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
        <path d="M4 4l8 8M12 4l-8 8" />
      </svg>
    )
  }
  return (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <path d="M4 8h8" />
    </svg>
  )
}

export default function MergeGateDialog({
  open,
  onClose,
  target,
  branch,
  commitCount,
  memberCount,
  checks,
  conflictFiles = [],
  conflictNote,
  onMerge,
  onMerged,
}: MergeGateDialogProps): JSX.Element | null {
  const t = useT()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (!open) {
    return null
  }

  const wired = onMerge !== undefined
  const failing = checks.filter((check) => check.state === 'fail').length
  const forced = failing > 0
  const ready = checks.length > 0
  const noMerge = !ready || !wired

  const submit = (): void => {
    if (busy || noMerge || onMerge === undefined) {
      return
    }
    setBusy(true)
    setError(null)
    void (async () => {
      try {
        await onMerge()
        toast.success(t('states.merge.doneTitle', { target }), t('states.merge.doneDesc', { branch }))
        onMerged?.()
        setBusy(false)
        onClose()
      } catch (failure) {
        const message = failure instanceof Error ? failure.message : String(failure)
        setError(message)
        setBusy(false)
        toast.error(t('states.merge.failedTitle'), message)
      }
    })()
  }

  return (
    <ConfirmDialog
      open={open}
      onClose={onClose}
      tone={forced ? 'warn' : 'accent'}
      icon={
        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7">
          <circle cx="6" cy="5" r="2" />
          <circle cx="6" cy="15" r="2" />
          <circle cx="14" cy="10" r="2" />
          <path d="M6 7v6M8 6.6c2 .6 4 1.6 4 3.4" />
        </svg>
      }
      title={t('states.merge.title', { target })}
      subtitle={
        commitCount === undefined || memberCount === undefined
          ? t('states.merge.subShort', { branch })
          : t('states.merge.sub', { branch, commits: commitCount, members: memberCount })
      }
      wide
      busy={busy}
      requireText={
        forced
          ? {
              value: FORCE_TEXT,
              label: t('states.merge.requireLabel'),
              hint: t('states.merge.forceHint', { count: failing }),
              mismatchHint: t('states.merge.forceHint', { count: failing }),
            }
          : undefined
      }
      confirmLabel={forced ? t('states.merge.force') : t('states.merge.confirm')}
      cancelLabel={t('states.merge.back')}
      confirmDisabled={noMerge}
      confirmWired={wired}
      onConfirm={submit}
      testId="kv-merge-gate"
    >
      {ready ? (
        <ul className="check" data-testid="kv-merge-checks">
          {checks.map((check) => (
            <li key={check.id} className={check.state === 'pass' ? 'pass' : check.state === 'fail' ? 'fail' : ''}>
              {checkIcon(check.state)}
              <span>{check.label}</span>
              <span className="m">{check.meta ?? ''}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="hint" data-testid="kv-merge-no-checks">
          {t('states.merge.noChecks')}
        </p>
      )}

      {conflictFiles.length === 0 ? null : (
        <div className="impact">
          <div style={{ fontSize: 11, color: 'var(--muted)', marginBottom: 4 }}>
            {t('states.merge.conflictTitle')}
          </div>
          {conflictFiles.map((file) => (
            <div key={file} className="mono" style={{ fontSize: 11, color: 'oklch(88% .03 40)' }}>
              {file}
            </div>
          ))}
          {conflictNote === undefined ? null : (
            <div className="hint" style={{ marginTop: 3 }}>
              {conflictNote}
            </div>
          )}
        </div>
      )}

      {ready && !forced ? <p className="hint ok">{t('states.merge.passing')}</p> : null}
      {wired ? null : (
        <p className="hint" data-testid="kv-unwired-note">
          {t('states.merge.unwired')}
        </p>
      )}
      {error === null ? null : <span className="hint err">{error}</span>}
    </ConfirmDialog>
  )
}
