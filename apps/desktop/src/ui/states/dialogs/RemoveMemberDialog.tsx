/**
 * 02 · Remove member — `docs/ui-redesign/koven-states.html` §02.
 *
 * A member with unfinished tasks cannot simply walk out: the dialog asks who takes
 * them over, and lists the tasks. When nothing is pending it degrades to a plain
 * second confirmation without the hand-over select (the design's own rule).
 *
 * There is no member-write endpoint in this build, so `onRemove` is absent: the
 * dialog keeps the whole design, marks the submit `data-wired="false"` and leaves
 * it disabled. It never pretends the removal happened.
 */

import { useState } from 'react'
import type { JSX } from 'react'
import Dialog from '../Dialog'
import FormField from '../FormField'
import { useT } from '@/i18n'
import Portrait from '@/ui/workspace/Portrait'

export interface PendingTask {
  id: string
  title: string
}

export interface TakeoverCandidate {
  id: string
  label: string
}

export interface RemoveMemberPayload {
  memberId: string
  name: string
  /** Already-localised role label (`t('roles.security')`). */
  role: string
  /** Portrait frame key (`security`, `backend`, ... or `neutral`). */
  portraitRole?: string
  /** Preformatted join date; omit when unknown. */
  joinedAt?: string
  runCount?: number
  pendingTasks?: PendingTask[]
  candidates?: TakeoverCandidate[]
  /** Absent = no write path in this build → submit disabled + `data-wired="false"`. */
  onRemove?: (input: { memberId: string; ownerId: string | null }) => Promise<void> | void
}

export interface RemoveMemberDialogProps extends RemoveMemberPayload {
  open: boolean
  onClose: () => void
}

function removeIcon(): JSX.Element {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7">
      <circle cx="8" cy="7" r="2.6" />
      <path d="M3 16c.6-2.8 2.6-4 5-4s4.4 1.2 5 4" />
      <path d="m13 8 4 4m0-4-4 4" />
    </svg>
  )
}

export default function RemoveMemberDialog({
  open,
  onClose,
  memberId,
  name,
  role,
  portraitRole = 'neutral',
  joinedAt,
  runCount,
  pendingTasks = [],
  candidates = [],
  onRemove,
}: RemoveMemberDialogProps): JSX.Element | null {
  const t = useT()
  const [owner, setOwner] = useState(candidates[0]?.id ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (!open) {
    return null
  }

  const wired = onRemove !== undefined
  const pending = pendingTasks.length
  const needsOwner = pending > 0
  const canSubmit = wired && !busy && (needsOwner ? owner.length > 0 && candidates.length > 0 : true)

  const submit = (): void => {
    if (!canSubmit || onRemove === undefined) {
      return
    }
    setBusy(true)
    setError(null)
    void (async () => {
      try {
        await onRemove({ memberId, ownerId: needsOwner ? owner : null })
        setBusy(false)
        onClose()
      } catch (failure) {
        setError(failure instanceof Error ? failure.message : String(failure))
        setBusy(false)
      }
    })()
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      tone="warn"
      icon={removeIcon()}
      title={t('states.remove.title', { name })}
      subtitle={
        needsOwner
          ? t('states.remove.sub', { role, count: pending })
          : t('states.remove.plainSub', { role })
      }
      dismissible={!busy}
      testId="kv-remove-member"
      actions={
        <>
          <button type="button" className="btn ghost" data-close="" disabled={busy} onClick={onClose}>
            {t('common.cancel')}
          </button>
          <button
            type="button"
            className="btn danger"
            disabled={!canSubmit}
            data-wired={wired ? 'true' : 'false'}
            data-testid="kv-remove-member-confirm"
            onClick={submit}
          >
            {needsOwner ? t('states.remove.confirm') : t('states.remove.plainConfirm')}
          </button>
        </>
      }
    >
      <div className="impact" style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
        <Portrait role={portraitRole} className="md" />
        <div>
          <div style={{ fontSize: 12.5, fontWeight: 500 }}>
            {name} · {role}
          </div>
          {joinedAt === undefined && runCount === undefined ? null : (
            <div style={{ fontSize: 11, color: 'var(--muted)' }}>
              {t('states.remove.joined', {
                date: joinedAt ?? t('states.budget.unknown'),
                runs: runCount ?? 0,
              })}
            </div>
          )}
        </div>
      </div>
      <p>{needsOwner ? t('states.remove.intro', { count: pending }) : t('states.remove.plainIntro')}</p>
      {needsOwner && candidates.length > 0 ? (
        <FormField
          id="kv-remove-owner"
          as="select"
          label={t('states.remove.ownerLabel')}
          hint={t('states.remove.ownerHint', {
            count: pending,
            titles: pendingTasks.map((task) => task.title).join('、'),
          })}
          value={owner}
          options={candidates.map((candidate) => ({ value: candidate.id, label: candidate.label }))}
          testId="kv-remove-member-owner"
          onChange={(value) => {
            setOwner(value)
          }}
        />
      ) : null}
      {wired ? null : (
        <p className="hint" data-testid="kv-unwired-note">
          {t('states.remove.unwired')}
        </p>
      )}
      {error === null ? null : <span className="hint err">{error}</span>}
    </Dialog>
  )
}
