import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { JSX, KeyboardEvent } from 'react'
import { KvIcon, ProviderLogo } from '@/ui/assets'
import type { ToneVariant } from './Badge'

export interface SelectOption {
  value: string
  label: string
  meta?: string
  keywords?: string
  vendor?: string
  vendorName?: string
  status?: Exclude<ToneVariant, 'neutral' | 'accent'>
  disabled?: boolean
}

export interface SelectGroup {
  label?: string
  options: readonly SelectOption[]
}

export interface SelectProps {
  groups: readonly SelectGroup[]
  value: string | null
  onChange: (value: string, option: SelectOption) => void
  placeholder?: string
  searchable?: boolean
  searchPlaceholder?: string
  emptyText?: string
  size?: 'sm' | 'md'
  openUpward?: boolean
  disabled?: boolean
  ariaLabel?: string
  className?: string
}

function renderLeading(opt: SelectOption): JSX.Element | null {
  if (!opt.vendor && !opt.status) {
    return null
  }
  return (
    <>
      {opt.vendor ? (
        <ProviderLogo id={opt.vendor} name={opt.vendorName ?? opt.vendor} size="sm" />
      ) : null}
      {opt.status ? <span className={`kv-dot kv-dot--${opt.status}`} aria-hidden="true" /> : null}
    </>
  )
}

