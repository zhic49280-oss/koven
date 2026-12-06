/**
 * Modal base — the design's `dialog` block (`docs/ui-redesign/koven-states.html` §01/§02/§13).
 *
 * Everything the mock got from the browser for free is implemented here, because
 * the app has to behave the same in Electron, in a plain browser and in jsdom:
 *
 * - `showModal()` when available, `open` attribute otherwise (same markup, same CSS);
 * - Esc = cancel (never confirm), backdrop click = cancel, ✕ = cancel;
 * - focus moves to the first *operable* control (not the ✕ button) on open and
 *   returns to the element that opened the dialog on close;
 * - Tab / Shift+Tab cycle inside the dialog and never escape to the page behind.
 *
 * The dialog is rendered inside a `.kv-states-root` wrapper so it can use the
 * design's scoped stylesheet; `showModal()` still puts it in the top layer.
 */

import { useEffect, useId, useRef } from 'react'
import type { JSX, KeyboardEvent as ReactKeyboardEvent, ReactNode } from 'react'
import { useT } from '@/i18n'
import './states.css'

export type DialogTone = 'danger' | 'warn' | 'accent' | 'none'

const FOCUSABLE = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',')

/** Every element inside `root` that can take focus, in DOM order. */
export function focusableWithin(root: HTMLElement | null): HTMLElement[] {
  if (root === null) {
    return []
  }
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (element) => element.getAttribute('aria-hidden') !== 'true'
  )
}

export interface DialogProps {
  open: boolean
  onClose: () => void
  tone?: DialogTone
  /** `.dlg-ico` content; omit to render the dialog without an icon square. */
  icon?: ReactNode
  title: ReactNode
  subtitle?: ReactNode
  /** The design's 640px variant (form / approval / merge). */
  wide?: boolean
  /** Everything inside `.dlg-body`. */
  children?: ReactNode
  /** Right-aligned buttons; a `.spacer` is inserted before them. */
  actions?: ReactNode
  /** Left side of the footer (hint / Esc reminder). */
  footerHint?: ReactNode
  /** `false` while submitting: Esc and backdrop stop closing the dialog. */
  dismissible?: boolean
  /** Extra class on the `dialog` element (the design's own modifiers). */
  className?: string
  testId?: string
  labelledBy?: string
}

function toneClass(tone: DialogTone): string {
  return tone === 'none' ? '' : tone
}

export default function Dialog({
  open,
  onClose,
  tone = 'none',
  icon,
  title,
  subtitle,
  wide = false,
  children,
  actions,
  footerHint,
  dismissible = true,
  className,
  testId,
  labelledBy,
}: DialogProps): JSX.Element | null {
  const dialogRef = useRef<HTMLDialogElement | null>(null)
  const generatedId = useId()
  const t = useT()
  const titleId = labelledBy ?? `kv-dlg-${generatedId.replace(/:/g, '')}`

  useEffect(() => {
    if (!open) {
      return
    }
    const dialog = dialogRef.current
    if (dialog === null) {
      return
    }
    const restoreTo = document.activeElement instanceof HTMLElement ? document.activeElement : null

    if (typeof dialog.showModal === 'function') {
      if (!dialog.open) {
        dialog.showModal()
      }
    } else {
      dialog.setAttribute('open', '')
    }

    // Focus the first operable control — the design explicitly skips the ✕.
    const timer = window.setTimeout(() => {
      const candidates = focusableWithin(dialog).filter((element) => !element.hasAttribute('data-close'))
      const target = candidates[0] ?? focusableWithin(dialog)[0]
      target?.focus()
    }, 0)

    return () => {
      window.clearTimeout(timer)
      if (dialog.open && typeof dialog.close === 'function') {
        dialog.close()
      }
      // The trigger may already be gone (list re-render); focusing a detached
      // element is a no-op, so this is safe either way.
      restoreTo?.focus()
    }
  }, [open])

  if (!open) {
    return null
  }

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDialogElement>): void => {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      if (dismissible) {
        onClose()
      }
      return
    }
    if (event.key !== 'Tab') {
      return
    }
    const dialog = dialogRef.current
    // The ✕ is deliberately outside the Tab cycle: the design puts the first
    // operable control first and never the close button.
    const all = focusableWithin(dialog)
    const cycle = all.filter((element) => !element.hasAttribute('data-close'))
    const items = cycle.length === 0 ? all : cycle
    if (items.length === 0) {
      return
    }
    const first = items[0]
    const last = items[items.length - 1]
    const active = document.activeElement
    const inside = dialog !== null && active instanceof Node && dialog.contains(active)
    if (event.shiftKey && (!inside || active === first)) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && (!inside || active === last)) {
      event.preventDefault()
      first.focus()
    }
  }

  return (
    <div className="kv-states-root">
      <dialog
        ref={dialogRef}
        className={[wide ? 'wide' : '', className ?? ''].filter((item) => item.length > 0).join(' ')}
        aria-labelledby={titleId}
        data-testid={testId}
        onKeyDown={handleKeyDown}
        onClick={(event) => {
          // The dialog element itself is the backdrop area; clicks inside the
          // body never target it.
          if (event.target === event.currentTarget && dismissible) {
            onClose()
          }
        }}
        onCancel={(event) => {
          event.preventDefault()
          if (dismissible) {
            onClose()
          }
        }}
      >
        <div className={`dlg-top${tone === 'none' ? '' : ` ${toneClass(tone)}`}`} />
        <div className="dlg-head">
          {icon === undefined ? null : <span className={`dlg-ico${tone === 'none' ? '' : ` ${toneClass(tone)}`}`}>{icon}</span>}
          <div>
            <h2 id={titleId}>{title}</h2>
            {subtitle === undefined ? null : <div className="sub">{subtitle}</div>}
          </div>
          <button
            type="button"
            className="x"
            aria-label={t('common.close')}
            data-close=""
            onClick={onClose}
          >
            <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8">
              <path d="M4 4l8 8M12 4l-8 8" />
            </svg>
          </button>
        </div>
        <div className="dlg-body">{children}</div>
        <div className="dlg-foot">
          {footerHint === undefined ? null : <span className="hint">{footerHint}</span>}
          <span className="spacer" />
          {actions}
        </div>
      </dialog>
    </div>
  )
}

/** The design's `<kbd>Esc</kbd> 取消` footer hint. */
export function EscHint(): JSX.Element {
  const t = useT()
  return (
    <>
      <kbd>Esc</kbd>
      {t('states.dialog.escCancel')}
    </>
  )
}
