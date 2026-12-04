/**
 * Shared confirmation dialog for destructive settings actions (UI language v1 §1.4).
 *
 * Plain overlay div + role="dialog"; no portal library. The dialog:
 * - moves initial focus to Cancel (destructive default is never pre-selected);
 * - closes on Escape and on overlay click;
 * - locks background scroll while open and restores the previous focus on close.
 *
 * The scroll-lock and key helpers are exported so node/SSR tests can verify the
 * real logic without a DOM (this repo's tests do not use jsdom).
 */

import { useEffect, useId, useRef } from 'react'
import type { JSX } from 'react'

export type ConfirmTone = 'danger' | 'default'

export interface ConfirmDialogProps {
  open: boolean
  title: string
  body: string
  confirmLabel: string
  cancelLabel: string
  tone?: ConfirmTone
  onConfirm: () => void
  onCancel: () => void
}

/** Minimal shape needed to freeze body scrolling; a real body satisfies it. */
export interface ScrollLockTarget {
  style: { overflow: string }
}

/** Set overflow=hidden and return the restore function. */
export function lockScroll(target: ScrollLockTarget): () => void {
  const previous = target.style.overflow
  target.style.overflow = 'hidden'
  return () => {
    target.style.overflow = previous
  }
}

export interface CancelKeyEvent {
  key: string
  preventDefault?: () => void
  stopPropagation?: () => void
}

/** Only Escape cancels; returns true when the event was handled. */
export function handleConfirmKeyDown(event: CancelKeyEvent, onCancel: () => void): boolean {
  if (event.key !== 'Escape') {
    return false
  }
  event.preventDefault?.()
  // Keep Escape from also closing the settings shell behind the dialog.
  event.stopPropagation?.()
  onCancel()
  return true
}

export function ConfirmDialog({
  open,
  title,
  body,
  confirmLabel,
  cancelLabel,
  tone = 'default',
  onConfirm,
  onCancel,
}: ConfirmDialogProps): JSX.Element | null {
  const titleId = useId()
  const bodyId = useId()
  const cancelRef = useRef<HTMLButtonElement>(null)
  // Keep the latest cancel callback without re-running focus/scroll setup on every render.
  const cancelHandler = useRef(onCancel)
  useEffect(() => {
    cancelHandler.current = onCancel
  }, [onCancel])

  useEffect(() => {
    if (!open) {
      return undefined
    }
    const previousFocus =
      typeof document === 'undefined' ? null : (document.activeElement as HTMLElement | null)
    const unlock = typeof document === 'undefined' ? () => undefined : lockScroll(document.body)
    // Cancel is the safe default: focus it, never the destructive action.
    cancelRef.current?.focus()

    let detach = (): void => undefined
    if (typeof document !== 'undefined') {
      const listener = (event: KeyboardEvent): void => {
        handleConfirmKeyDown(event, () => cancelHandler.current())
      }
      document.addEventListener('keydown', listener)
      detach = () => {
        document.removeEventListener('keydown', listener)
      }
    }

    return () => {
      detach()
      unlock()
      if (
        previousFocus !== null &&
        typeof previousFocus.focus === 'function' &&
        typeof document !== 'undefined' &&
        document.contains(previousFocus)
      ) {
        previousFocus.focus()
      }
    }
  }, [open])

  if (!open) {
    return null
  }

  return (
    <div
      className="ds-cfg-overlay"
      data-confirm-overlay
      onMouseDown={(event) => {
        // A click that starts on the overlay (not inside the dialog) cancels.
        if (event.target === event.currentTarget) {
          onCancel()
        }
      }}
    >
      <div
        className="ds-cfg-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={bodyId}
        data-confirm-dialog
      >
        <h2 className="ds-cfg-dialog__title" id={titleId}>
          {title}
        </h2>
        <p className="ds-cfg-dialog__body" id={bodyId}>
          {body}
        </p>
        <div className="ds-cfg-dialog__acts">
          <button
            ref={cancelRef}
            type="button"
            className="ds-cfg-btn"
            data-confirm-cancel
            onClick={onCancel}
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            className={`ds-cfg-btn${tone === 'danger' ? ' ds-cfg-btn--danger-solid' : ' ds-cfg-btn--primary'}`}
            data-confirm-accept
            onClick={onConfirm}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}
