/**
 * Settings · Chat & context (od-16).
 *
 * Four rows bound to real writable keys in `config.yaml` (backend
 * `PUT /api/v1/system/config`, one key per request):
 *   - `agent.max_turns`                  step limit
 *   - `streaming.enabled`                streaming toggle
 *   - `compression.max_context_ratio`    compression threshold
 *   - `compression.keep_recent_turns`    recent turns kept
 *
 * There is no save button: numbers commit on blur/Enter, the switch commits on
 * toggle. Each row saves independently, disables itself while in flight, and
 * shows the backend message inline with a retry action. Missing values stay
 * empty (never a made-up default).
 *
 * The advanced drawer exposes the real `config_file` path and hands it to the
 * existing preload capability (`window.ds.openInExplorer`) so no new IPC is
 * invented here.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { ChevronRight } from 'lucide-react'

import { useI18n } from '@/i18n'
import SettingsConfigRow from './SettingsConfigRow'
import { ErrorBanner, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'
import { fetchSystemConfig, putSystemConfig } from './settingsApi'
import type { SystemConfigRecord, SystemConfigValue } from './settingsApi'

export const CHAT_KEYS = {
  maxTurns: 'agent.max_turns',
  streaming: 'streaming.enabled',
  compressionRatio: 'compression.max_context_ratio',
  keepRecentTurns: 'compression.keep_recent_turns',
} as const

export type ChatKey = (typeof CHAT_KEYS)[keyof typeof CHAT_KEYS]

export type ChatDrafts = Record<ChatKey, string>

export const EMPTY_CHAT_DRAFTS: ChatDrafts = {
  [CHAT_KEYS.maxTurns]: '',
  [CHAT_KEYS.streaming]: '',
  [CHAT_KEYS.compressionRatio]: '',
  [CHAT_KEYS.keepRecentTurns]: '',
}

/** Text shown in a numeric input for a real file value; `null` stays empty. */
export function chatNumberText(value: SystemConfigValue | undefined): string {
  if (typeof value === 'number') {
    return String(value)
  }
  if (typeof value === 'string') {
    return value
  }
  return ''
}

export function chatDrafts(values: Record<string, SystemConfigValue>): ChatDrafts {
  return {
    [CHAT_KEYS.maxTurns]: chatNumberText(values[CHAT_KEYS.maxTurns]),
    [CHAT_KEYS.streaming]: '',
    [CHAT_KEYS.compressionRatio]: chatNumberText(values[CHAT_KEYS.compressionRatio]),
    [CHAT_KEYS.keepRecentTurns]: chatNumberText(values[CHAT_KEYS.keepRecentTurns]),
  }
}

/** Parse a numeric draft; `null` means \"not a number\" and must not be written. */
export function parseNumberDraft(raw: string): number | null {
  const trimmed = raw.trim()
  if (trimmed === '') {
    return null
  }
  const parsed = Number(trimmed)
  return Number.isFinite(parsed) ? parsed : null
}

/** Percentage label shown next to the compression threshold input. */
export function ratioPercent(raw: string): string {
  const parsed = parseNumberDraft(raw)
  return parsed === null ? '—' : `${Math.round(parsed * 100)}%`
}

export interface ChatWriteDeps {
  /** One key per request; rejects with `ApiError` on failure. */
  put: (key: string, value: SystemConfigValue) => Promise<unknown>
}

export interface ChatSaveResult {
  ok: boolean
  /** Backend message (or transport message) when `ok` is false. */
  message: string | null
  /** Value to retry with when `ok` is false. */
  value: SystemConfigValue
}

/**
 * Write exactly one config key. Exported so behaviour tests can prove the PUT
 * count and the returned error without a DOM.
 */
export async function commitChatValue(
  key: ChatKey,
  value: SystemConfigValue,
  deps: ChatWriteDeps
): Promise<ChatSaveResult> {
  try {
    await deps.put(key, value)
    return { ok: true, message: null, value }
  } catch (caught) {
    return { ok: false, message: toUiError(caught).message, value }
  }
}

export interface AgentChatViewProps {
  loaded: boolean
  loadError: UiError | null
  values: Record<string, SystemConfigValue>
  drafts: ChatDrafts
  saving: Partial<Record<ChatKey, boolean>>
  errors: Partial<Record<ChatKey, string>>
  configFile: string
  /** Whether the preload bridge can reveal a file (omit the button when false). */
  canOpenFile: boolean
  advancedOpen: boolean
  opening: boolean
  openError: string | null
  onDraft: (key: ChatKey, draft: string) => void
  onCommitNumber: (key: ChatKey) => void
  onToggleStreaming: (next: boolean) => void
  onToggleAdvanced: () => void
  onOpenFile: () => void
  onRetry: (key: ChatKey) => void
  onRetryLoad: () => void
}