export function Select({
  groups,
  value,
  onChange,
  placeholder = 'Select',
  searchable = false,
  searchPlaceholder = 'Filter options...',
  emptyText = 'No matches',
  size = 'md',
  openUpward = false,
  disabled = false,
  ariaLabel,
  className = '',
}: SelectProps): JSX.Element {
  const listId = useId()
  const rootRef = useRef<HTMLDivElement | null>(null)
  const triggerRef = useRef<HTMLButtonElement | null>(null)
  const searchRef = useRef<HTMLInputElement | null>(null)
  const listRef = useRef<HTMLDivElement | null>(null)

  const [isOpen, setIsOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(-1)

  const flatOptions = useMemo(
    () => groups.flatMap((group) => group.options),
    [groups]
  )

  const selectedOption = useMemo(
    () => flatOptions.find((opt) => opt.value === value) ?? null,
    [flatOptions, value]
  )

  const filteredGroups = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) {
      return groups
    }
    return groups
      .map((group) => ({
        ...group,
        options: group.options.filter((opt) => {
          const hay = `${opt.label} ${opt.meta ?? ''} ${opt.keywords ?? ''} ${group.label ?? ''}`.toLowerCase()
          return hay.includes(q)
        }),
      }))
      .filter((group) => group.options.length > 0)
  }, [groups, query])

  const selectableList = useMemo(
    () => filteredGroups.flatMap((group) => group.options),
    [filteredGroups]
  )

  useEffect(() => {
    if (!isOpen) {
      return
    }
    const handlePointerDown = (event: PointerEvent): void => {
      if (rootRef.current && event.target instanceof Node && !rootRef.current.contains(event.target)) {
        setIsOpen(false)
      }
    }
    document.addEventListener('pointerdown', handlePointerDown)
    return () => document.removeEventListener('pointerdown', handlePointerDown)
  }, [isOpen])

  const openMenu = (): void => {
    if (disabled) {
      return
    }
    setQuery('')
    setIsOpen(true)
    const selIdx = flatOptions.findIndex((o) => o.value === value && !o.disabled)
    setActiveIndex(selIdx >= 0 ? selIdx : flatOptions.findIndex((o) => !o.disabled))
    if (searchable) {
      requestAnimationFrame(() => searchRef.current?.focus({ preventScroll: true }))
    }
  }

  const closeMenu = (restoreFocus = false): void => {
    setIsOpen(false)
    if (restoreFocus) {
      triggerRef.current?.focus({ preventScroll: true })
    }
  }

  const commitOption = (opt: SelectOption): void => {
    if (opt.disabled) {
      return
    }
    const changed = opt.value !== value
    closeMenu(true)
    if (changed) {
      onChange(opt.value, opt)
    }
  }

  const moveActive = (delta: number): void => {
    if (selectableList.length === 0) {
      return
    }
    let next = activeIndex
    for (let i = 0; i < selectableList.length; i += 1) {
      next = (next + delta + selectableList.length) % selectableList.length
      if (!selectableList[next]?.disabled) {
        setActiveIndex(next)
        const optEl = listRef.current?.querySelector<HTMLElement>(`[data-index="${next}"]`)
        if (optEl && listRef.current) {
          const top = optEl.offsetTop
          const bottom = top + optEl.offsetHeight
          if (top < listRef.current.scrollTop) {
            listRef.current.scrollTop = Math.max(0, top - 4)
          } else if (bottom > listRef.current.scrollTop + listRef.current.clientHeight) {
            listRef.current.scrollTop = bottom - listRef.current.clientHeight + 4
          }
        }
        return
      }
    }
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLElement>): void => {
    if (!isOpen) {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp' || event.key === 'Enter' || event.key === ' ') {
        event.preventDefault()
        openMenu()
      }
      return
    }
    if (event.key === 'Escape') {
      event.preventDefault()
      closeMenu(true)
    } else if (event.key === 'ArrowDown') {
      event.preventDefault()
      moveActive(1)
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      moveActive(-1)
    } else if (event.key === 'Enter') {
      event.preventDefault()
      const candidate = selectableList[activeIndex]
      if (candidate) {
        commitOption(candidate)
      }
    } else if (event.key === 'Tab') {
      closeMenu(false)
    }
  }

  const classes = [
    'kv-select',
    size === 'sm' ? 'kv-select--sm' : '',
    openUpward ? 'kv-select--up' : '',
    isOpen ? 'is-open' : '',
    className,
  ]
    .filter(Boolean)
    .join(' ')

  let optionCursor = 0

  return (
    <div ref={rootRef} className={classes}>
      <button
        ref={triggerRef}
        type="button"
        className="kv-select__trigger"
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={isOpen}
        aria-controls={listId}
        aria-label={ariaLabel}
        disabled={disabled}
        onClick={() => (isOpen ? closeMenu(true) : openMenu())}
        onKeyDown={handleKeyDown}
      >
        <span className="kv-select__value">
          {selectedOption ? (
            <>
              {renderLeading(selectedOption)}
              <span className="kv-select__value-text">{selectedOption.label}</span>
              {selectedOption.meta ? (
                <span className="kv-select__value-meta">{selectedOption.meta}</span>
              ) : null}
            </>
          ) : (
            <span className="kv-select__placeholder">{placeholder}</span>
          )}
        </span>
        <span className="kv-select__chevron" aria-hidden="true">
          <KvIcon name="chevron-down" size={14} />
        </span>
      </button>

      <div className="kv-select__menu">
        {searchable ? (
          <div className="kv-select__search-box">
            <KvIcon name="search" size={13} />
            <input
              ref={searchRef}
              type="text"
              className="kv-select__search"
              placeholder={searchPlaceholder}
              value={query}
              autoComplete="off"
              spellCheck={false}
              onChange={(event) => {
                const nextQuery = event.target.value
                setQuery(nextQuery)
                const lower = nextQuery.trim().toLowerCase()
                const nextOpts = groups.flatMap((group) =>
                  group.options.filter((opt) => {
                    if (!lower) {
                      return true
                    }
                    const hay = `${opt.label} ${opt.meta ?? ''} ${opt.keywords ?? ''} ${group.label ?? ''}`.toLowerCase()
                    return hay.includes(lower)
                  })
                )
                setActiveIndex(nextOpts.findIndex((o) => !o.disabled))
              }}
              onKeyDown={handleKeyDown}
            />
          </div>
        ) : null}
        <div ref={listRef} className="kv-select__list" id={listId} role="listbox">
          {filteredGroups.length === 0 ? (
            <div className="kv-select__empty">{emptyText}</div>
          ) : (
            filteredGroups.map((group, groupIdx) => (
              <div key={`${group.label ?? 'g'}-${groupIdx}`}>
                {group.label ? (
                  <div className="kv-select__group-label" role="presentation">
                    {group.label}
                  </div>
                ) : null}
                {group.options.map((opt) => {
                  const idx = optionCursor
                  optionCursor += 1
                  const selected = opt.value === value
                  const active = idx === activeIndex
                  return (
                    <div
                      key={opt.value}
                      className={`kv-select__option${selected ? ' is-selected' : ''}${opt.disabled ? ' is-disabled' : ''}${active ? ' is-active' : ''}`}
                      role="option"
                      data-index={idx}
                      data-value={opt.value}
                      aria-selected={selected}
                      aria-disabled={opt.disabled ? true : undefined}
                      onClick={() => commitOption(opt)}
                      onPointerMove={() => {
                        if (idx !== activeIndex && !opt.disabled) {
                          setActiveIndex(idx)
                        }
                      }}
                    >
                      <span className="kv-select__option-main">
                        {renderLeading(opt)}
                        <span className="kv-select__option-label">{opt.label}</span>
                      </span>
                      <span className="kv-select__option-meta">
                        {opt.meta ? (
                          <span className="kv-select__option-meta-text" title={opt.meta}>
                            {opt.meta}
                          </span>
                        ) : null}
                        {selected ? (
                          <span className="kv-select__check">
                            <KvIcon name="check" size={13} />
                          </span>
                        ) : null}
                      </span>
                    </div>
                  )
                })}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  )
}
