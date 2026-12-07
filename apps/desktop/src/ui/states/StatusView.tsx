import type { JSX } from 'react'
import { useT } from '@/i18n'
import { KvIcon } from '@/ui/assets'
import { Button } from '@/ui/primitives'

export interface OfflineStatusViewProps {
  errorMessage?: string | null
  retrying?: boolean
  onRetry: () => void
  onOpenGateway: () => void
}

export function OfflineStatusView({
  errorMessage,
  retrying = false,
  onRetry,
  onOpenGateway,
}: OfflineStatusViewProps): JSX.Element {
  const t = useT()

  return (
    <div className="ws-empty-state" style={{ margin: 'auto', maxWidth: 460 }}>
      <KvIcon name="gateway" size={26} />
      <div className="ws-empty-state__title">{t('v5.state.offlineTitle')}</div>
      <p style={{ color: 'var(--fg-secondary)', margin: 0 }}>{t('v5.state.offlineDesc')}</p>
      {errorMessage ? (
        <div
          className="kv-mono"
          style={{
            fontSize: 11.5,
            padding: '6px 10px',
            borderRadius: 'var(--r-sm)',
            background: 'var(--status-danger-bg)',
            border: '1px solid var(--status-danger-border)',
            color: 'var(--status-danger)',
            maxWidth: '100%',
            wordBreak: 'break-word',
          }}
        >
          {errorMessage}
        </div>
      ) : null}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 6 }}>
        <Button size="sm" variant="primary" disabled={retrying} onClick={onRetry}>
          <KvIcon name="refresh" size={13} />
          <span>{retrying ? t('v5.gateway.restartingLocal') : t('v5.state.retryConnect')}</span>
        </Button>
        <Button size="sm" variant="secondary" onClick={onOpenGateway}>
          <KvIcon name="gateway" size={13} />
          <span>{t('v5.state.openGateway')}</span>
        </Button>
      </div>
    </div>
  )
}
