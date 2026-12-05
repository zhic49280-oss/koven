/**
 * ErrorBanner (UI redesign W2) — the self-healing layer from §11.
 *
 * Recoverable failures never open a dialog: the banner sits above the content,
 * says what is happening, and offers the action that can fix it (retry / reconnect).
 * It is announced politely so typing is not interrupted, and it disappears on its
 * own once the caller stops rendering it.
 */

import { TriangleAlert, X } from 'lucide-react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import { Button, IconButton } from './Button'
import { cn } from './cn'
import './common.css'

export type BannerTone = 'warn' | 'danger' | 'info'

export interface ErrorBannerProps {
  title: string
  description?: string
  tone?: BannerTone
  actionLabel?: string
  onAction?: () => void
  onDismiss?: () => void
  busy?: boolean
  className?: string
}

export function ErrorBanner({
  title,
  description,
  tone = 'warn',
  actionLabel,
  onAction,
  onDismiss,
  busy = false,
  className,
}: ErrorBannerProps): JSX.Element {
  const t = useT()
  return (
    <div
      className={cn('kv-banner', `kv-banner--${tone}`, className)}
      role="status"
      aria-live="polite"
    >
      <span className="kv-banner__ico" aria-hidden>
        <TriangleAlert />
      </span>
      <div className="kv-banner__text">
        <span className="kv-banner__title">{title}</span>
        {description ? <span className="kv-banner__desc">{description}</span> : null}
      </div>
      <div className="kv-banner__actions">
        {actionLabel && onAction ? (
          <Button size="sm" onClick={onAction} loading={busy}>
            {actionLabel}
          </Button>
        ) : null}
        {onDismiss ? (
          <IconButton label={t('common.close')} icon={<X aria-hidden />} size="sm" onClick={onDismiss} />
        ) : null}
      </div>
    </div>
  )
}