/** Presentational page; no effects, so SSR tests can pin every state. */
export function AgentChatView({
  loaded,
  loadError,
  values,
  drafts,
  saving,
  errors,
  configFile,
  canOpenFile,
  advancedOpen,
  opening,
  openError,
  onDraft,
  onCommitNumber,
  onToggleStreaming,
  onToggleAdvanced,
  onOpenFile,
  onRetry,
  onRetryLoad,
}: AgentChatViewProps): JSX.Element {
  const { t } = useI18n()

  const errorNode = (key: ChatKey): ReactNode => {
    const message = errors[key]
    if (message === undefined) {
      return undefined
    }
    return (
      <>
        <span>{message}</span>
        <button
          type="button"
          className="ds-cfg-chat__retry"
          data-chat-retry={key}
          onClick={() => onRetry(key)}
        >
          {t('common.retry')}
        </button>
      </>
    )
  }

  const numberRow = (
    key: ChatKey,
    inputId: string,
    labelKey: 'settings.chat.maxTurns' | 'settings.chat.compressionRatio' | 'settings.chat.keepRecentTurns',
    min: number,
    max: number,
    step: number
  ): JSX.Element => {
    const disabled = !loaded || saving[key] === true
    return (
      <SettingsConfigRow
        key={key}
        name={key}
        htmlFor={inputId}
        label={t(labelKey)}
        error={errorNode(key)}
      >
        <input
          id={inputId}
          className="ds-cfg-chat__num"
          type="number"
          min={min}
          max={max}
          step={step}
          inputMode={step < 1 ? 'decimal' : 'numeric'}
          value={drafts[key]}
          disabled={disabled}
          data-chat-input={key}
          onChange={(event) => onDraft(key, event.target.value)}
          onBlur={() => onCommitNumber(key)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.currentTarget.blur()
            }
          }}
        />
        {key === CHAT_KEYS.compressionRatio ? (
          <span className="ds-cfg-chat__unit" data-chat-percent>
            {ratioPercent(drafts[key])}
          </span>
        ) : (
          <span className="ds-cfg-chat__unit" aria-hidden="true" />
        )}
      </SettingsConfigRow>
    )
  }

  return (
    <div className="ds-cfg-page ds-cfg-chat ds-cfg-scroll" data-pane="chat">
      <div className="ds-cfg-chat__page">
        <header className="ds-cfg-chat__head">
          <h2 className="ds-cfg-chat__title">{t('settings.chat.title')}</h2>
          <span className="ds-cfg-chat__save">{t('settings.chat.saveNote')}</span>
        </header>

        {loadError !== null ? (
          <>
            <ErrorBanner error={loadError} />
            <button
              type="button"
              className="ds-cfg-btn"
              data-chat-retry-load
              onClick={onRetryLoad}
            >
              {t('common.retry')}
            </button>
          </>
        ) : null}

        <section
          className="ds-cfg-chat__card"
          aria-busy={!loaded}
          data-chat-loading={!loaded}
          aria-label={t('settings.chat.title')}
        >
          {!loaded && loadError === null ? (
            <p className="ds-cfg-empty" data-chat-loading-note>
              {t('settings.chat.loading')}
            </p>
          ) : null}
            {numberRow(CHAT_KEYS.maxTurns, 'chat-max-turns', 'settings.chat.maxTurns', 1, 1000, 1)}

            <SettingsConfigRow
              name={CHAT_KEYS.streaming}
              label={t('settings.chat.streaming')}
              error={errorNode(CHAT_KEYS.streaming)}
            >
              <button
                type="button"
                role="switch"
                className="ds-cfg-chat__switch"
                aria-checked={values[CHAT_KEYS.streaming] === true}
                aria-label={t('settings.chat.streaming')}
                disabled={!loaded || saving[CHAT_KEYS.streaming] === true}
                data-chat-switch={CHAT_KEYS.streaming}
                onClick={() => onToggleStreaming(values[CHAT_KEYS.streaming] !== true)}
              >
                <span className="ds-cfg-chat__switch-track" aria-hidden="true">
                  <span className="ds-cfg-chat__switch-knob" />
                </span>
              </button>
              <span className="ds-cfg-chat__unit" data-chat-stream-state>
                {values[CHAT_KEYS.streaming] === true
                  ? t('settings.chat.on')
                  : t('settings.chat.off')}
              </span>
            </SettingsConfigRow>

            {numberRow(
              CHAT_KEYS.compressionRatio,
              'chat-compression-ratio',
              'settings.chat.compressionRatio',
              0.1,
              0.95,
              0.05
            )}

            {numberRow(
              CHAT_KEYS.keepRecentTurns,
              'chat-keep-recent-turns',
              'settings.chat.keepRecentTurns',
              1,
              100,
              1
            )}
        </section>

        <div className="ds-cfg-chat__adv">
          <button
            type="button"
            className="ds-cfg-chat__adv-toggle"
            aria-expanded={advancedOpen}
            aria-controls="chat-advanced-panel"
            data-chat-advanced-toggle
            onClick={onToggleAdvanced}
          >
            {t('settings.chat.advanced')}
            <ChevronRight size={12} strokeWidth={2.2} aria-hidden="true" />
          </button>

          {advancedOpen ? (
            <div
              className="ds-cfg-chat__adv-panel"
              id="chat-advanced-panel"
              data-chat-advanced-panel
            >
              <p className="ds-cfg-chat__adv-text">
                {configFile === '' ? t('settings.chat.configFileUnknown') : configFile}
              </p>
              {canOpenFile && configFile !== '' ? (
                <button
                  type="button"
                  className="ds-cfg-btn"
                  data-chat-open-file
                  disabled={opening}
                  onClick={onOpenFile}
                >
                  {opening ? t('settings.chat.opening') : t('settings.chat.openFile')}
                </button>
              ) : null}
            </div>
          ) : null}
          {openError !== null ? (
            <p className="ds-cfg-chat__adv-error" role="alert">
              {openError}
            </p>
          ) : null}
        </div>
      </div>
    </div>
  )
}

