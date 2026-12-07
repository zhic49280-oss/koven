import { useEffect, useState } from 'react'
import type { JSX } from 'react'
import { openInTerminal } from '@/lib/platform'
import { useT } from '@/i18n'
import { KvIcon } from '@/ui/assets'
import { Badge, Button, Input, SegmentedControl } from '@/ui/primitives'
import { formatUnixTime, resolveRoleLabel, type TerminalCommandEntry } from './types'

export interface TerminalTabPaneProps {
  entries: readonly TerminalCommandEntry[]
  workspacePath?: string
}

export function TerminalTabPane({ entries, workspacePath }: TerminalTabPaneProps): JSX.Element {
  const t = useT()

  return (
    <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', padding: 12, gap: 10 }}>
      <div className="ws-pane-toolbar" style={{ borderRadius: 'var(--r-md)', border: '1px solid var(--border)' }}>
        <div className="ws-pane-toolbar__left">
          <KvIcon name="terminal" size={13} />
          <span className="kv-mono" style={{ fontSize: 11.5, color: 'var(--fg-secondary)' }}>
            {workspacePath || t('v5.chat.telemetryUnknown')}
          </span>
        </div>
        <div className="ws-pane-toolbar__right">
          {workspacePath ? (
            <Button size="xs" variant="secondary" onClick={() => void openInTerminal(workspacePath)}>
              <KvIcon name="terminal" size={12} />
              <span>{t('v5.term.openNative')}</span>
            </Button>
          ) : null}
        </div>
      </div>

      <div className="ws-term-box">
        {entries.length === 0 ? (
          <div className="ws-empty-state">
            <KvIcon name="terminal" size={18} />
            <span>{t('v5.term.empty')}</span>
          </div>
        ) : (
          <div className="ws-term-lines">
            {entries.map((entry) => (
              <div
                key={entry.id}
                style={{
                  padding: '6px 8px',
                  borderBottom: '1px solid var(--border-subtle)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 3,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                  <span style={{ color: 'var(--accent-text)', fontWeight: 600 }}>
                    [{resolveRoleLabel(entry.role, t)}] $ {entry.command}
                  </span>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                    {entry.exitCode !== null ? (
                      <Badge tone={entry.exitCode === 0 ? 'ok' : 'danger'}>
                        {t('v5.term.exitCode', { code: entry.exitCode })}
                      </Badge>
                    ) : (
                      <Badge tone="info">{entry.status || t('v5.term.running')}</Badge>
                    )}
                    <span style={{ color: 'var(--muted)', fontSize: 10.5 }}>
                      {formatUnixTime(entry.timestamp, t('v5.chat.telemetryUnknown'))}
                    </span>
                  </span>
                </div>
                {entry.output ? (
                  <pre
                    style={{
                      margin: 0,
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-word',
                      color: 'var(--fg-secondary)',
                      fontSize: 11,
                    }}
                  >
                    {entry.output}
                  </pre>
                ) : null}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

export interface PreviewTabPaneProps {
  requestedUrl?: string | null
}

function normalizeSafeUrl(raw: string): string | null {
  const trimmed = raw.trim()
  if (!trimmed) {
    return null
  }
  const withScheme = /^[a-z]+:\/\//i.test(trimmed) ? trimmed : `http://${trimmed}`
  try {
    const parsed = new URL(withScheme)
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return parsed.toString()
    }
    return null
  } catch {
    return null
  }
}

export function PreviewTabPane({ requestedUrl }: PreviewTabPaneProps): JSX.Element {
  const t = useT()

  const [urlInput, setUrlInput] = useState(requestedUrl ?? '')
  const [activeUrl, setActiveUrl] = useState<string | null>(() =>
    requestedUrl ? normalizeSafeUrl(requestedUrl) : null
  )
  const [viewport, setViewport] = useState<'desktop' | 'mobile'>('desktop')
  const [reloadNonce, setReloadNonce] = useState(0)

  useEffect(() => {
    if (requestedUrl) {
      setUrlInput(requestedUrl)
      setActiveUrl(normalizeSafeUrl(requestedUrl))
    }
  }, [requestedUrl])

  const handleGo = (): void => {
    const next = normalizeSafeUrl(urlInput)
    setActiveUrl(next)
    setReloadNonce((n) => n + 1)
  }

  return (
    <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <div className="ws-pane-toolbar">
        <div className="ws-pane-toolbar__left" style={{ flex: 1 }}>
          <Input
            value={urlInput}
            onChange={(e) => setUrlInput(e.target.value)}
            placeholder={t('v5.preview.urlPlaceholder')}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                handleGo()
              }
            }}
          />
          <Button size="xs" variant="primary" onClick={handleGo}>
            {t('v5.preview.go')}
          </Button>
        </div>
        <div className="ws-pane-toolbar__right">
          <SegmentedControl
            size="sm"
            value={viewport}
            onChange={(val) => setViewport(val as 'desktop' | 'mobile')}
            options={[
              { value: 'desktop', label: t('v5.preview.desktop') },
              { value: 'mobile', label: t('v5.preview.mobile') },
            ]}
          />
          <Button
            size="xs"
            variant="ghost"
            disabled={!activeUrl}
            onClick={() => setReloadNonce((n) => n + 1)}
          >
            <KvIcon name="refresh" size={12} />
            <span>{t('v5.preview.reload')}</span>
          </Button>
        </div>
      </div>

      <div className="ws-pane-scroll">
        {!activeUrl ? (
          <div className="ws-empty-state">
            <KvIcon name="browser" size={20} />
            <div className="ws-empty-state__title">{t('v5.preview.emptyTitle')}</div>
            <span>{t('v5.preview.emptyDesc')}</span>
          </div>
        ) : (
          <div className={`ws-preview-frame${viewport === 'mobile' ? ' is-mobile' : ''}`}>
            <iframe
              key={`${activeUrl}-${reloadNonce}`}
              src={activeUrl}
              title={activeUrl}
              className="ws-preview-iframe"
              sandbox="allow-scripts allow-forms allow-same-origin"
            />
          </div>
        )}
      </div>
    </div>
  )
}
