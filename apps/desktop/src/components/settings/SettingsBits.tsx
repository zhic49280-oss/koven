/** 配置中心共用的小组件（只有布局与状态，不承载业务逻辑）。 */

import type { JSX, ReactNode } from 'react'
import { ApiError } from '@/api/client'

export interface UiError {
  code: string
  message: string
  status: number
  hint: string
}

export function toUiError(error: unknown): UiError {
  if (error instanceof ApiError) {
    return { code: error.code, message: error.message, status: error.status, hint: error.hint }
  }
  if (error instanceof Error) {
    return { code: 'UNKNOWN_ERROR', message: error.message, status: 0, hint: '' }
  }
  return { code: 'UNKNOWN_ERROR', message: String(error), status: 0, hint: '' }
}

export function ErrorBanner({ error }: { error: UiError | null }): JSX.Element | null {
  if (error === null) {
    return null
  }
  return (
    <div className="ds-cfg-error" role="alert">
      <span className="ds-cfg-error__code">{error.code}</span>
      <span className="ds-cfg-error__text">{error.message}</span>
      {error.status > 0 ? <span className="ds-cfg-error__status">HTTP {error.status}</span> : null}
    </div>
  )
}

export interface SectionHeadProps {
  eyebrow: string
  title: string
  count?: string
  hint?: string
  actions?: ReactNode
}

export function SectionHead({ eyebrow, title, count, hint, actions }: SectionHeadProps): JSX.Element {
  return (
    <div className="ds-cfg-head">
      <div className="ds-cfg-head__titles">
        <span className="ds-cfg-eyebrow">{eyebrow}</span>
        <h2>{title}</h2>
        {count !== undefined ? <span className="ds-cfg-count">{count}</span> : null}
      </div>
      {hint !== undefined ? <p className="ds-cfg-hint">{hint}</p> : null}
      {actions !== undefined ? <div className="ds-cfg-head__actions">{actions}</div> : null}
    </div>
  )
}

export interface SwitchProps {
  checked: boolean
  disabled?: boolean
  label: string
  onChange?: (next: boolean) => void
}

export function Switch({ checked, disabled = false, label, onChange }: SwitchProps): JSX.Element {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      title={label}
      disabled={disabled}
      className={`ds-cfg-switch${checked ? ' is-on' : ''}`}
      onClick={() => onChange?.(!checked)}
    >
      <span aria-hidden="true" />
    </button>
  )
}
