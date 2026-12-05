/**
 * Sheet (UI redesign W2) — right-side drawer from koven-states.html §01 / §08.
 *
 * 352px wide by default (min(352px, 100vw)), used for member details, run logs
 * and the notification centre. Esc and backdrop click close it; the panel keeps
 * Tab inside and hands focus back to the row/button that opened it. The scrim is
 * deliberately thin — a sheet is browsing, not a decision.
 */

import { X } from 'lucide-react'
import { useId, useRef } from 'react'
import type { CSSProperties, JSX, KeyboardEvent, MouseEvent, ReactNode } from 'react'
import { useT } from '@/i18n'
import { IconButton } from './Button'
import { cn } from './cn'
import { OverlayPortal } from './Dialog'
import { trapTabKey, useEscape, useModalFocus } from './overlay'
import './common.css'

export interface SheetProps {
  open: boolean
  title: string
  description?: string
  children?: ReactNode
  footer?: ReactNode
  onClose: () => void
  width?: number
  className?: string
}

export function Sheet({
  open,
  title,
  description,
  children,
  footer,
  onClose,
  width,
  className,
}: SheetProps): JSX.Element | null {
  const t = useT()
  const panelRef = useRef<HTMLElement>(null)
  const titleId = useId()

  useEscape(open, onClose, panelRef)
  useModalFocus(open, panelRef)

  if (!open) {
    return null
  }

  const handleBackdrop = (event: MouseEvent<HTMLDivElement>): void => {
    if (event.target !== event.currentTarget) {
      return
    }
    onClose()
  }
  const handleKeyDown = (event: KeyboardEvent<HTMLElement>): void => {
    trapTabKey(event, panelRef.current)
  }
  const style = width ? ({ '--kv-sheet-w': `${width}px` } as CSSProperties) : undefined

  return (
    <OverlayPortal>
      <div className="kv-overlay kv-overlay--sheet" onMouseDown={handleBackdrop}>
        <aside
          ref={panelRef}
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
          tabIndex={-1}
          style={style}
          className={cn('kv-sheet', className)}
          onKeyDown={handleKeyDown}
        >
          <header className="kv-sheet__head">
            <div className="kv-sheet__titles">
              <h2 id={titleId} className="kv-sheet__title">
                {title}
              </h2>
              {description ? <p className="kv-sheet__desc">{description}</p> : null}
            </div>
            <IconButton
              label={t('common.close')}
              icon={<X aria-hidden />}
              data-autofocus-skip
              onClick={onClose}
            />
          </header>
          <div className="kv-sheet__body kv-scroll">{children}</div>
          {footer ? <footer className="kv-sheet__foot">{footer}</footer> : null}
        </aside>
      </div>
    </OverlayPortal>
  )
}
