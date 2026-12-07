import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'
import {
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
  type NotificationItem,
} from '@/api/notifications'
import { useT } from '@/i18n'
import { KvIcon } from '@/ui/assets'
import { Badge, Button, Drawer, useToast } from '@/ui/primitives'

export interface NotificationDrawerProps {
  open: boolean
  onClose: () => void
  onUnreadChange: (unread: number) => void
  sessionId?: string | null
}

function toneForLevel(level: string): 'ok' | 'warn' | 'danger' | 'info' | 'neutral' {
  switch (level) {
    case 'error':
    case 'danger':
      return 'danger'
    case 'warn':
    case 'warning':
      return 'warn'
    case 'success':
    case 'ok':
      return 'ok'
    case 'info':
      return 'info'
    default:
      return 'neutral'
  }
}

function formatTime(ts: number): string {
  if (!Number.isFinite(ts) || ts <= 0) {
    return ''
  }
  const d = new Date(ts * 1000)
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

export function NotificationDrawer({
  open,
  onClose,
  onUnreadChange,
  sessionId,
}: NotificationDrawerProps): JSX.Element | null {
  const t = useT()
  const { toast } = useToast()
  const [items, setItems] = useState<NotificationItem[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const resp = await listNotifications({ limit: 50, sessionId: sessionId ?? undefined })
      setItems(resp.items)
      onUnreadChange(resp.unread)
    } catch (err) {
      setError(err instanceof Error ? err.message : t('v5.notif.loadError'))
    } finally {
      setLoading(false)
    }
  }, [onUnreadChange, sessionId, t])

  useEffect(() => {
    if (open) {
      void refresh()
    }
  }, [open, refresh])

  const handleMarkRead = async (id: string): Promise<void> => {
    try {
      const updated = await markNotificationRead(id)
      setItems((prev) => {
        const next = prev.map((item) => (item.id === id ? updated : item))
        onUnreadChange(next.filter((item) => !item.read).length)
        return next
      })
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.notif.loadError'),
        description: err instanceof Error ? err.message : String(err),
      })
    }
  }

  const handleMarkAllRead = async (): Promise<void> => {
    try {
      const resp = await markAllNotificationsRead(sessionId ?? undefined)
      setItems((prev) => prev.map((item) => ({ ...item, read: true })))
      onUnreadChange(resp.unread)
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.notif.loadError'),
        description: err instanceof Error ? err.message : String(err),
      })
    }
  }

  return (
    <Drawer
      open={open}
      onClose={onClose}
      title={t('v5.shell.notifications')}
      icon="bell"
      closeLabel={t('v5.common.close')}
      headerExtra={
        items.some((item) => !item.read) ? (
          <Button size="xs" variant="ghost" onClick={() => void handleMarkAllRead()}>
            {t('v5.notif.markAllRead')}
          </Button>
        ) : null
      }
    >
      {error ? (
        <div className="kv-section-block" style={{ padding: 12, marginBottom: 10 }}>
          <div style={{ color: 'var(--status-danger)', fontSize: 'var(--text-sm)' }}>{error}</div>
          <Button size="xs" variant="secondary" onClick={() => void refresh()} style={{ marginTop: 8 }}>
            <KvIcon name="refresh" size={12} />
            <span>{t('v5.common.refresh')}</span>
          </Button>
        </div>
      ) : null}

      {loading && items.length === 0 ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div className="kv-skeleton-shimmer" style={{ height: 52 }} />
          <div className="kv-skeleton-shimmer" style={{ height: 52 }} />
        </div>
      ) : items.length === 0 ? (
        <div
          style={{
            padding: '32px 16px',
            textAlign: 'center',
            color: 'var(--muted)',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            gap: 8,
          }}
        >
          <KvIcon name="bell" size={22} />
          <div style={{ color: 'var(--fg)', fontWeight: 500 }}>{t('v5.notif.emptyTitle')}</div>
          <div style={{ fontSize: 'var(--text-xs)', maxWidth: 260 }}>{t('v5.notif.emptyDesc')}</div>
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {items.map((item) => (
            <div
              key={item.id}
              className="kv-section-block"
              style={{
                padding: '10px 12px',
                borderColor: item.read ? 'var(--border)' : 'var(--accent-border)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                  <Badge tone={toneForLevel(item.level)}>{item.kind || item.level}</Badge>
                  <span
                    style={{
                      fontWeight: item.read ? 500 : 600,
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    {item.title}
                  </span>
                </div>
                <span className="kv-mono" style={{ fontSize: 'var(--text-xs)', color: 'var(--muted)' }}>
                  {formatTime(item.created_at)}
                </span>
              </div>
              {item.body ? (
                <div style={{ marginTop: 6, fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)' }}>
                  {item.body}
                </div>
              ) : null}
              {!item.read ? (
                <div style={{ marginTop: 8, display: 'flex', justifyContent: 'flex-end' }}>
                  <Button size="xs" variant="ghost" onClick={() => void handleMarkRead(item.id)}>
                    {t('v5.notif.markRead')}
                  </Button>
                </div>
              ) : null}
            </div>
          ))}
        </div>
      )}
    </Drawer>
  )
}
