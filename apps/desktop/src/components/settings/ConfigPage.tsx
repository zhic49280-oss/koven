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
  /** Optional secondary line under the label (one sentence, no promises). */
  hintKey?: MessageKey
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

/**
 * Comma-separated list row (`tools.disabled` / `plugins.enabled`).
 *
 * The draft is free text; on commit it becomes a trimmed, de-duplicated
 * `string[]`. A blank draft is a real value here (`[]` = no restriction), so it
 * is written instead of being rejected as "must not be empty".
 */
export interface ConfigListRow<K extends string> extends ConfigRowBase<K> {
  kind: 'list'
  inputId: string
  placeholderKey?: MessageKey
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
  | ConfigListRow<K>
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

/**
 * Text shown for any draft: lists render as `a, b` so the field round-trips
 * through the same comma-separated shape the user types.
 */
export function configValueText(value: SystemConfigValue | undefined): string {
  if (Array.isArray(value)) {
    return value.join(', ')
  }
  return configNumberText(value)
}

/** Number inputs keep the file text; other row kinds carry an empty draft. */
export function configDrafts<K extends string>(
  keys: readonly K[],
  values: Record<string, SystemConfigValue>
): Record<K, string> {
  const drafts = {} as Record<K, string>
  for (const key of keys) {
    drafts[key] = configValueText(values[key])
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

/**
 * Parse a comma-separated draft into the string list the backend expects:
 * every item trimmed, blanks dropped, duplicates removed (first wins, order
 * kept). A blank draft is `[]` — a real value meaning "no restriction".
 */
export function parseConfigList(raw: string): string[] {
  const items: string[] = []
  for (const part of raw.split(/[,\n]/)) {
    const item = part.trim()
    if (item !== '' && !items.includes(item)) {
      items.push(item)
    }
  }
  return items
}

/** True when both lists hold the same names in the same order. */
export function sameConfigList(
  left: readonly string[],
  right: readonly string[]
): boolean {
  return left.length === right.length && left.every((item, index) => item === right[index])
}

/** Numeric bounds for a row; both ends inclusive. */
export interface ConfigNumberBounds {
  min: number
  max: number
}

/** Local range check so an out-of-range number is never sent to the backend. */
export function configNumberInRange(value: number, bounds: ConfigNumberBounds): boolean {
  return value >= bounds.min && value <= bounds.max
}

export type NumberDraftCheck =
  | { ok: true; value: number }
  | { ok: false; reason: 'invalid' | 'range' }

/**
 * Decide whether a number draft may be written: `invalid` = not a number,
 * `range` = outside the row's inclusive bounds. Both stop the PUT.
 */
export function checkNumberDraft(raw: string, bounds?: ConfigNumberBounds): NumberDraftCheck {
  const value = parseConfigNumber(raw)
  if (value === null) {
    return { ok: false, reason: 'invalid' }
  }
  if (bounds !== undefined && !configNumberInRange(value, bounds)) {
    return { ok: false, reason: 'range' }
  }
  return { ok: true, value }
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
  onCommitList?: (key: K) => void
  onSelect: (key: K, value: string) => void
  onToggle: (key: K, next: boolean) => void
  onRetry: (key: K) => void
  onRetryLoad: () => void
}

/** Everything one row needs; exported so other pages can reuse a single row. */
export type ConfigRowFieldProps<K extends string> = Omit<
  ConfigPageViewProps<K>,
  'pane' | 'titleKey' | 'hintKey' | 'rows' | 'loadError' | 'onRetryLoad'
> & { row: ConfigRowSpec<K> }

/**
 * One `SettingsConfigRow` bound to one row spec: label + hint on the left, the
 * control on the right, the inline error (with retry) under it.
 */
export function ConfigRowField<K extends string>({
  row,
  loaded,
  values,
  drafts,
  saving,
  errors,
  onDraft,
  onCommitNumber,
  onCommitText,
  onCommitList,
  onSelect,
  onToggle,
  onRetry,
}: ConfigRowFieldProps<K>): JSX.Element {
  const { t } = useI18n()
  const label = t(row.labelKey)
  const disabled = !loaded || saving[row.key] === true
  const message = errors[row.key]
  const error: ReactNode =
    message === undefined ? undefined : (
      <>
        <span>{message}</span>
        <button
          type="button"
          className="ds-cfg-chat__retry"
          data-config-retry={row.key}
          onClick={() => onRetry(row.key)}
        >
          {t('common.retry')}
        </button>
      </>
    )

  const renderControl = (): JSX.Element => {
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

    if (row.kind === 'text' || row.kind === 'list') {
      return (
        <input
          id={row.inputId}
          className={row.kind === 'list' ? 'ds-cfg-input ds-cfg-input--mono' : 'ds-cfg-input'}
          type="text"
          maxLength={row.kind === 'text' ? row.maxLength : undefined}
          value={drafts[row.key]}
          disabled={disabled}
          aria-label={label}
          placeholder={row.placeholderKey === undefined ? undefined : t(row.placeholderKey)}
          data-config-text={row.kind === 'text' ? row.key : undefined}
          data-config-list={row.kind === 'list' ? row.key : undefined}
          onChange={(event) => onDraft(row.key, event.target.value)}
          onBlur={() => (row.kind === 'list' ? onCommitList?.(row.key) : onCommitText?.(row.key))}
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

  const needsInput =
    row.kind === 'number' || row.kind === 'text' || row.kind === 'list' || row.kind === 'select'
  return (
    <SettingsConfigRow
      name={row.key}
      htmlFor={needsInput ? row.inputId : undefined}
      label={label}
      hint={row.hintKey === undefined ? undefined : t(row.hintKey)}
      error={error}
    >
      {renderControl()}
    </SettingsConfigRow>
  )
}

/** Presentational page; no effects, so SSR tests can pin every state. */
export function ConfigPageView<K extends string>({
  pane,
  titleKey,
  hintKey,
  rows,
  loaded,
  loadError,
  ...rowProps
}: ConfigPageViewProps<K>): JSX.Element {
  const { t } = useI18n()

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
            <button
              type="button"
              className="ds-cfg-btn"
              data-config-retry-load
              onClick={rowProps.onRetryLoad}
            >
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
              : rows.map((row) => (
                  <ConfigRowField key={row.key} row={row} loaded={loaded} {...rowProps} />
                ))}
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
  onCommitList?: (key: K) => void
  onSelect: (key: K, value: string) => void
  onToggle: (key: K, next: boolean) => void
  onRetry: (key: K) => void
  onReload: () => void
}

/**
 * Container state: loads the real file, then writes one key per change.
 *
 * `bounds` enables a local range check for number rows: an out-of-range draft
 * is rejected inline with the real range and never reaches the backend.
 */
export function useConfigForm<K extends string>(
  keys: readonly K[],
  bounds?: Partial<Record<K, ConfigNumberBounds>>
): ConfigForm<K> {
  const { t } = useI18n()
  const [config, setConfig] = useState<SystemConfigRecord | null>(null)
  const [drafts, setDrafts] = useState<Record<K, string>>(() => configDrafts(keys, {}))
  const [saving, setSaving] = useState<Partial<Record<K, boolean>>>({})
  const [errors, setErrors] = useState<Partial<Record<K, string>>>({})
  const [loadError, setLoadError] = useState<UiError | null>(null)
  const retryValues = useRef<Partial<Record<K, SystemConfigValue>>>({})
  /** Kind of the last local validation failure, so retry re-runs the right parser. */
  const retryKind = useRef<Partial<Record<K, 'number' | 'text' | 'list'>>>({})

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
    const check = checkNumberDraft(drafts[key], bounds?.[key])
    if (!check.ok) {
      retryKind.current[key] = 'number'
      const range = bounds?.[key]
      setErrors((previous) => ({
        ...previous,
        [key]:
          check.reason === 'range' && range !== undefined
            ? t('settings.config.outOfRange', { min: range.min, max: range.max })
            : t('settings.config.invalidNumber'),
      }))
      return
    }
    const parsed = check.value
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

  const commitList = (key: K): void => {
    if (config === null || saving[key] === true) {
      return
    }
    const parsed = parseConfigList(drafts[key])
    const current = config.values[key]
    retryKind.current[key] = 'list'
    setDrafts((previous) => ({ ...previous, [key]: parsed.join(', ') }))
    // 缺失（null）与空数组语义相同：不为了「写一个空清单」去重排整个文件。
    if (!Array.isArray(current) && parsed.length === 0) {
      clearError(key)
      return
    }
    if (Array.isArray(current) && sameConfigList(current, parsed)) {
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
    if (retryKind.current[key] === 'list') {
      commitList(key)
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
    onCommitList: commitList,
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
