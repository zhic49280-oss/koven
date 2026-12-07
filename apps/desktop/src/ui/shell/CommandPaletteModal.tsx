import { useEffect, useMemo, useRef, useState } from 'react'
import type { JSX, KeyboardEvent } from 'react'
import { useT } from '@/i18n'
import { KvIcon } from '@/ui/assets'
import type { KvIconName } from '@/ui/assets'
import { Kbd } from '@/ui/primitives'

export interface CommandPaletteItem {
  id: string
  group: string
  icon?: KvIconName
  label: string
  meta?: string
  run: () => void
}

export interface CommandPaletteModalProps {
  open: boolean
  onClose: () => void
  items: readonly CommandPaletteItem[]
}

export function CommandPaletteModal({
  open,
  onClose,
  items,
}: CommandPaletteModalProps): JSX.Element | null {
  const t = useT()
  const inputRef = useRef<HTMLInputElement | null>(null)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) {
      return items
    }
    return items.filter((item) =>
      `${item.label} ${item.group} ${item.meta ?? ''}`.toLowerCase().includes(q)
    )
  }, [items, query])

  useEffect(() => {
    if (!open) {
      return
    }
    setQuery('')
    setActiveIndex(0)
    requestAnimationFrame(() => inputRef.current?.focus())
  }, [open])

  if (!open) {
    return null
  }

  const runSelected = (item: CommandPaletteItem | undefined): void => {
    if (!item) {
      return
    }
    onClose()
    item.run()
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>): void => {
    if (event.key === 'Escape') {
      event.preventDefault()
      onClose()
    } else if (event.key === 'ArrowDown') {
      event.preventDefault()
      if (filtered.length > 0) {
        setActiveIndex((prev) => (prev + 1) % filtered.length)
      }
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      if (filtered.length > 0) {
        setActiveIndex((prev) => (prev - 1 + filtered.length) % filtered.length)
      }
    } else if (event.key === 'Enter') {
      event.preventDefault()
      runSelected(filtered[activeIndex])
    }
  }

  let lastGroup = ''

  return (
    <div
      className="kv-modal-backdrop is-open is-top"
      onPointerDown={(event) => {
        if (event.target === event.currentTarget) {
          onClose()
        }
      }}
    >
      <div
        className="kv-modal kv-modal--instant kv-cmd-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('v5.cmd.title')}
      >
        <div className="kv-cmd-input-row">
          <KvIcon name="search" size={15} />
          <input
            ref={inputRef}
            type="text"
            className="kv-cmd-input"
            placeholder={t('v5.shell.searchCmd')}
            value={query}
            autoComplete="off"
            spellCheck={false}
            onChange={(event) => {
              setQuery(event.target.value)
              setActiveIndex(0)
            }}
            onKeyDown={handleKeyDown}
          />
          <Kbd>ESC</Kbd>
        </div>

        <div className="kv-cmd-list" role="listbox">
          {filtered.length === 0 ? (
            <div className="kv-select__empty">{t('v5.cmd.empty')}</div>
          ) : (
            filtered.map((cmd, idx) => {
              const showHeader = cmd.group !== lastGroup
              lastGroup = cmd.group
              const isSelected = idx === activeIndex
              return (
                <div key={cmd.id}>
                  {showHeader ? <div className="kv-select__group-label">{cmd.group}</div> : null}
                  <button
                    type="button"
                    className={`kv-cmd-item${isSelected ? ' is-active' : ''}`}
                    role="option"
                    aria-selected={isSelected}
                    onClick={() => runSelected(cmd)}
                    onPointerMove={() => {
                      if (idx !== activeIndex) {
                        setActiveIndex(idx)
                      }
                    }}
                  >
                    <span className="kv-cmd-item__left">
                      <KvIcon name={cmd.icon ?? 'command'} size={14} />
                      <span>{cmd.label}</span>
                    </span>
                    {cmd.meta ? <span className="kv-cmd-item__meta">{cmd.meta}</span> : null}
                  </button>
                </div>
              )
            })
          )}
        </div>
      </div>
    </div>
  )
}
