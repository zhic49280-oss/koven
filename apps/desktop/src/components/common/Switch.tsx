/**
 * Switch (UI redesign W2) — `role="switch"` toggle row.
 *
 * The label is part of the component because every switch in the product sits
 * next to its own description (settings, permissions). Enter/Space work for
 * free because the control is a real `<button>`.
 */

import { useId } from 'react'
import type { JSX } from 'react'
import { cn } from './cn'
import './common.css'

export interface SwitchProps {
  checked: boolean
  onChange: (next: boolean) => void
  label: string
  description?: string
  disabled?: boolean
  id?: string
  className?: string
}

export function Switch({
  checked,
  onChange,
  label,
  description,
  disabled = false,
  id,
  className,
}: SwitchProps): JSX.Element {
  const autoId = useId()
  const controlId = id ?? autoId
  const labelId = `${controlId}-label`

  return (
    <div className={cn('kv-switch-row', className)}>
      <span className="kv-switch__text">
        <span id={labelId} className="kv-switch__label">
          {label}
        </span>
        {description ? <span className="kv-switch__desc">{description}</span> : null}
      </span>
      <button
        type="button"
        id={controlId}
        role="switch"
        aria-checked={checked}
        aria-labelledby={labelId}
        disabled={disabled}
        className="kv-switch"
        onClick={() => onChange(!checked)}
      >
        <span className="kv-switch__thumb" aria-hidden />
      </button>
    </div>
  )
}