/** Container: loads the real file values, then writes one key per interaction. */
export default function AgentChatTab(): JSX.Element {
  const { t } = useI18n()
  const [config, setConfig] = useState<SystemConfigRecord | null>(null)
  const [drafts, setDrafts] = useState<ChatDrafts>(EMPTY_CHAT_DRAFTS)
  const [saving, setSaving] = useState<Partial<Record<ChatKey, boolean>>>({})
  const [errors, setErrors] = useState<Partial<Record<ChatKey, string>>>({})
  const [loadError, setLoadError] = useState<UiError | null>(null)
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [opening, setOpening] = useState(false)
  const [openError, setOpenError] = useState<string | null>(null)
  const retryValues = useRef<Partial<Record<ChatKey, SystemConfigValue>>>({})

  const load = useCallback(async (signal?: AbortSignal): Promise<void> => {
    setLoadError(null)
    try {
      const next = await fetchSystemConfig(signal)
      setConfig(next)
      setDrafts(chatDrafts(next.values))
    } catch (caught) {
      if (signal?.aborted === true) {
        return
      }
      setConfig(null)
      setLoadError(toUiError(caught))
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  const clearError = (key: ChatKey): void => {
    setErrors((previous) => {
      if (previous[key] === undefined) {
        return previous
      }
      const next = { ...previous }
      delete next[key]
      return next
    })
  }

  const commit = async (key: ChatKey, value: SystemConfigValue): Promise<void> => {
    if (saving[key] === true) {
      return
    }
    retryValues.current[key] = value
    setSaving((previous) => ({ ...previous, [key]: true }))
    clearError(key)
    const result = await commitChatValue(key, value, { put: putSystemConfig })
    if (result.ok) {
      setConfig((previous) =>
        previous === null
          ? previous
          : { ...previous, values: { ...previous.values, [key]: value } }
      )
      setDrafts((previous) => ({
        ...previous,
        [key]: key === CHAT_KEYS.streaming ? previous[key] : String(value),
      }))
    } else {
      setErrors((previous) => ({
        ...previous,
        [key]: result.message ?? t('settings.chat.saveFailed'),
      }))
    }
    setSaving((previous) => ({ ...previous, [key]: false }))
  }

  const commitNumber = (key: ChatKey): void => {
    if (config === null || saving[key] === true) {
      return
    }
    const parsed = parseNumberDraft(drafts[key])
    if (parsed === null) {
      setErrors((previous) => ({ ...previous, [key]: t('settings.chat.invalidNumber') }))
      return
    }
    if (config.values[key] === parsed) {
      clearError(key)
      return
    }
    void commit(key, parsed)
  }

  const retry = (key: ChatKey): void => {
    const last = retryValues.current[key]
    if (last !== undefined) {
      void commit(key, last)
      return
    }
    commitNumber(key)
  }

  const openConfigFile = async (): Promise<void> => {
    const file = config?.config_file ?? ''
    if (file === '') {
      return
    }
    const bridge = typeof window === 'undefined' ? undefined : window.ds
    if (bridge?.openInExplorer === undefined) {
      // No preload capability: keep the path visible instead of faking an open.
      return
    }
    setOpening(true)
    setOpenError(null)
    try {
      const opened = await bridge.openInExplorer(file)
      if (!opened) {
        setOpenError(t('settings.chat.openFileFailed'))
      }
    } catch (caught) {
      setOpenError(toUiError(caught).message || t('settings.chat.openFileFailed'))
    } finally {
      setOpening(false)
    }
  }

  const canOpenFile =
    typeof window !== 'undefined' && typeof window.ds?.openInExplorer === 'function'

  return (
    <AgentChatView
      loaded={config !== null}
      loadError={loadError}
      values={config?.values ?? {}}
      drafts={drafts}
      saving={saving}
      errors={errors}
      configFile={config?.config_file ?? ''}
      canOpenFile={canOpenFile}
      advancedOpen={advancedOpen}
      opening={opening}
      openError={openError}
      onDraft={(key, draft) => {
        clearError(key)
        setDrafts((previous) => ({ ...previous, [key]: draft }))
      }}
      onCommitNumber={commitNumber}
      onToggleStreaming={(next) => void commit(CHAT_KEYS.streaming, next)}
      onToggleAdvanced={() => setAdvancedOpen((previous) => !previous)}
      onOpenFile={() => void openConfigFile()}
      onRetry={retry}
      onRetryLoad={() => void load()}
    />
  )
}
