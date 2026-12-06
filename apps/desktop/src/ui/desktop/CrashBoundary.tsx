/**
 * Renderer crash fallback (§23 崩溃兜底).
 *
 * React errors never reach the window: `CrashBoundary` catches them, hands the
 * sanitized entry to the existing `reportCrash` (→ preload → main process
 * `logs/renderer-crash.log`, local only), and paints the design's crash card
 * instead of a white screen.
 *
 * The card offers the two things that are actually possible here:
 * - 重新加载 — reload the window (host can supply `onReload` for tests);
 * - 导出日志 — save the entries captured during this session through the
 *   existing `window.ds.saveFile` bridge. No bridge → say so, never pretend.
 */

import { Component, useState } from 'react'
import type { ErrorInfo, JSX, ReactNode } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { reportCrash } from '../../crashLog'
import { sanitizeCrashEntry } from '../../../shared/crashLog'
import type { CrashLogEntry } from '../../../shared/crashLog'
import { useInsideStatesRoot, withStatesRoot } from './scope'
import '../design/states.scoped.css'

interface SaveFileBridge {
  saveFile?: (input: { defaultName: string; data: Uint8Array }) => Promise<{
    saved: boolean
    path: string | null
  }>
}

function saveFileBridge(): SaveFileBridge | undefined {
  if (typeof window === 'undefined') {
    return undefined
  }
  return window.ds as unknown as SaveFileBridge | undefined
}

function crashCode(): string {
  const time = new Date().toISOString().slice(11, 19)
  return `RENDERER_RENDER_ERROR · ${time}`
}

export interface CrashScreenProps {
  /** Diagnostic code shown under the description. */
  code: string
  /** Defaults to `window.location.reload()`. */
  onReload?: () => void
  /** Entries captured for export; empty means "nothing captured yet". */
  entries?: readonly CrashLogEntry[]
}

export function CrashScreen({ code, onReload, entries = [] }: CrashScreenProps): JSX.Element {
  const t = useT()
  const inside = useInsideStatesRoot()
  const [reloading, setReloading] = useState(false)
  const [status, setStatus] = useState<MessageKey | null>(null)
  const [exportedPath, setExportedPath] = useState<string | null>(null)

  const reload = (): void => {
    setReloading(true)
    setStatus('desktop.crash.reloading')
    if (onReload !== undefined) {
      onReload()
      return
    }
    if (typeof window !== 'undefined') {
      window.location.reload()
    }
  }

  const exportLog = async (): Promise<void> => {
    const lines = entries.map((entry) => JSON.stringify(entry))
    const payload = lines.length > 0 ? `${lines.join('\n')}\n` : ''
    const bridge = saveFileBridge()
    if (bridge?.saveFile === undefined) {
      setStatus('desktop.crash.noChannel')
      return
    }
    try {
      const result = await bridge.saveFile({
        defaultName: 'koven-renderer-crash.log',
        data: new TextEncoder().encode(payload)
      })
      if (result.saved && result.path !== null) {
        setExportedPath(result.path)
        setStatus('desktop.crash.exported')
      } else {
        setStatus('desktop.crash.exportFailed')
      }
    } catch {
      setStatus('desktop.crash.exportFailed')
    }
  }

  return withStatesRoot(
    inside,
    <div className="crash-stage" data-testid="crash-screen">
      <div className="cs-bar">
        <i />
        <i />
        <i />
        <span>Koven</span>
      </div>
      <div className="cs-body">
        <div className="cs-mock" aria-hidden="true">
          <div className="cs-nav">
            <i />
            <i />
            <i />
            <i />
            <i />
          </div>
          <div className="cs-main">
            <div className="ln w1" />
            <div className="ln w2" />
            <div className="ln w3" />
            <div className="cs-card">
              <i style={{ width: '70%' }} />
              <i style={{ width: '92%' }} />
              <i style={{ width: '54%' }} />
            </div>
            <div className="ln w2" />
            <div className="ln w1" />
          </div>
        </div>
        <div className="crash on">
          <div className="crash-card">
            <span className="ico" aria-hidden="true">
              <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.7}>
                <path d="M10 2.6 18 17H2Z" />
                <path d="M10 7.6v4M10 14h.01" />
              </svg>
            </span>
            <h3>{t('desktop.crash.title')}</h3>
            <p>{t('desktop.crash.desc')}</p>
            <div className={`crash-prog${reloading ? ' on' : ''}`}>
              <i />
            </div>
            <div className="code" data-testid="crash-code">
              {code}
            </div>
            <div className="acts">
              <button type="button" className="btn pri sm" data-testid="crash-reload" onClick={reload}>
                {t('desktop.crash.reload')}
              </button>
              <button
                type="button"
                className="btn sm"
                data-testid="crash-export"
                onClick={() => void exportLog()}
              >
                {t('desktop.crash.export')}
              </button>
            </div>
            <span role="status" aria-live="polite" data-testid="crash-status">
              {status === 'desktop.crash.exported' && exportedPath !== null
                ? t('desktop.crash.exported', { path: exportedPath })
                : status === null
                  ? ''
                  : t(status)}
            </span>
          </div>
        </div>
      </div>
    </div>
  )
}

export interface CrashBoundaryProps {
  children: ReactNode
  /** Defaults to `window.location.reload()`. */
  onReload?: () => void
  /** Observability hook for hosts/tests; called after the entry is reported. */
  onError?: (error: Error, info: ErrorInfo) => void
}

interface CrashBoundaryState {
  code: string | null
  entries: readonly CrashLogEntry[]
}

export class CrashBoundary extends Component<CrashBoundaryProps, CrashBoundaryState> {
  state: CrashBoundaryState = { code: null, entries: [] }

  static getDerivedStateFromError(): Partial<CrashBoundaryState> {
    return { code: crashCode() }
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    const stack = [error.stack ?? '', info.componentStack ?? ''].filter((part) => part.length > 0).join('\n')
    const entry = sanitizeCrashEntry({ kind: 'react-error', message: error.message, stack })
    if (entry !== null) {
      reportCrash(entry)
      this.setState((previous) => ({ entries: [...previous.entries, entry] }))
    }
    this.props.onError?.(error, info)
  }

  render(): ReactNode {
    if (this.state.code !== null) {
      return (
        <CrashScreen code={this.state.code} entries={this.state.entries} onReload={this.props.onReload} />
      )
    }
    return this.props.children
  }
}
