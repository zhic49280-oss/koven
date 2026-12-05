/**
 * Dialog (UI redesign W2) — modal layer from koven-states.html §01 / §13.
 *
 * Rules implemented here:
 * - `role="dialog"` + `aria-modal`, labelled by the title, described by the
 *   optional description;
 * - Esc closes (always equals cancel), backdrop click closes too unless the
 *   dialog is destructive or `closeOnBackdrop` is false;
 * - focus enters the panel on open (first operable item, never the close
 *   button), Tab cycles inside, and focus returns to the trigger on close.
 *
 * The panel is rendered in a portal on top of the app; z-index 70/71 is taken
 * from the overlay layer defined in the design (toast sits above at 80).
 */

import { Info, TriangleAlert, X } from 'lucide-react'
import { useId, useRef } from 'react'
import type { JSX, KeyboardEvent, MouseEvent, ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useT } from '@/i18n'
import { IconButton } from './Button'
import { cn } from './cn'
import { trapTabKey, useEscape, useModalFocus } from './overlay'
import './common.css'

export type DialogTone = 'neutral' | 'danger' | 'warn' | 'accent'

export interface DialogProps {
  open: boolean
  title: string
  description?: string
  tone?: DialogTone
  /** `lg` is the 640px form width; default is the 520px decision width. */
  size?: 'md' | 'lg'
  icon?: ReactNode
  children?: ReactNode
  actions: ReactNode
  onClose: () => void
  /** Destructive dialogs only close on Esc; a stray backdrop click must not discard input. */
  destructive?: boolean
  closeOnBackdrop?: boolean
  className?: string
}

/** Portal wrapper that degrades to inline rendering during SSR. */
export function OverlayPortal({ children }: { children: ReactNode }): JSX.Element {
  if (typeof document === 'undefined') {
    return <>{children}</>
  }
  return createPortal(children, document.body)
}

const TONE_ICON: Record<DialogTone, ReactNode> = {
  neutral: null,
  danger: <TriangleAlert aria-hidden />,
  warn: <TriangleAlert aria-hidden />,
  accent: <Info aria-hidden />,
}

export function Dialog({
  open,
  title,
  description,
  tone = 'neutral',
  size = 'md',
  icon,
  children,
  actions,
  onClose,
  destructive = false,
  closeOnBackdrop,
  className,
}: DialogProps): JSX.Element | null {
  const t = useT()
  const panelRef = useRef<HTMLDivElement>(null)
  const titleId = useId()
  const descriptionId = useId()

  useEscape(open, onClose, panelRef)
  useModalFocus(open, panelRef)

  if (!open) {
    return null
  }

  const backdropCloses = closeOnBackdrop ?? !destructive
  const handleBackdrop = (event: MouseEvent<HTMLDivElement>): void => {
    if (event.target !== event.currentTarget || !backdropCloses) {
      return
    }
    onClose()
  }
  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>): void => {
    trapTabKey(event, panelRef.current)
  }
  const glyph = icon ?? TONE_ICON[tone]

  return (
    <OverlayPortal>
      <div className="kv-overlay" data-testid="dialog-overlay" onMouseDown={handleBackdrop}>
        <div
          ref={panelRef}
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
          aria-describedby={description ? descriptionId : undefined}
          tabIndex={-1}
          className={cn('kv-dialog', `kv-dialog--${tone}`, size === 'lg' && 'kv-dialog--lg', className)}
          onKeyDown={handleKeyDown}
        >
          <div className="kv-dialog__accent" aria-hidden />
          <header className="kv-dialog__head">
            {glyph ? <span className="kv-dialog__icon">{glyph}</span> : null}
            <div className="kv-dialog__titles">
              <h2 id={titleId} className="kv-dialog__title">
                {title}
              </h2>
              {description ? (
                <p id={descriptionId} className="kv-dialog__desc">
                  {description}
                </p>
              ) : null}
            </div>
            <IconButton
              label={t('common.close')}
              icon={<X aria-hidden />}
              className="kv-dialog__close"
              data-autofocus-skip
              onClick={onClose}
            />
          </header>
          {children ? <div className="kv-dialog__body kv-scroll">{children}</div> : null}
          <footer className="kv-dialog__foot">
            <div className="kv-dialog__actions">{actions}</div>
          </footer>
        </div>
      </div>
    </OverlayPortal>
  )
}
