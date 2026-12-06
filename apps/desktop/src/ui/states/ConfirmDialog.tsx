/**
 * Confirmation dialog — `docs/ui-redesign/koven-states.html` §02.
 *
 * Destructive actions state their consequences line by line instead of shouting in
 * red, and irreversible ones additionally require typing a name (`requireText`)
 * before the primary button unlocks. While locked there is exactly one
 * high-weight button on screen: the primary stays `disabled`.
 *
 * `children` is the slot for extra evidence a dialog needs (the merge gate's check
 * list, the approval command block) between the intro and the impact list.
 */

import { useEffect, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import Dialog, { EscHint } from './Dialog'
import type { DialogTone } from './Dialog'
import { useT } from '@/i18n'
import './states.css'

export interface RequireText {
  /** Exact, case-sensitive text that unlocks the action. */
  value: string
  /** Label before the mono value; defaults to "输入". */
  label?: ReactNode
  hint?: ReactNode
  /** Shown instead of `hint` once the user typed something that does not match. */
  mismatchHint?: ReactNode
  /** Placeholder; defaults to the value itself. */
  placeholder?: string
}

export interface ConfirmDialogProps {
  open: boolean
  onClose: () => void
  tone?: DialogTone
  icon?: ReactNode
  title: ReactNode
  subtitle?: ReactNode
  wide?: boolean
  /** Sentence that introduces the impact list. */
  intro?: ReactNode
  /** Evidence block rendered before the impact list. */
  children?: ReactNode
  /** What disappears, one line each. */
  impacts?: ReactNode[]
  requireText?: RequireText
  confirmLabel: ReactNode
  cancelLabel?: ReactNode
  /** Disables both buttons while the request is in flight. */
  busy?: boolean
  /** Extra gate from the caller (e.g. "no gate results yet"). */
  confirmDisabled?: boolean
  /** `false` = this action has no write path in this build (marked in the DOM). */
  confirmWired?: boolean
  onConfirm: () => void
  testId?: string
}

function tick(): JSX.Element {
  return (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <path d="M2.5 8.5 6 12l7.5-8" />
    </svg>
  )
}

export default function ConfirmDialog({
  open,
  onClose,
  tone = 'danger',
  icon,
  title,
  subtitle,
  wide = false,
  intro,
  children,
  impacts = [],
  requireText,
  confirmLabel,
  cancelLabel,
  busy = false,
  confirmDisabled = false,
  confirmWired = true,
  onConfirm,
  testId,
}: ConfirmDialogProps): JSX.Element | null {
  const t = useT()
  const [typed, setTyped] = useState('')

  // Re-opening must never inherit the previous attempt's text.
  useEffect(() => {
    if (!open) {
      setTyped('')
    }
  }, [open])

  const unlocked = requireText === undefined || typed.trim() === requireText.value
  const showMismatch = requireText !== undefined && typed.length > 0 && !unlocked

  if (!open) {
    return null
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      tone={tone}
      icon={icon}
      title={title}
      subtitle={subtitle}
      wide={wide}
      dismissible={!busy}
      testId={testId}
      footerHint={<EscHint />}
      actions={
        <>
          <button type="button" className="btn ghost" data-close="" disabled={busy} onClick={onClose}>
            {cancelLabel ?? t('common.cancel')}
          </button>
          <button
            type="button"
            className={tone === 'danger' ? 'btn danger' : tone === 'accent' ? 'btn pri' : 'btn'}
            disabled={!unlocked || busy || confirmDisabled || !confirmWired}
            data-gate={requireText === undefined ? 'none' : unlocked ? 'unlocked' : 'locked'}
            data-wired={confirmWired ? undefined : 'false'}
            data-testid={testId === undefined ? undefined : `${testId}-confirm`}
            onClick={onConfirm}
          >
            {confirmLabel}
          </button>
        </>
      }
    >
      {intro === undefined ? null : <p>{intro}</p>}
      {children}
      {impacts.length === 0 ? null : (
        <ul className="impact">
          {impacts.map((impact, index) => (
            <li key={index}>
              {tick()}
              <span>{impact}</span>
            </li>
          ))}
        </ul>
      )}
      {requireText === undefined ? null : (
        <div className="field">
          <label htmlFor="kv-confirm-text">
            {requireText.label ?? t('states.delete.typeLabel')}{' '}
            <span className="mono" style={{ color: 'var(--fg)' }}>
              {requireText.value}
            </span>
          </label>
          <input
            id="kv-confirm-text"
            className={`input${showMismatch ? ' err' : ''}`}
            value={typed}
            placeholder={requireText.placeholder ?? requireText.value}
            autoComplete="off"
            spellCheck={false}
            data-testid={testId === undefined ? undefined : `${testId}-input`}
            onChange={(event) => {
              setTyped(event.target.value)
            }}
          />
          <span className={`hint${showMismatch ? ' err' : ''}`} role={showMismatch ? 'alert' : undefined}>
            {showMismatch ? requireText.mismatchHint ?? t('states.delete.mismatch') : requireText.hint ?? t('states.delete.hint')}
          </span>
        </div>
      )}
    </Dialog>
  )
}
