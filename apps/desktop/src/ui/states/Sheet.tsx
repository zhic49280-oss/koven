/**
 * Right drawer — `docs/ui-redesign/koven-states.html` §01/§08 (`aside.sheet` + `.scrim`).
 *
 * 352px wide, a thin scrim only (never a full-screen dim: the main line stays
 * readable and clickable), Esc and scrim click close it, and focus returns to
 * whatever opened it. The element stays mounted so the design's 200ms transform
 * can play in both directions.
 */

import { useEffect, useRef } from 'react'
import type { JSX, ReactNode } from 'react'
import { useT } from '@/i18n'
import './states.css'

export interface SheetProps {
  open: boolean
  onClose: () => void
  title: ReactNode
  /** Small mono line next to the title, e.g. `3 条待处理`. */
  meta?: ReactNode
  children?: ReactNode
  /** Extra class on the `aside` (the design's own modifiers). */
  className?: string
  testId?: string
}

export default function Sheet({
  open,
  onClose,
  title,
  meta,
  children,
  className,
  testId,
}: SheetProps): JSX.Element {
  const t = useT()
  const closeRef = useRef<HTMLButtonElement | null>(null)
  const restoreRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (!open) {
      return
    }
    restoreRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    closeRef.current?.focus()

    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onClose()
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      restoreRef.current?.focus()
      restoreRef.current = null
    }
  }, [open, onClose])

  return (
    <div className="kv-states-root" data-testid={testId}>
      <div
        className={`scrim${open ? ' on' : ''}`}
        data-testid="kv-sheet-scrim"
        onClick={() => {
          if (open) {
            onClose()
          }
        }}
      />
      <aside
        className={['sheet', open ? 'on' : '', className ?? ''].filter((item) => item.length > 0).join(' ')}
        aria-label={typeof title === 'string' ? title : undefined}
        aria-hidden={!open}
        inert={!open}
        data-open={open ? 'true' : 'false'}
      >
        <div className="sheet-head">
          <h2>{title}</h2>
          {meta === undefined ? null : <span className="mono dim" style={{ fontSize: 10, marginLeft: 2 }}>{meta}</span>}
          <button ref={closeRef} type="button" className="x" aria-label={t('states.sheet.close')} onClick={onClose}>
            <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8">
              <path d="M4 4l8 8M12 4l-8 8" />
            </svg>
          </button>
        </div>
        <div className="sheet-body">{children}</div>
      </aside>
    </div>
  )
}
