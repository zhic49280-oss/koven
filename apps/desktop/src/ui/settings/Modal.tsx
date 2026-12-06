/**
 * Settings modal — the design's `dialog > form.modal` block
 * (`docs/ui-redesign/koven-settings.html` §addDialog / §connDialog).
 *
 * Structure is copied class-for-class: `dialog` › `form.modal` ›
 * `modal-head` (h2 + ✕) / `modal-body` / `modal-foot`. The stylesheet in
 * `ui/design/settings.css` already ships those classes, so this file only adds
 * the behaviour the mock got from the browser (`showModal`, Esc, backdrop).
 *
 * It never decides whether a confirm is wired: callers pass `wired={false}`
 * buttons when the backend has no endpoint, so nothing here can fake success.
 */

import { useEffect, useId, useRef } from 'react'
import type { JSX, KeyboardEvent as ReactKeyboardEvent, ReactNode } from 'react'
import { useI18n } from '@/i18n'

export interface ModalProps {
  open: boolean
  title: ReactNode
  onClose: () => void
  /** Everything inside `.modal-body`. */
  children: ReactNode
  /** `.modal-foot` buttons, right-aligned. */
  footer: ReactNode
  /** The design's own element id (`addDialog` / `connDialog`). */
  id?: string
  testId?: string
}

export default function Modal({ open, title, onClose, children, footer, id, testId }: ModalProps): JSX.Element | null {
  const { t } = useI18n()
  const dialogRef = useRef<HTMLDialogElement | null>(null)
  const generated = useId()
  const titleId = `kv-modal-${generated.replace(/:/g, '')}`

  useEffect(() => {
    if (!open) {
      return
    }
    const dialog = dialogRef.current
    if (dialog === null) {
      return
    }
    const restoreTo = document.activeElement instanceof HTMLElement ? document.activeElement : null
    // jsdom and older WebViews have no `showModal()`; the `open` attribute still
    // renders the same markup, so tests and Electron behave alike.
    if (typeof dialog.showModal === 'function') {
      try {
        if (!dialog.open) {
          dialog.showModal()
        }
      } catch {
        // Older engines declare `showModal` but throw "not implemented".
        dialog.setAttribute('open', '')
      }
    } else {
      dialog.setAttribute('open', '')
    }
    return () => {
      if (dialog.open && typeof dialog.close === 'function') {
        dialog.close()
      }
      restoreTo?.focus()
    }
  }, [open])

  if (!open) {
    return null
  }

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDialogElement>): void => {
    if (event.key !== 'Escape') {
      return
    }
    event.preventDefault()
    event.stopPropagation()
    onClose()
  }

  return (
    <dialog
      ref={dialogRef}
      id={id}
      aria-labelledby={titleId}
      data-testid={testId}
      onKeyDown={handleKeyDown}
      onCancel={(event) => {
        // Native Esc: cancel must never confirm anything.
        event.preventDefault()
        onClose()
      }}
      onClick={(event) => {
        // A click on the backdrop targets the dialog element itself.
        if (event.target === event.currentTarget) {
          onClose()
        }
      }}
    >
      <form
        className="modal"
        method="dialog"
        onSubmit={(event) => {
          event.preventDefault()
        }}
      >
        <div className="modal-head">
          <h2 id={titleId}>{title}</h2>
          <button type="button" aria-label={t('common.close')} onClick={onClose}>
            ✕
          </button>
        </div>
        <div className="modal-body">{children}</div>
        <div className="modal-foot">{footer}</div>
      </form>
    </dialog>
  )
}
