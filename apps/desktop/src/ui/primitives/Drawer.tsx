import { useEffect } from 'react'
import type { JSX, ReactNode } from 'react'
import { KvIcon } from '@/ui/assets'
import type { KvIconName } from '@/ui/assets'

export interface DrawerProps {
  open: boolean
  onClose: () => void
  title: string
  icon?: KvIconName
  headerExtra?: ReactNode
  closeLabel?: string
  children: ReactNode
}

export function Drawer({
  open,
  onClose,
  title,
  icon,
  headerExtra,
  closeLabel = 'Close',
  children,
}: DrawerProps): JSX.Element | null {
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
      className="kv-drawer-backdrop"
      onPointerDown={(event) => {
        if (event.target === event.currentTarget) {
          onClose()
        }
      }}
    >
      <aside className="kv-drawer kv-drawer-enter" role="dialog" aria-modal="true" aria-label={title}>
        <div className="kv-drawer__head">
          <div className="kv-drawer__title">
            {icon ? <KvIcon name={icon} size={16} /> : null}
            <span>{title}</span>
          </div>
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            {headerExtra}
            <button
              type="button"
              className="kv-btn kv-btn--ghost kv-btn--icon kv-btn--sm"
              aria-label={closeLabel}
              onClick={onClose}
            >
              <KvIcon name="x" size={15} />
            </button>
          </div>
        </div>
        <div className="kv-drawer__body">{children}</div>
      </aside>
    </div>
  )
}
