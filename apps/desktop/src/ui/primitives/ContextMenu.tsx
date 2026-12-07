import { useEffect, useRef } from 'react'
import type { JSX } from 'react'
import { KvIcon } from '@/ui/assets'
import type { KvIconName } from '@/ui/assets'

export interface ContextMenuItem {
  id: string
  label: string
  icon?: KvIconName
  shortcut?: string
  danger?: boolean
  disabled?: boolean
  separatorBefore?: boolean
  onSelect: () => void
}

export interface ContextMenuProps {
  open: boolean
  x: number
  y: number
  items: readonly ContextMenuItem[]
  onClose: () => void
  ariaLabel?: string
}

export function ContextMenu({
  open,
  x,
  y,
  items,
  onClose,
  ariaLabel = 'Context menu',
}: ContextMenuProps): JSX.Element | null {
  const menuRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!open) {
      return
    }
    const handlePointer = (event: PointerEvent): void => {
      if (menuRef.current && event.target instanceof Node && !menuRef.current.contains(event.target)) {
        onClose()
      }
    }
    const handleKey = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onClose()
      }
    }
    document.addEventListener('pointerdown', handlePointer)
    document.addEventListener('keydown', handleKey)
    return () => {
      document.removeEventListener('pointerdown', handlePointer)
      document.removeEventListener('keydown', handleKey)
    }
  }, [open, onClose])

  if (!open || items.length === 0) {
    return null
  }

  const vw = typeof window !== 'undefined' ? window.innerWidth : 1280
  const vh = typeof window !== 'undefined' ? window.innerHeight : 800
  const clampedX = Math.max(8, Math.min(vw - 230, x))
  const clampedY = Math.max(8, Math.min(vh - items.length * 32 - 16, y))

  return (
    <div
      ref={menuRef}
      className="kv-context-menu"
      role="menu"
      aria-label={ariaLabel}
      style={{ left: clampedX, top: clampedY }}
    >
      {items.map((item) => (
        <div key={item.id}>
          {item.separatorBefore ? <div className="kv-context-menu__sep" role="separator" /> : null}
          <button
            type="button"
            role="menuitem"
            className={`kv-context-menu__item${item.danger ? ' is-danger' : ''}`}
            disabled={Boolean(item.disabled)}
            onClick={() => {
              if (!item.disabled) {
                onClose()
                item.onSelect()
              }
            }}
          >
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
              {item.icon ? <KvIcon name={item.icon} size={14} /> : null}
              <span>{item.label}</span>
            </span>
            {item.shortcut ? <span className="kv-kbd">{item.shortcut}</span> : null}
          </button>
        </div>
      ))}
    </div>
  )
}
