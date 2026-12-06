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
  /** A data fact that sits next to the control (design `.rnote`), not a sentence. */
  note?: ReactNode
  ctl: ReactNode
  tall?: boolean
  stack?: boolean
  rowKey?: string
}

export function Row({ label, hint, note, ctl, tall, stack, rowKey }: RowProps): JSX.Element {
  const className = ['row', tall === true ? 'tall' : '', stack === true ? 'stack' : '']
    .filter(Boolean)
    .join(' ')
  return (
    <div className={className} data-settings-row={rowKey}>
      <div className="row-label">
        <b>{label}</b>
        {hint !== undefined ? <span>{hint}</span> : null}
      </div>
      <div className="row-ctl">
        {ctl}
        {note !== undefined ? <span className="rnote">{note}</span> : null}
      </div>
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

/**
 * A text-only row action — the design's `.btn-link` (one viewport may hold many,
 * so it never carries a filled background).
 */
export function BtnLink({
  children,
  onClick,
  wired = true,
  title,
  ariaExpanded,
  ariaControls,
  id,
  testId,
}: {
  children: ReactNode
  onClick?: () => void
  wired?: boolean
  title?: string
  ariaExpanded?: boolean
  ariaControls?: string
  id?: string
  testId?: string
}): JSX.Element {
  return (
    <button
      type="button"
      className="btn-link"
      id={id}
      data-testid={testId}
      data-wired={wired ? undefined : 'false'}
      disabled={!wired}
      title={title}
      aria-expanded={ariaExpanded}
      aria-controls={ariaControls}
      onClick={wired ? onClick : undefined}
    >
      {children}
    </button>
  )
}

export interface MeterProps {
  /** Stable id for `data-meter` / `data-mval` / `data-mbar` (tests, not copy). */
  name: string
  label: ReactNode
  /** 0–1; clamped so a bad backend ratio cannot paint outside the track. */
  ratio: number
  value: ReactNode
  action?: { label: ReactNode; onClick: () => void; wired?: boolean }
}

/** One segmented progress row: `label · bar · value · action` (design `.meter`). */
export function Meter({ name, label, ratio, value, action }: MeterProps): JSX.Element {
  const pct = Math.max(0, Math.min(1, Number.isFinite(ratio) ? ratio : 0))
  return (
    <div className="meter" data-meter={name}>
      <span className="m-lbl">{label}</span>
      <span className="m-bar" data-mbar={name}>
        <i style={{ width: `${Math.round(pct * 100)}%` }} />
      </span>
      <span className="m-val" data-mval={name}>
        {value}
      </span>
      {action !== undefined ? (
        <BtnLink onClick={action.onClick} wired={action.wired !== false}>
          {action.label}
        </BtnLink>
      ) : (
        <span />
      )}
    </div>
  )
}

export interface GroupProps {
  title: ReactNode
  /** `2/3` — real counts, never a coded total. */
  count: ReactNode
  hint?: ReactNode
  id?: string
  children: ReactNode
}

/** A numbered section without a card: `.grp` + `.grp-h` (settings v2 manual). */
export function Group({ title, count, hint, id, children }: GroupProps): JSX.Element {
  return (
    <section className="panel grp" data-od-id={id}>
      <div className="grp-h">
        <h3>{title}</h3>
        <span className="grp-n">{count}</span>
        {hint !== undefined ? <span className="grp-hint">{hint}</span> : null}
      </div>
      {children}
    </section>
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
