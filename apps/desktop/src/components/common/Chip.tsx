/**
 * Chip + Dot (UI redesign W2).
 *
 * Chip is the only "small label" primitive: status, counts, provider tags and
 * mono ids all go through it. Dot is the 6px state marker used inside rows and
 * beside live status text (W0 `.kv-dot` supplies idle/live/blocked/done).
 */

import type { HTMLAttributes, JSX, ReactNode } from 'react'
import { cn } from './cn'
import './common.css'

export type ChipTone = 'accent' | 'ok' | 'warn' | 'danger' | 'muted' | 'mono'

const TONE_CLASS: Record<ChipTone, string> = {
  accent: 'kv-chip--accent',
  ok: 'kv-chip--ok',
  warn: 'kv-chip--warn',
  danger: 'kv-chip--danger',
  muted: 'kv-chip--muted',
  mono: 'kv-chip--mono',
}

export interface ChipProps extends HTMLAttributes<HTMLSpanElement> {
  tone?: ChipTone
  icon?: ReactNode
}

export function Chip({ tone = 'muted', icon, children, className, ...rest }: ChipProps): JSX.Element {
  return (
    <span {...rest} className={cn('kv-chip', TONE_CLASS[tone], className)}>
      {icon}
      {children}
    </span>
  )
}

export type DotTone = 'idle' | 'live' | 'blocked' | 'done'

export interface DotProps {
  tone?: DotTone
  /** Accessible name; when omitted the dot is decorative and hidden from AT. */
  label?: string
  className?: string
}

export function Dot({ tone = 'idle', label, className }: DotProps): JSX.Element {
  const stateClass = tone === 'idle' ? null : `is-${tone}`
  return (
    <span
      className={cn('kv-dot', stateClass, className)}
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    />
  )
}
