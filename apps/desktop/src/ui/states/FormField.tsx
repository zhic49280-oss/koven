/**
 * Form controls — `docs/ui-redesign/koven-states.html` §12 (field states) and §24
 * (`.mswitch`), plus the design's `.seg` segmented control.
 *
 * The five field states are not five components: default, hover and focus come
 * from the design CSS, `error` is the `err` modifier (border + background +
 * `.hint.err`), `disabled` is the native attribute. Validation timing stays the
 * caller's: this file only renders what it is told.
 */

import type { JSX, ReactNode, Ref } from 'react'
import './states.css'

export interface FormFieldOption {
  value: string
  label: string
  disabled?: boolean
}

export interface FormFieldProps {
  id: string
  label?: ReactNode
  /** Trailing item in the label row (the design's shape hint). */
  labelExtra?: ReactNode
  required?: boolean
  hint?: ReactNode
  /** Non-null switches the control to the error state and replaces the hint. */
  error?: string | null
  as?: 'text' | 'password' | 'select'
  value?: string
  onChange?: (value: string) => void
  placeholder?: string
  disabled?: boolean
  options?: FormFieldOption[]
  autoComplete?: string
  spellCheck?: boolean
  inputRef?: Ref<HTMLInputElement>
  testId?: string
}

export default function FormField({
  id,
  label,
  labelExtra,
  required = false,
  hint,
  error = null,
  as = 'text',
  value,
  onChange,
  placeholder,
  disabled = false,
  options = [],
  autoComplete,
  spellCheck,
  inputRef,
  testId,
}: FormFieldProps): JSX.Element {
  const controlClass = `input${error === null ? '' : ' err'}`
  const hintClass = `hint${error === null ? '' : ' err'}`

  return (
    <div className="field" data-testid={testId} data-invalid={error === null ? 'false' : 'true'}>
      {label === undefined ? null : (
        <label htmlFor={id}>
          {label}
          {required ? <span className="req">*</span> : null}
          {labelExtra === undefined ? null : (
            <span className="hint" style={{ marginLeft: 'auto' }}>
              {labelExtra}
            </span>
          )}
        </label>
      )}
      {as === 'select' ? (
        <select
          id={id}
          className={controlClass}
          value={value}
          disabled={disabled}
          onChange={(event) => onChange?.(event.target.value)}
        >
          {options.map((option) => (
            <option key={option.value} value={option.value} disabled={option.disabled}>
              {option.label}
            </option>
          ))}
        </select>
      ) : (
        <input
          id={id}
          ref={inputRef}
          className={controlClass}
          type={as === 'password' ? 'password' : 'text'}
          value={value}
          disabled={disabled}
          placeholder={placeholder}
          autoComplete={autoComplete}
          spellCheck={spellCheck}
          onChange={(event) => onChange?.(event.target.value)}
        />
      )}
      {error === null && hint === undefined ? null : (
        <span className={hintClass} role={error === null ? undefined : 'alert'}>
          {error ?? hint}
        </span>
      )}
    </div>
  )
}

export interface SegmentedOption<T extends string> {
  value: T
  label: ReactNode
}

export interface SegmentedProps<T extends string> {
  options: readonly SegmentedOption<T>[]
  value: T
  onChange: (value: T) => void
  ariaLabel?: string
  /** The design's `.seg.danger` variant. */
  danger?: boolean
  testId?: string
}

/** `.seg` — 2–3 mutually exclusive choices, selected one pressed. */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  danger = false,
  testId,
}: SegmentedProps<T>): JSX.Element {
  return (
    <div
      className={`seg${danger ? ' danger' : ''}`}
      role="group"
      aria-label={ariaLabel}
      data-testid={testId}
    >
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={option.value === value}
          data-value={option.value}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}

export interface SwitchProps {
  checked: boolean
  onChange: (checked: boolean) => void
  /** Required: the switch has no visible text of its own in the design. */
  ariaLabel: string
  disabled?: boolean
  testId?: string
}

/** `.mswitch` from §24 — `role="switch"`, the knob is the `<i>`. */
export function Switch({ checked, onChange, ariaLabel, disabled = false, testId }: SwitchProps): JSX.Element {
  return (
    <button
      type="button"
      className="mswitch"
      role="switch"
      aria-checked={checked}
      aria-label={ariaLabel}
      disabled={disabled}
      data-testid={testId}
      onClick={() => onChange(!checked)}
    >
      <i />
    </button>
  )
}
