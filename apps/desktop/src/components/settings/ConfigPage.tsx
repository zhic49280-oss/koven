/**
 * Shared engine for the auto-saving config pages under the Agent group.
 *
 * Each page declares a small table of rows (one `config.yaml` key per row) and
 * renders it with `SettingsConfigRow`. Interaction follows `AgentChatTab`:
 * one PUT per change, no page-level save button, the row disables itself while
 * in flight and shows the backend message inline with a retry action. Numbers
 * commit on blur/Enter; switches, segmented choices and selects commit on
 * pick. Values that are missing from the file stay empty / unselected instead
 * of falling back to a code default.
 *
 * While the first read is in flight the card renders skeleton rows (never a
 * blank pane), and a failed read shows the error banner plus a retry button.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { JSX, ReactNode } from 'react'

import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import SettingsConfigRow from './SettingsConfigRow'
import { ErrorBanner, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'
import { fetchSystemConfig, putSystemConfig } from './settingsApi'
import type { SystemConfigRecord, SystemConfigValue } from './settingsApi'

export interface ConfigChoiceOption {
  value: string
  labelKey: MessageKey
}

interface ConfigRowBase<K extends string> {
  key: K
  labelKey: MessageKey
}

export interface ConfigNumberRow<K extends string> extends ConfigRowBase<K> {
  kind: 'number'
  inputId: string
  min: number
  max: number
  step?: number
}

export interface ConfigTextRow<K extends string> extends ConfigRowBase<K> {
  kind: 'text'
  inputId: string
  /** Optional placeholder key; omit for a plain empty field. */
  placeholderKey?: MessageKey
  maxLength?: number
}

export interface ConfigSwitchRow<K extends string> extends ConfigRowBase<K> {
  kind: 'switch'
}

export interface ConfigChoiceRow<K extends string> extends ConfigRowBase<K> {
  kind: 'choice'
  options: readonly ConfigChoiceOption[]
}

export interface ConfigSelectRow<K extends string> extends ConfigRowBase<K> {
  kind: 'select'
  inputId: string
  options: readonly ConfigChoiceOption[]
}

export type ConfigRowSpec<K extends string> =
  | ConfigNumberRow<K>
  | ConfigTextRow<K>
  | ConfigSwitchRow<K>
  | ConfigChoiceRow<K>
  | ConfigSelectRow<K>

/** Text shown for a numeric draft; only real values become text. */
export function configNumberText(value: SystemConfigValue | undefined): string {
  if (typeof value === 'number') {
    return String(value)
  }
  if (typeof value === 'string') {
    return value
  }
  return ''
}

/** Number inputs keep the file text; other row kinds carry an empty draft. */
export function configDrafts<K extends string>(
  keys: readonly K[],
  values: Record<string, SystemConfigValue>
): Record<K, string> {
  const drafts = {} as Record<K, string>
  for (const key of keys) {
    drafts[key] = configNumberText(values[key])
  }
  return drafts
}

/** Parse a numeric draft; `null` means "not a number" and must not be written. */
export function parseConfigNumber(raw: string): number | null {
  const trimmed = raw.trim()
  if (trimmed === '') {
    return null
  }
  const parsed = Number(trimmed)
  return Number.isFinite(parsed) ? parsed : null
}

/**
 * Parse a text draft the way the backend validates strings: surrounding
 * whitespace is trimmed and a blank value is rejected instead of written.
 */
export function parseConfigText(raw: string): string | null {
  const trimmed = raw.trim()
  return trimmed === '' ? null : trimmed
}

export interface ConfigWriteDeps {
  /** One key per request; rejects with `ApiError` on failure. */
  put: (key: string, value: SystemConfigValue) => Promise<unknown>
}

export interface ConfigSaveResult {
  ok: boolean
  /** Backend message (or transport message) when `ok` is false. */
  message: string | null
  /** Value to retry with when `ok` is false. */
  value: SystemConfigValue
}

/**
 * Write exactly one config key. Exported so behaviour tests can prove the PUT
 * count and the returned 422 message without a DOM.
 */
