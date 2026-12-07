import type { JSX, ReactNode } from 'react'

export type ToneVariant = 'neutral' | 'ok' | 'warn' | 'danger' | 'info' | 'accent'

export function Badge({
  tone = 'neutral',
  className = '',
  children,
}: {
  tone?: ToneVariant
  className?: string
  children: ReactNode
}): JSX.Element {
  const toneClass = tone !== 'neutral' ? ` kv-badge--${tone}` : ''
  return (
    <span className={`kv-badge${toneClass}${className ? ` ${className}` : ''}`}>
      {children}
    </span>
  )
}

export function StatusDot({
  tone = 'neutral',
  className = '',
}: {
  tone?: ToneVariant
  className?: string
}): JSX.Element {
  const toneClass = tone !== 'neutral' ? ` kv-dot--${tone}` : ''
  return <span className={`kv-dot${toneClass}${className ? ` ${className}` : ''}`} aria-hidden="true" />
}

export function PulseRing({
  tone = 'ok',
  active = true,
  className = '',
}: {
  tone?: Exclude<ToneVariant, 'neutral'>
  active?: boolean
  className?: string
}): JSX.Element {
  return (
    <span
      className={`kv-pulse-ring kv-pulse-ring--${tone}${active ? '' : ' is-static'}${className ? ` ${className}` : ''}`}
      aria-hidden="true"
    />
  )
}

export function Kbd({ children, className = '' }: { children: ReactNode; className?: string }): JSX.Element {
  return <span className={`kv-kbd${className ? ` ${className}` : ''}`}>{children}</span>
}
