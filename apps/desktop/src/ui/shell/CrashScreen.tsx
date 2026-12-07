import { Component } from 'react'
import type { ErrorInfo, JSX, ReactNode } from 'react'
import { saveFile } from '@/lib/platform'
import { useT } from '@/i18n'
import { KvIcon } from '@/ui/assets'
import { Button } from '@/ui/primitives'

interface CrashViewProps {
  message: string
  stack: string
}

function CrashFallbackView({ message, stack }: CrashViewProps): JSX.Element {
  const t = useT()

  const handleSave = async (): Promise<void> => {
    const content = `Koven Renderer Crash Report\nTime: ${new Date().toISOString()}\n\n${message}\n\n${stack}\n`
    const bytes = new TextEncoder().encode(content)
    await saveFile({
      defaultName: `koven-crash-${Date.now()}.log`,
      data: bytes,
    })
  }

  return (
    <div className="kv-crash-screen" role="alert">
      <div className="kv-crash-card">
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <span style={{ color: 'var(--status-danger)', display: 'inline-flex' }}>
            <KvIcon name="alert" size={20} />
          </span>
          <h2 style={{ margin: 0, fontSize: 'var(--text-lg)' }}>{t('v5.crash.title')}</h2>
        </div>
        <p style={{ margin: 0, fontSize: 'var(--text-sm)', color: 'var(--fg-secondary)' }}>
          {t('v5.crash.desc')}
        </p>
        <pre
          className="kv-mono"
          style={{
            margin: 0,
            padding: 10,
            borderRadius: 'var(--r-sm)',
            background: 'var(--surface-recessed)',
            border: '1px solid var(--border)',
            fontSize: 'var(--text-xs)',
            maxHeight: 160,
            overflow: 'auto',
          }}
        >
          {message}
        </pre>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <Button variant="secondary" onClick={() => void handleSave()}>
            <KvIcon name="export" size={14} />
            <span>{t('v5.crash.saveLog')}</span>
          </Button>
          <Button
            variant="primary"
            onClick={() => {
              if (typeof window !== 'undefined') {
                window.location.reload()
              }
            }}
          >
            <KvIcon name="refresh" size={14} />
            <span>{t('v5.crash.reload')}</span>
          </Button>
        </div>
      </div>
    </div>
  )
}

interface BoundaryState {
  error: Error | null
}

export class CrashBoundary extends Component<{ children: ReactNode }, BoundaryState> {
  override state: BoundaryState = { error: null }

  static getDerivedStateFromError(error: Error): BoundaryState {
    return { error }
  }

  override componentDidCatch(_error: Error, _info: ErrorInfo): void {
    // Handled cleanly via global crashLog listener & fallback view.
  }

  override render(): ReactNode {
    if (this.state.error !== null) {
      return (
        <CrashFallbackView
          message={this.state.error.message || 'Unknown error'}
          stack={this.state.error.stack ?? ''}
        />
      )
    }
    return this.props.children
  }
}
