/**
 * EmptyState (UI redesign W2) — from koven-states.html §09.
 *
 * Four different empty screens share one shape: a glyph, one sentence about
 * what will appear here, one sentence about what to do now, and at most two
 * actions (primary filled, secondary ghost). Every string is passed in by the
 * caller so the copy stays in the i18n table.
 */

import type { JSX, ReactNode } from 'react'
import { cn } from './cn'
import './common.css'

export interface EmptyStateProps {
  icon?: ReactNode
  title: string
  description?: string
  primaryAction?: ReactNode
  secondaryAction?: ReactNode
  compact?: boolean
  className?: string
}

export function EmptyState({
  icon,
  title,
  description,
  primaryAction,
  secondaryAction,
  compact = false,
  className,
}: EmptyStateProps): JSX.Element {
  const hasActions = Boolean(primaryAction || secondaryAction)
  return (
    <div className={cn('kv-empty', 'kv-empty--state', compact && 'kv-empty--compact', className)}>
      {icon ? (
        <span className="kv-empty__glyph" aria-hidden>
          {icon}
        </span>
      ) : null}
      <div className="kv-empty__text">
        <div className="kv-empty__title">{title}</div>
        {description ? <p className="kv-empty__desc">{description}</p> : null}
      </div>
      {hasActions ? (
        <div className="kv-empty__actions">
          {primaryAction}
          {secondaryAction}
        </div>
      ) : null}
    </div>
  )
}
