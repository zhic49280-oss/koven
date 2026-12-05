/**
 * Solo history drawer: every session of the active project.
 *
 * Rows are the real `SwarmSession` list (title / last activity / status); the
 * click handler lives in `SoloSpace` and both switches the session and reloads
 * the snapshot. Escape and the scrim close the drawer — no state is faked.
 */

import { useEffect } from 'react'
import type { JSX } from 'react'
import { X } from 'lucide-react'
import { useT } from '@/i18n'
import { sessionStatus, useRelativeLabel } from '@/components/sidebar/format'
import type { SwarmSession } from '@/types/swarm'
import './solo.css'

export interface SoloHistoryDrawerProps {
  sessions: readonly SwarmSession[]
  activeSessionId: string | null
  loading: boolean
  onSelect: (sessionId: string) => void
  onClose: () => void
}

function lastActivity(session: SwarmSession): number {
  return session.updated_at > 0 ? session.updated_at : session.created_at
}

export default function SoloHistoryDrawer({
  sessions,
  activeSessionId,
  loading,
  onSelect,
  onClose,
}: SoloHistoryDrawerProps): JSX.Element {
  const t = useT()
  const timeLabel = useRelativeLabel()

  useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        onClose()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
    }
  }, [onClose])

  const ordered = [...sessions].sort((a, b) => lastActivity(b) - lastActivity(a))

  return (
    <>
      <button
        type="button"
        className="kv-solo-scrim"
        data-testid="solo-history-scrim"
        aria-label={t('solo.history.close')}
        onClick={onClose}
      />
      <section
        className="kv-solo-drawer"
        role="dialog"
        aria-modal="true"
        aria-label={t('solo.history.title')}
        data-testid="solo-history-drawer"
      >
        <header className="kv-solo-drawerhead">
          <h2 className="kv-solo-drawertitle">{t('solo.history.title')}</h2>
          <button
            type="button"
            className="kv-icon-btn"
            data-testid="solo-history-close"
            aria-label={t('solo.history.close')}
            title={t('solo.history.close')}
            onClick={onClose}
          >
            <X aria-hidden="true" />
          </button>
        </header>

        <div className="kv-solo-drawerlist kv-scroll">
          {loading ? <p className="kv-solo-sidedim">{t('solo.history.loading')}</p> : null}
          {!loading && ordered.length === 0 ? (
            <p className="kv-solo-sidedim">{t('solo.history.empty')}</p>
          ) : null}
          {ordered.map((session) => {
            const status = sessionStatus(session.status)
            const archived = session.archived_at !== null && session.archived_at !== undefined
            const activity = lastActivity(session)
            return (
              <button
                type="button"
                key={session.id}
                className="kv-solo-hist"
                data-testid="solo-history-item"
                data-session={session.id}
                aria-current={session.id === activeSessionId ? 'true' : undefined}
                onClick={() => {
                  onSelect(session.id)
                }}
              >
                <span className="kv-solo-histtitle">{session.title}</span>
                <span className="kv-solo-histmeta">
                  <span className="kv-solo-histstatus" data-tone={status.tone}>
                    <span className="kv-dot" aria-hidden="true" />
                    {t(status.key)}
                  </span>
                  {archived ? (
                    <span className="kv-chip kv-chip--muted">{t('solo.history.archived')}</span>
                  ) : null}
                  {activity > 0 ? (
                    <time className="kv-solo-histtime">{timeLabel(activity)}</time>
                  ) : null}
                </span>
              </button>
            )
          })}
        </div>
      </section>
    </>
  )
}
