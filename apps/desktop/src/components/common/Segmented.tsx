/**
 * Segmented control (UI redesign W2).
 *
 * Semantics: `role="tablist"` with `role="tab"` children so the selected item
 * is announced through `aria-selected` and arrow keys are expected by AT.
 * Keyboard: ArrowLeft / ArrowRight (and Up/Down) cycle, Home / End jump to the
 * ends; the roving tabindex keeps Tab leaving the group in one stop.
 */

import type { JSX, KeyboardEvent, ReactNode } from 'react'
import { cn } from './cn'
import './common.css'

export interface SegmentedOption<T extends string = string> {
  value: T
  label: string
  icon?: ReactNode
}

export interface SegmentedProps<T extends string = string> {
  options: ReadonlyArray<SegmentedOption<T>>
  value: T
  onChange: (value: T) => void
  /** Accessible name for the group (i18n key rendered by the caller). */
  ariaLabel: string
  size?: 'sm' | 'md'
  className?: string
}

export function Segmented<T extends string = string>({
  options,
  value,
  onChange,
  ariaLabel,
  size = 'md',
  className,
}: SegmentedProps<T>): JSX.Element {
  const selectedIndex = options.findIndex((option) => option.value === value)

  const handleKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number): void => {
    const last = options.length - 1
    let next: number | null = null
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown') {
      next = index >= last ? 0 : index + 1
    } else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') {
      next = index <= 0 ? last : index - 1
    } else if (event.key === 'Home') {
      next = 0
    } else if (event.key === 'End') {
      next = last
    }
    if (next === null) {
      return
    }
    event.preventDefault()
    const target = options[next]
    if (!target) {
      return
    }
    onChange(target.value)
    const tabs = event.currentTarget.parentElement?.querySelectorAll<HTMLElement>('[role="tab"]')
    tabs?.[next]?.focus()
  }

  return (
    <div className={cn('kv-seg', size === 'sm' && 'kv-seg--sm', className)} role="tablist" aria-label={ariaLabel}>
      {options.map((option, index) => {
        const selected = option.value === value
        return (
          <button
            key={option.value}
            type="button"
            role="tab"
            aria-selected={selected}
            tabIndex={selected || (selectedIndex === -1 && index === 0) ? 0 : -1}
            className={cn('kv-seg__item', selected && 'is-active')}
            onClick={() => onChange(option.value)}
            onKeyDown={(event) => handleKeyDown(event, index)}
          >
            {option.icon}
            {option.label}
          </button>
        )
      })}
    </div>
  )
}
