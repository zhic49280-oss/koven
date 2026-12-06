/**
 * Two small inputs shared by the config-backed pages.
 *
 * `NumberField` keeps the file text in a local draft and commits on blur / Enter
 * only when the number is a real one inside the backend's own bounds; anything
 * else reverts to the value still on disk instead of writing a guess.
 */

import { useEffect, useState } from 'react'
import type { JSX } from 'react'

export interface NumberFieldProps {
  value: number | null
  ariaLabel: string
  min?: number
  max?: number
  width?: number
  mono?: boolean
  disabled?: boolean
  placeholder?: string
  onCommit: (value: number) => void
}

export function NumberField({
  value,
  ariaLabel,
  min,
  max,
  width = 76,
  mono = true,
  disabled = false,
  placeholder,
  onCommit,
}: NumberFieldProps): JSX.Element {
  const text = value === null ? '' : String(value)
  const [draft, setDraft] = useState(text)

  useEffect(() => {
    setDraft(text)
  }, [text])

  const commit = (): void => {
    const trimmed = draft.trim()
    if (trimmed === '') {
      setDraft(text)
      return
    }
    const parsed = Number(trimmed)
    const inRange =
      Number.isFinite(parsed) &&
      (min === undefined || parsed >= min) &&
      (max === undefined || parsed <= max)
    if (!inRange) {
      setDraft(text)
      return
    }
    if (parsed !== value) {
      onCommit(parsed)
    }
  }

  return (
    <input
      className={mono ? 'field mono' : 'field'}
      style={{ width }}
      inputMode="numeric"
      value={draft}
      min={min}
      max={max}
      disabled={disabled}
      placeholder={placeholder}
      aria-label={ariaLabel}
      data-wired={disabled ? 'false' : undefined}
      onChange={(event) => setDraft(event.target.value)}
      onBlur={commit}
      onKeyDown={(event) => {
        if (event.key === 'Enter') {
          event.currentTarget.blur()
        }
      }}
    />
  )
}

export interface TextAreaProps {
  value: string
  ariaLabel: string
  rows?: number
  disabled?: boolean
  placeholder?: string
  onChange?: (value: string) => void
}

export function TextArea({
  value,
  ariaLabel,
  rows,
  disabled = false,
  placeholder,
  onChange,
}: TextAreaProps): JSX.Element {
  return (
    <textarea
      className="field w-full"
      rows={rows}
      value={value}
      disabled={disabled}
      spellCheck={false}
      placeholder={placeholder}
      aria-label={ariaLabel}
      data-wired={disabled ? 'false' : undefined}
      onChange={(event) => onChange?.(event.target.value)}
    />
  )
}
