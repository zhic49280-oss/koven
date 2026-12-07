import { useEffect } from 'react'
import type { JSX, ReactNode } from 'react'
import { KvIcon } from '@/ui/assets'
import type { KvIconName } from '@/ui/assets'

export interface ModalProps {
  open: boolean
  onClose: () => void
  title: string
  icon?: KvIconName
  wide?: boolean
  instant?: boolean
  closeLabel?: string
  footer?: ReactNode
  children: ReactNode
}

export function Modal({
  open,
  onClose,
  title,
  icon,
  wide = false,
  instant = false,
  closeLabel = 'Close',
  footer,
  children,
}: ModalProps): JSX.Element | null {
  useEffect(() => {
    if (!open) {
      return
    }
    const handleKey = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onClose()
      }
    }
    document.addEventListener('keydown', handleKey)
    return () => document.removeEventListener('keydown', handleKey)
  }, [open, onClose])

  if (!open) {
    return null
  }

  return (
    <div
      className="kv-modal-backdrop is-open"
      onPointerDown={(event) => {
        if (event.target === event.currentTarget) {
          onClose()
        }
      }}
    >
      <div
        className={`kv-modal${wide ? ' kv-modal--wide' : ''}${instant ? ' kv-modal--instant' : ' kv-modal-enter'}`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <div className="kv-modal__head">
          <div className="kv-modal__title">
            {icon ? <KvIcon name={icon} size={16} /> : null}
            <span>{title}</span>
          </div>
          <button
            type="button"
            className="kv-btn kv-btn--ghost kv-btn--icon kv-btn--sm"
            aria-label={closeLabel}
            onClick={onClose}
          >
            <KvIcon name="x" size={15} />
          </button>
        </div>
        <div className="kv-modal__body">{children}</div>
        {footer !== undefined && footer !== null ? <div className="kv-modal__foot">{footer}</div> : null}
      </div>
    </div>
  )
}