export async function commitConfigValue(
  key: string,
  value: SystemConfigValue,
  deps: ConfigWriteDeps
): Promise<ConfigSaveResult> {
  try {
    await deps.put(key, value)
    return { ok: true, message: null, value }
  } catch (caught) {
    return { ok: false, message: toUiError(caught).message, value }
  }
}

export interface ConfigPageViewProps<K extends string> {
  /** Pane id used by `SettingsDialog` and probes (`data-pane`). */
  pane: string
  titleKey: MessageKey
  /** Optional one-line description under the title. */
  hintKey?: MessageKey
  rows: readonly ConfigRowSpec<K>[]
  loaded: boolean
  loadError: UiError | null
  /** File values, keyed by dot path; missing keys are absent (not defaulted). */
  values: Record<string, SystemConfigValue>
  drafts: Record<K, string>
  saving: Partial<Record<K, boolean>>
  errors: Partial<Record<K, string>>
  onDraft: (key: K, draft: string) => void
  onCommitNumber: (key: K) => void
  onCommitText?: (key: K) => void
  onSelect: (key: K, value: string) => void
  onToggle: (key: K, next: boolean) => void
  onRetry: (key: K) => void
  onRetryLoad: () => void
}

/** Presentational page; no effects, so SSR tests can pin every state. */
export function ConfigPageView<K extends string>({
  pane,
  titleKey,
  hintKey,
  rows,
  loaded,
  loadError,
  values,
  drafts,
  saving,
  errors,
  onDraft,
  onCommitNumber,
  onCommitText,
  onSelect,
  onToggle,
  onRetry,
  onRetryLoad,
}: ConfigPageViewProps<K>): JSX.Element {
  const { t } = useI18n()

  const errorNode = (key: K): ReactNode => {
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
          data-config-retry={key}
          onClick={() => onRetry(key)}
        >
          {t('common.retry')}
        </button>
      </>
    )
  }

  const labelOf = (key: MessageKey): string => t(key)

  const renderControl = (row: ConfigRowSpec<K>): JSX.Element => {
    const label = labelOf(row.labelKey)
    const disabled = !loaded || saving[row.key] === true

    if (row.kind === 'number') {
      return (
        <input
          id={row.inputId}
          className="ds-cfg-chat__num"
          type="number"
          min={row.min}
          max={row.max}
          step={row.step ?? 1}
          inputMode={row.step !== undefined && row.step < 1 ? 'decimal' : 'numeric'}
          value={drafts[row.key]}
          disabled={disabled}
          aria-label={label}
          data-config-number={row.key}
          onChange={(event) => onDraft(row.key, event.target.value)}
          onBlur={() => onCommitNumber(row.key)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.currentTarget.blur()
            }
          }}
        />
      )
    }

    if (row.kind === 'text') {
      return (
        <input
          id={row.inputId}
          className="ds-cfg-input"
          type="text"
          maxLength={row.maxLength}
          value={drafts[row.key]}
          disabled={disabled}
          aria-label={label}
          placeholder={row.placeholderKey === undefined ? undefined : t(row.placeholderKey)}
          data-config-text={row.key}
          onChange={(event) => onDraft(row.key, event.target.value)}
          onBlur={() => onCommitText?.(row.key)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.currentTarget.blur()
            }
          }}
        />
      )
    }

    if (row.kind === 'switch') {
      const on = values[row.key] === true
      return (
        <>
          <button
            type="button"
            role="switch"
            className="ds-cfg-chat__switch"
            aria-checked={on}
            aria-label={label}
            disabled={disabled}
            data-config-switch={row.key}
            onClick={() => onToggle(row.key, !on)}
          >
            <span className="ds-cfg-chat__switch-track" aria-hidden="true">
              <span className="ds-cfg-chat__switch-knob" />
            </span>
          </button>
          <span className="ds-cfg-chat__unit" data-config-state={row.key}>
            {on ? t('settings.config.on') : t('settings.config.off')}
          </span>
        </>
      )
    }

    if (row.kind === 'choice') {
      const current = typeof values[row.key] === 'string' ? String(values[row.key]) : ''
      return (
        <div
          className="ds-cfg-choices"
          role="radiogroup"
          aria-label={label}
          data-config-choices={row.key}
        >
          {row.options.map((option) => {
            const selected = current === option.value
            return (
              <button
                key={option.value}
                type="button"
                role="radio"
                aria-checked={selected}
                className={`ds-cfg-choice${selected ? ' is-active' : ''}`}
                disabled={disabled}
                data-config-choice={`${row.key}:${option.value}`}
                onClick={() => onSelect(row.key, option.value)}
              >
                {t(option.labelKey)}
              </button>
            )
          })}
        </div>
      )
    }

    const current = typeof values[row.key] === 'string' ? String(values[row.key]) : ''
    const unknownCurrent = current !== '' && !row.options.some((option) => option.value === current)
    return (
      <select
        id={row.inputId}
        className="ds-cfg-select ds-cfg-config__select"
        aria-label={label}
        data-config-select={row.key}
        value={current}
        disabled={disabled}
        onChange={(event) => onSelect(row.key, event.target.value)}
      >
        {current === '' ? (
          <option value="">{t('settings.configFile.unset')}</option>
        ) : null}
        {unknownCurrent ? <option value={current}>{current}</option> : null}
        {row.options.map((option) => (
          <option key={option.value} value={option.value}>
            {t(option.labelKey)}
          </option>
        ))}
      </select>
    )
  }

  const rowNode = (row: ConfigRowSpec<K>): JSX.Element => {
    const label = labelOf(row.labelKey)
    const needsInput = row.kind === 'number' || row.kind === 'text' || row.kind === 'select'
    return (
      <SettingsConfigRow
        key={row.key}
        name={row.key}
        htmlFor={needsInput ? row.inputId : undefined}
        label={label}
        error={errorNode(row.key)}
      >
        {renderControl(row)}
      </SettingsConfigRow>
    )
  }

  return (
    <div className="ds-cfg-page ds-cfg-config ds-cfg-scroll" data-pane={pane}>
      <div className="ds-cfg-config__page">
        <header className="ds-cfg-config__head">
          <h2 className="ds-cfg-config__title">{t(titleKey)}</h2>
          <span className="ds-cfg-config__save">{t('settings.config.saveNote')}</span>
        </header>

        {hintKey !== undefined ? (
          <p className="ds-cfg-hint ds-cfg-config__hint" data-config-hint>
            {t(hintKey)}
          </p>
        ) : null}

        {loadError !== null ? (
          <>
            <ErrorBanner error={loadError} />
            <button type="button" className="ds-cfg-btn" data-config-retry-load onClick={onRetryLoad}>
              {t('common.retry')}
            </button>
          </>
        ) : (
          <section className="ds-cfg-config__card" aria-busy={!loaded} aria-label={t(titleKey)}>
            {!loaded
              ? rows.map((row) => (
                  <div className="ds-cfg-configrow" key={row.key} data-config-skeleton={row.key}>
                    <div className="ds-cfg-configrow__main">
                      <span className="ds-cfg-skel ds-cfg-skel--label" aria-hidden="true" />
                      <span className="ds-cfg-skel ds-cfg-skel--control" aria-hidden="true" />
                    </div>
                  </div>
                ))
              : rows.map(rowNode)}
          </section>
        )}
      </div>
    </div>
  )
}

