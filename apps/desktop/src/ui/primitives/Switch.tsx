import type { JSX, ReactNode } from 'react'

export interface SwitchProps {
  checked: boolean
  disabled?: boolean
  label?: ReactNode
  ariaLabel?: string
  onChange: (checked: boolean) => void
  className?: string
}

export function Switch({
  checked,
  disabled = false,
  label,
  ariaLabel,
  onChange,
  className = '',
}: SwitchProps): JSX.Element {
  return (
    <button
      type="button"
      role="switch"
      className={`kv-switch${className ? ` ${className}` : ''}`}
      aria-checked={checked}
      aria-disabled={disabled}
      aria-label={ariaLabel ?? (typeof label === 'string' ? label : undefined)}
      disabled={disabled}
      onClick={() => {
        if (!disabled) {
          onChange(!checked)
        }
      }}
    >
      <span className="kv-switch__track" aria-hidden="true">
        <span className="kv-switch__thumb" />
      </span>
      {label !== undefined && label !== null ? <span>{label}</span> : null}
    </button>
  )
}
