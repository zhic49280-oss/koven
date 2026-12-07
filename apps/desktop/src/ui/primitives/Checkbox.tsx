import type { JSX, ReactNode } from 'react'

export interface CheckboxProps {
  checked: boolean
  indeterminate?: boolean
  disabled?: boolean
  label?: ReactNode
  ariaLabel?: string
  onChange: (checked: boolean) => void
  className?: string
}

export function Checkbox({
  checked,
  indeterminate = false,
  disabled = false,
  label,
  ariaLabel,
  onChange,
  className = '',
}: CheckboxProps): JSX.Element {
  const ariaChecked: boolean | 'mixed' = indeterminate ? 'mixed' : checked

  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={ariaChecked}
      aria-disabled={disabled}
      aria-label={ariaLabel}
      disabled={disabled}
      className={`kv-check${className ? ` ${className}` : ''}`}
      onClick={() => {
        if (!disabled) {
          onChange(!checked)
        }
      }}
    >
      <span className="kv-check__box" aria-hidden="true">
        {indeterminate ? (
          <svg viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
            <path d="M2.5 6H9.5" />
          </svg>
        ) : (
          <svg
            viewBox="0 0 12 12"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="M2.2 6.2L4.8 8.8L9.8 3.2" />
          </svg>
        )}
      </span>
      {label !== undefined && label !== null ? <span className="kv-check__label">{label}</span> : null}
    </button>
  )
}