export interface ConfigForm<K extends string> {
  config: SystemConfigRecord | null
  values: Record<string, SystemConfigValue>
  drafts: Record<K, string>
  saving: Partial<Record<K, boolean>>
  errors: Partial<Record<K, string>>
  loadError: UiError | null
  onDraft: (key: K, draft: string) => void
  onCommitNumber: (key: K) => void
  onCommitText?: (key: K) => void
  onSelect: (key: K, value: string) => void
  onToggle: (key: K, next: boolean) => void
  onRetry: (key: K) => void
  onReload: () => void
}

/** Container state: loads the real file, then writes one key per change. */
export function useConfigForm<K extends string>(keys: readonly K[]): ConfigForm<K> {
  const { t } = useI18n()
  const [config, setConfig] = useState<SystemConfigRecord | null>(null)
  const [drafts, setDrafts] = useState<Record<K, string>>(() => configDrafts(keys, {}))
  const [saving, setSaving] = useState<Partial<Record<K, boolean>>>({})
  const [errors, setErrors] = useState<Partial<Record<K, string>>>({})
  const [loadError, setLoadError] = useState<UiError | null>(null)
  const retryValues = useRef<Partial<Record<K, SystemConfigValue>>>({})
  /** Kind of the last local validation failure, so retry re-runs the right parser. */
  const retryKind = useRef<Partial<Record<K, 'number' | 'text'>>>({})

  const load = useCallback(
    async (signal?: AbortSignal): Promise<void> => {
      setLoadError(null)
      try {
        const next = await fetchSystemConfig(signal)
        setConfig(next)
        setDrafts(configDrafts(keys, next.values))
      } catch (caught) {
        if (signal?.aborted === true) {
          return
        }
        setConfig(null)
        setLoadError(toUiError(caught))
      }
    },
    [keys]
  )

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  const clearError = (key: K): void => {
    setErrors((previous) => {
      if (previous[key] === undefined) {
        return previous
      }
      const next = { ...previous }
      delete next[key]
      return next
    })
  }

  const commit = async (key: K, value: SystemConfigValue): Promise<void> => {
    if (saving[key] === true) {
      return
    }
    retryValues.current[key] = value
    setSaving((previous) => ({ ...previous, [key]: true }))
    clearError(key)
    const result = await commitConfigValue(key, value, { put: putSystemConfig })
    if (result.ok) {
      setConfig((previous) =>
        previous === null
          ? previous
          : { ...previous, values: { ...previous.values, [key]: value } }
      )
      if (typeof value === 'number' || typeof value === 'string') {
        setDrafts((previous) => ({ ...previous, [key]: String(value) }))
      }
    } else {
      setErrors((previous) => ({
        ...previous,
        [key]: result.message ?? t('settings.config.saveFailed'),
      }))
    }
    setSaving((previous) => ({ ...previous, [key]: false }))
  }

  const commitNumber = (key: K): void => {
    if (config === null || saving[key] === true) {
      return
    }
    const parsed = parseConfigNumber(drafts[key])
    if (parsed === null) {
      retryKind.current[key] = 'number'
      setErrors((previous) => ({ ...previous, [key]: t('settings.config.invalidNumber') }))
      return
    }
    if (config.values[key] === parsed) {
      clearError(key)
      return
    }
    void commit(key, parsed)
  }

  const commitText = (key: K): void => {
    if (config === null || saving[key] === true) {
      return
    }
    const parsed = parseConfigText(drafts[key])
    if (parsed === null) {
      retryKind.current[key] = 'text'
      setErrors((previous) => ({ ...previous, [key]: t('settings.config.invalidText') }))
      return
    }
    setDrafts((previous) => ({ ...previous, [key]: parsed }))
    if (config.values[key] === parsed) {
      clearError(key)
      return
    }
    void commit(key, parsed)
  }

  const retry = (key: K): void => {
    const last = retryValues.current[key]
    if (last !== undefined) {
      void commit(key, last)
      return
    }
    if (retryKind.current[key] === 'text') {
      commitText(key)
      return
    }
    commitNumber(key)
  }

  return {
    config,
    values: config?.values ?? {},
    drafts,
    saving,
    errors,
    loadError,
    onDraft: (key, draft) => {
      clearError(key)
      setDrafts((previous) => ({ ...previous, [key]: draft }))
    },
    onCommitNumber: commitNumber,
    onCommitText: commitText,
    onSelect: (key, value) => {
      if (config !== null && config.values[key] === value) {
        clearError(key)
        return
      }
      void commit(key, value)
    },
    onToggle: (key, next) => {
      if (config !== null && (config.values[key] === true) === next) {
        clearError(key)
        return
      }
      void commit(key, next)
    },
    onRetry: retry,
    onReload: () => void load(),
  }
}
