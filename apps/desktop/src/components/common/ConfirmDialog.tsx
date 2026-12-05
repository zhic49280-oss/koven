/**
 * ConfirmDialog (UI redesign W2) — destructive confirmation from §02.
 *
 * The dialog states the consequence before asking for a decision: `impact`
 * lists what will actually disappear. When the operation is unrecoverable the
 * caller passes `requireText` and the confirm button stays disabled until the
 * user types that exact text, so a single Enter can never delete a run.
 *
 * Backdrop clicks never close a destructive dialog (Esc = cancel still works).
 */

import { useEffect, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { useT } from '@/i18n'
import { Button } from './Button'
import { Dialog } from './Dialog'
import { Field, Input } from './Field'
import './common.css'

export interface ConfirmDialogProps {
  open: boolean
  title: string
  description?: string
  /** Bullet list of consequences, or a custom node. */
  impact?: ReadonlyArray<string> | ReactNode
  confirmLabel: string
  cancelLabel?: string
  /** Exact text the user must type to unlock the confirm button. */
  requireText?: string
  busy?: boolean
  tone?: 'danger' | 'warn'
  onConfirm: () => void
  onClose: () => void
}

/** Guard shared with the unit tests: empty requirement means always unlocked. */
export function isConfirmUnlocked(typed: string, requireText?: string): boolean {
  if (!requireText) {
    return true
  }
  return typed.trim() === requireText
}

export function ConfirmDialog({
  open,
  title,
  description,
  impact,
  confirmLabel,
  cancelLabel,
  requireText,
  busy = false,
  tone = 'danger',
  onConfirm,
  onClose,
}: ConfirmDialogProps): JSX.Element | null {
  const t = useT()
  const [typed, setTyped] = useState('')

  useEffect(() => {
    if (open) {
      setTyped('')
    }
  }, [open])

  const unlocked = isConfirmUnlocked(typed, requireText)
  const impactLines = Array.isArray(impact) && impact.every((item) => typeof item === 'string') ? impact : null

  return (
    <Dialog
      open={open}
      title={title}
      description={description}
      tone={tone}
      destructive
      onClose={onClose}
      actions={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {cancelLabel ?? t('common.cancel')}
          </Button>
          <Button variant="danger" onClick={onConfirm} disabled={!unlocked} loading={busy}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      {impactLines ? (
        <div className="kv-confirm__impact">
          <div className="kv-confirm__impact-title">{t('confirm.impact')}</div>
          <ul className="kv-confirm__impact-list">
            {impactLines.map((line, index) => (
              <li key={`${index}-${line}`}>
                <span className="kv-confirm__bullet" aria-hidden />
                <span>{line}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        impact
      )}
      {requireText ? (
        <Field label={t('confirm.typeLabel', { text: requireText })}>
          <Input
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            autoComplete="off"
            spellCheck={false}
            className="kv-confirm__input"
          />
        </Field>
      ) : null}
    </Dialog>
  )
}
