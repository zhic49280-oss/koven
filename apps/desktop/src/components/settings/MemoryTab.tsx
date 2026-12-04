/**
 * Settings · Memory (view + clear).
 *
 * Read-only preview of the two long-term memory files (`MEMORY.md` / `USER.md`)
 * with per-file character usage, a top-level empty state, and a confirmed clear
 * that resets a file to its template. Data comes from `GET /memory`; clear is
 * `DELETE /memory/{target}`. The pure `MemoryView` is exported for SSR tests.
 *
 * `SettingsDialog` is intentionally NOT modified — this tab is standalone.
 */

import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'

import { useT } from '@/i18n'
import { ConfirmDialog } from './ConfirmDialog'
import { ErrorBanner, SectionHead, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'
import { clearMemory, fetchMemory } from './settingsApi'
import type { MemoryFileRecord, MemoryState, MemoryTarget } from './settingsApi'

/** Fixed display order: memory first, then user. */
const ORDER: readonly MemoryTarget[] = ['memory', 'user']

function orderedFiles(files: readonly MemoryFileRecord[]): MemoryFileRecord[] {
  return [...files].sort((a, b) => ORDER.indexOf(a.target) - ORDER.indexOf(b.target))
}

export interface ClearDeps {
  clear: (target: MemoryTarget) => Promise<unknown>
  load: () => Promise<MemoryState>
}

/**
 * Clear one target, then reload. The reload is what the caller renders, so a
 * failed clear throws and never shows a fake "cleared" state.
 */
export async function clearMemoryAndReload(
  target: MemoryTarget,
  deps: ClearDeps
): Promise<MemoryState> {
  await deps.clear(target)
  return deps.load()
}

export interface MemoryViewProps {
  state: MemoryState | null
  loadError: UiError | null
  error: UiError | null
  notice: string | null
  /** Target currently being cleared, or null. */
  clearing: MemoryTarget | null
  /** Target awaiting confirmation, or null when the dialog is closed. */
  confirmTarget: MemoryTarget | null
  onRequestClear: (target: MemoryTarget) => void
  onConfirmClear: () => void
  onCancelClear: () => void
  onRetry: () => void
}

export function MemoryView({
  state,
  loadError,
  error,
  notice,
  clearing,
  confirmTarget,
  onRequestClear,
  onConfirmClear,
  onCancelClear,
  onRetry,
}: MemoryViewProps): JSX.Element {
  const t = useT()
  const files = state === null ? [] : orderedFiles(state.files)
  const totalChars = files.reduce((sum, file) => sum + file.chars, 0)

  return (
    <div className="ds-cfg-page ds-cfg-page--general ds-cfg-scroll" data-pane="memory">
      <section className="ds-cfg-sec">
        <SectionHead
          eyebrow={t('settings.memory.eyebrow')}
          title={t('settings.memory.title')}
          hint={t('settings.memory.hint')}
        />

        <ErrorBanner error={loadError} />
        <ErrorBanner error={error} />
        {notice !== null ? <p className="ds-cfg-notice">{notice}</p> : null}

        {loadError !== null ? (
          <button type="button" className="ds-cfg-btn" data-memory-retry onClick={onRetry}>
            {t('common.retry')}
          </button>
        ) : state === null ? (
          <p className="ds-cfg-empty">{t('settings.memory.loading')}</p>
        ) : (
          <>
            {totalChars === 0 ? (
              <p className="ds-cfg-empty" data-memory-empty>
                {t('settings.memory.empty')}
              </p>
            ) : null}
            <div className="ds-cfg-memory-list">
              {files.map((file) => (
                <article
                  className="ds-cfg-memory"
                  key={file.target}
                  data-memory-file={file.target}
                >
                  <header className="ds-cfg-memory__head">
                    <span className="ds-cfg-memory__label">
                      {file.target === 'memory'
                        ? t('settings.memory.memoryLabel')
                        : t('settings.memory.userLabel')}
                    </span>
                    <span className="ds-cfg-memory__usage" data-memory-usage={file.target}>
                      {t('settings.memory.usage', { chars: file.chars, limit: file.limit })}
                    </span>
                    <button
                      type="button"
                      className="ds-cfg-btn ds-cfg-btn--sm"
                      data-memory-clear={file.target}
                      disabled={file.chars === 0 || clearing !== null}
                      onClick={() => onRequestClear(file.target)}
                    >
                      {clearing === file.target
                        ? t('settings.memory.clearing')
                        : t('settings.memory.clear')}
                    </button>
                  </header>
                  {file.chars > 0 && file.content.trim() !== '' ? (
                    <pre className="ds-cfg-memory__preview ds-cfg-mono" data-memory-preview={file.target}>
                      {file.content}
                    </pre>
                  ) : file.exists ? null : (
                    <p className="ds-cfg-memory__missing">{t('settings.memory.missing')}</p>
                  )}
                </article>
              ))}
            </div>
          </>
        )}
      </section>

      <ConfirmDialog
        open={confirmTarget !== null}
        title={t('settings.memory.clearTitle')}
        body={t('settings.memory.clearBody')}
        confirmLabel={t('settings.memory.clearConfirm')}
        cancelLabel={t('settings.memory.cancel')}
        tone="danger"
        onConfirm={onConfirmClear}
        onCancel={onCancelClear}
      />
    </div>
  )
}

export default function MemoryTab(): JSX.Element {
  const t = useT()
  const [state, setState] = useState<MemoryState | null>(null)
  const [loadError, setLoadError] = useState<UiError | null>(null)
  const [error, setError] = useState<UiError | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [clearing, setClearing] = useState<MemoryTarget | null>(null)
  const [confirmTarget, setConfirmTarget] = useState<MemoryTarget | null>(null)

  const load = useCallback(async (signal?: AbortSignal): Promise<void> => {
    setLoadError(null)
    try {
      setState(await fetchMemory(signal))
    } catch (caught) {
      if (signal?.aborted === true) {
        return
      }
      setState(null)
      setLoadError(toUiError(caught))
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  const handleConfirmClear = async (): Promise<void> => {
    const target = confirmTarget
    if (target === null) {
      return
    }
    setConfirmTarget(null)
    setClearing(target)
    setError(null)
    setNotice(null)
    try {
      const next = await clearMemoryAndReload(target, {
        clear: clearMemory,
        load: () => fetchMemory(),
      })
      setState(next)
      setNotice(t('settings.memory.clearedNotice'))
    } catch (caught) {
      setError(toUiError(caught))
    } finally {
      setClearing(null)
    }
  }

  return (
    <MemoryView
      state={state}
      loadError={loadError}
      error={error}
      notice={notice}
      clearing={clearing}
      confirmTarget={confirmTarget}
      onRequestClear={(target) => setConfirmTarget(target)}
      onConfirmClear={() => void handleConfirmClear()}
      onCancelClear={() => setConfirmTarget(null)}
      onRetry={() => void load()}
    />
  )
}
