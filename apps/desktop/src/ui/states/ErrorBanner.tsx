/**
 * Error surfaces — `docs/ui-redesign/koven-states.html` §11.
 *
 * Three layers, three shapes:
 * - recoverable by itself → `.banner` (top strip, retry, dismissible, no dialog);
 * - needs the user to act → `.errcard` inline in the main line (never a modal);
 * - unrecoverable → the card states the loss, it does not pretend to fix it.
 *
 * Neither shape invents a countdown: the caller passes the real attempt/seconds
 * it knows, otherwise the banner just says it is retrying.
 */

import type { JSX, ReactNode } from 'react'
import { useT } from '@/i18n'
import './states.css'

export interface ErrorBannerProps {
  message: ReactNode
  /** Real retry attempt number, when the caller tracks one. */
  attempt?: number
  /** Real seconds until the next automatic retry. */
  retryInSeconds?: number
  onRetry?: () => void
  onDismiss?: () => void
  testId?: string
}

export function ErrorBanner({
  message,
  attempt,
  retryInSeconds,
  onRetry,
  onDismiss,
  testId,
}: ErrorBannerProps): JSX.Element {
  const t = useT()
  const retrying =
    attempt === undefined ? null : t('states.error.retrying', { attempt, seconds: retryInSeconds ?? 0 })

  return (
    <div className="banner" role="status" data-testid={testId}>
      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
        <path d="M8 2v8M4.6 6.6 8 10l3.4-3.4" />
        <path d="M2.6 13h10.8" />
      </svg>
      <span>
        {message}
        {retrying === null ? null : ` · ${retrying}`}
      </span>
      {onRetry === undefined ? null : (
        <button type="button" className="btn" onClick={onRetry}>
          {t('states.error.retryNow')}
        </button>
      )}
      {onDismiss === undefined ? null : (
        <button type="button" className="btn ghost" aria-label={t('common.close')} onClick={onDismiss}>
          ✕
        </button>
      )}
    </div>
  )
}

export interface ErrorCardAction {
  label: ReactNode
  onClick: () => void
  ghost?: boolean
}

export interface ErrorCardProps {
  /** Tone of the top line: `danger` (default), `warn`, or neutral. */
  tone?: 'danger' | 'warn' | 'neutral'
  icon?: ReactNode
  title: ReactNode
  message: ReactNode
  actions?: ErrorCardAction[]
  testId?: string
}

const DEFAULT_ICON: Record<'danger' | 'warn' | 'neutral', JSX.Element> = {
  danger: (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7">
      <circle cx="8" cy="8" r="6" />
      <path d="M8 5v3.4M8 11h.01" />
    </svg>
  ),
  warn: (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7">
      <path d="M8 2.6 14 13H2z" />
      <path d="M8 6v3M8 11h.01" />
    </svg>
  ),
  neutral: (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7">
      <rect x="5" y="5" width="6" height="6" rx="1" />
    </svg>
  ),
}

export function ErrorCard({
  tone = 'danger',
  icon,
  title,
  message,
  actions = [],
  testId,
}: ErrorCardProps): JSX.Element {
  return (
    <div
      className="errcard"
      data-tone={tone}
      data-testid={testId}
      style={tone === 'neutral' ? { borderColor: 'var(--border)', background: 'oklch(20% .022 261)' } : undefined}
    >
      <div className="top" style={tone === 'neutral' ? { color: 'var(--fg)' } : undefined}>
        {icon ?? DEFAULT_ICON[tone]}
        {title}
      </div>
      <p style={tone === 'neutral' ? { color: 'var(--muted)' } : undefined}>{message}</p>
      {actions.length === 0 ? null : (
        <div className="row">
          {actions.map((action) => (
            <button
              key={String(action.label)}
              type="button"
              className={`btn sm${action.ghost === true ? ' ghost' : ''}`}
              onClick={action.onClick}
            >
              {action.label}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
