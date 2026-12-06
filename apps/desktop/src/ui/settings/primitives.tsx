/**
 * Design primitives: the exact class names and DOM of `docs/ui-redesign/koven-settings.html`.
 *
 * No business logic lives here — only structure (panel / row / seg / switch / chip)
 * and the `data-wired` marker the copy of the spec relies on: a control the backend
 * cannot serve yet renders disabled with `data-wired="false"` instead of pretending.
 */

import type { CSSProperties, JSX, ReactNode } from 'react'

export interface PanelProps {
  title?: ReactNode
  desc?: ReactNode
  tag?: ReactNode
  id?: string
  children: ReactNode
  style?: CSSProperties
}

export function Panel({ title, desc, tag, id, children, style }: PanelProps): JSX.Element {
  return (
    <section className="panel" data-od-id={id} style={style}>
      {title !== undefined || desc !== undefined ? (
        <div className="panel-head">
          {title !== undefined ? <h2>{title}</h2> : null}
          {desc !== undefined ? <p>{desc}</p> : null}
          {tag !== undefined ? <span className="tag">{tag}</span> : null}
        </div>
      ) : null}
      {children}
    </section>
  )
}

export interface RowProps {
  label: ReactNode
  hint?: ReactNode
  ctl: ReactNode
  tall?: boolean
  stack?: boolean
  rowKey?: string
}

export function Row({ label, hint, ctl, tall, stack, rowKey }: RowProps): JSX.Element {
  const className = ['row', tall === true ? 'tall' : '', stack === true ? 'stack' : '']
    .filter(Boolean)
    .join(' ')
  return (
    <div className={className} data-settings-row={rowKey}>
      <div className="row-label">
        <b>{label}</b>
        {hint !== undefined ? <span>{hint}</span> : null}
      </div>
      <div className="row-ctl">{ctl}</div>
    </div>
  )
}

/** Page header: eyebrow (group), h1 (title), description, optional actions. */
export function PageHead({
  eyebrow,
  title,
  desc,
  actions,
}: {
  eyebrow: ReactNode
  title: ReactNode
  desc?: ReactNode
  actions?: ReactNode
}): JSX.Element {
  return (
    <div className="page-head">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h1>{title}</h1>
        {desc !== undefined ? <p>{desc}</p> : null}
      </div>
      {actions !== undefined ? <div className="page-actions">{actions}</div> : null}
    </div>
  )
}

export interface SegOption<T extends string> {
  value: T
  label: ReactNode
  /** false = kept for layout, backend has nothing behind it. */
  wired?: boolean
}

export interface SegProps<T extends string> {
  options: readonly SegOption<T>[]
  value: T | null
  onChange: (value: T) => void
  ariaLabel?: string
  danger?: boolean
}

export function Seg<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  danger,
}: SegProps<T>): JSX.Element {
  return (
    <div className={danger === true ? 'seg danger' : 'seg'} role="group" aria-label={ariaLabel}>
      {options.map((option) => {
        const wired = option.wired !== false
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={value === option.value}
            data-wired={wired ? undefined : 'false'}
            disabled={!wired}
            onClick={() => {
              if (wired) {
                onChange(option.value)
              }
            }}
          >
            {option.label}
          </button>
        )
      })}
    </div>
  )
}

export interface SwitchProps {
  checked: boolean
  onChange: (next: boolean) => void
  label: string
  wired?: boolean
}

export function Switch({ checked, onChange, label, wired = true }: SwitchProps): JSX.Element {
  return (
    <button
      type="button"
      className="switch"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      data-wired={wired ? undefined : 'false'}
      disabled={!wired}
      onClick={() => onChange(!checked)}
    >
      <i />
    </button>
  )
}

export interface ChipProps {
  state?: 'ok' | 'warn' | 'bad' | ''
  children: ReactNode
  title?: string
}

export function Chip({ state = '', children, title }: ChipProps): JSX.Element {
  return (
    <span className={state === '' ? 'chip' : `chip ${state}`} title={title}>
      <i className="dot" />
      {children}
    </span>
  )
}

export function PathBox({ children }: { children: ReactNode }): JSX.Element {
  return (
    <div className="pathbox">
      <span>{children}</span>
    </div>
  )
}

export interface BtnProps {
  children: ReactNode
  onClick?: () => void
  variant?: 'default' | 'primary' | 'ghost' | 'danger'
  wired?: boolean
  type?: 'button' | 'submit'
  title?: string
  ariaLabel?: string
}

export function Btn({
  children,
  onClick,
  variant = 'default',
  wired = true,
  type = 'button',
  title,
  ariaLabel,
}: BtnProps): JSX.Element {
  const className =
    variant === 'default' ? 'btn' : variant === 'primary' ? 'btn btn-primary' : `btn btn-${variant}`
  return (
    <button
      type={type}
      className={className}
      data-wired={wired ? undefined : 'false'}
      disabled={!wired}
      title={title}
      aria-label={ariaLabel}
      onClick={wired ? onClick : undefined}
    >
      {children}
    </button>
  )
}

/** A row-level error line: the backend message plus a retry action. */
export function RowError({
  message,
  retryLabel,
  onRetry,
}: {
  message: string
  retryLabel: string
  onRetry: () => void
}): JSX.Element {
  return (
    <div className="row" style={{ paddingTop: 0, paddingBottom: 8, border: 0 }}>
      <div className="row-label">
        <span style={{ color: 'var(--danger)' }}>{message}</span>
      </div>
      <div className="row-ctl">
        <Btn variant="ghost" onClick={onRetry}>
          {retryLabel}
        </Btn>
      </div>
    </div>
  )
}
