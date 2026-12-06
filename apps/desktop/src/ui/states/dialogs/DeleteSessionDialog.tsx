/**
 * 02 · Delete session — `docs/ui-redesign/koven-states.html` §02.
 *
 * The only honest version of this dialog is a real one: typing the session name
 * unlocks the button, and pressing it sends `DELETE /api/v1/sessions/{id}` exactly
 * once. On success the dialog closes and a toast reports it; on failure the
 * dialog stays open with the real message from `ApiError` — it never closes as if
 * the session were gone.
 */

import { useState } from 'react'
import type { JSX, ReactNode } from 'react'
import ConfirmDialog from '../ConfirmDialog'
import { deleteSession } from '../sessionApi'
import { useToast } from '../Toast'
import { useT } from '@/i18n'

export interface DeleteSessionPayload {
  sessionId: string
  /** Name the user must type; usually the run title (`RUN 03`). */
  name: string
  /** Second line of the header, from real session data. */
  subtitle?: ReactNode
  /** Real things that disappear, one line each; empty → the generic line. */
  impacts?: ReactNode[]
  onDeleted?: (sessionId: string) => void
}

export interface DeleteSessionDialogProps extends DeleteSessionPayload {
  open: boolean
  onClose: () => void
}

function trashIcon(): JSX.Element {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7">
      <path d="M4 6h12M8 6V4.6h4V6M6.2 6l.7 10h6.2l.7-10" />
    </svg>
  )
}

export default function DeleteSessionDialog({
  open,
  onClose,
  sessionId,
  name,
  subtitle,
  impacts = [],
  onDeleted,
}: DeleteSessionDialogProps): JSX.Element | null {
  const t = useT()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const submit = (): void => {
    if (busy) {
      return
    }
    setBusy(true)
    setError(null)
    void (async () => {
      try {
        await deleteSession(sessionId)
        toast.success(t('states.delete.doneTitle'), t('states.delete.doneDesc'))
        onDeleted?.(sessionId)
        setBusy(false)
        onClose()
      } catch (failure) {
        const message = failure instanceof Error ? failure.message : String(failure)
        setError(message)
        setBusy(false)
        toast.error(t('states.delete.failedTitle'), message)
      }
    })()
  }

  return (
    <ConfirmDialog
      open={open}
      onClose={onClose}
      tone="danger"
      icon={trashIcon()}
      title={t('states.delete.title', { name })}
      subtitle={subtitle}
      intro={t('states.delete.intro')}
      impacts={impacts.length === 0 ? [t('states.delete.impactFallback')] : impacts}
      requireText={{
        value: name,
        label: t('states.delete.typeLabel'),
        hint: t('states.delete.hint'),
        mismatchHint: t('states.delete.mismatch'),
      }}
      confirmLabel={t('states.delete.confirm')}
      busy={busy}
      onConfirm={submit}
      testId="kv-delete-session"
    >
      {error === null ? null : (
        <div className="warnbox" role="alert" data-testid="kv-delete-session-error">
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7">
            <path d="M8 2.6 14 13H2z" />
            <path d="M8 6.6v3M8 11.4h.01" />
          </svg>
          <span>{error}</span>
        </div>
      )}
    </ConfirmDialog>
  )
}
