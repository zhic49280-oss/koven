/**
 * Settings -> General -> runtime config (config.yaml).
 *
 * The backend is the only source of truth: we render exactly the keys listed in
 * `writable_keys`, show the value read from the file (missing = "Not set", never
 * a code default), and save one key per PUT. Rejected values are surfaced with
 * the backend's `field` + message instead of being swallowed.
 */

import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'

import { ApiError } from '@/api/client'
import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { ErrorBanner, SectionHead, Switch, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'
import { fetchSystemConfig, openSystemDir, putSystemConfig } from './settingsApi'
import type { SystemConfigRecord, SystemConfigValue } from './settingsApi'

export type ConfigFieldKind = 'str' | 'int' | 'bool' | 'enum'

export interface ConfigFieldSpec {
  /** Dot path exactly as the backend whitelist spells it. */
  key: string
  kind: ConfigFieldKind
  labelKey: MessageKey
  /** Allowed values for `enum` fields (mirrors the backend whitelist). */
  options?: readonly string[]
  /** Optional display copy per enum option; missing entries show the raw value. */
  optionKeys?: Record<string, MessageKey>
}

/**
 * Local metadata for the whitelist. Only keys the backend actually returns in
 * `writable_keys` are rendered; this table just decides the label/input shape.
 */
export const CONFIG_FIELDS: readonly ConfigFieldSpec[] = [
  { key: 'model.provider', kind: 'str', labelKey: 'settings.configFile.field.modelProvider' },
  { key: 'model.model', kind: 'str', labelKey: 'settings.configFile.field.modelModel' },
  {
    key: 'model.reasoning_effort',
    kind: 'enum',
    labelKey: 'settings.configFile.field.reasoningEffort',
    options: ['low', 'medium', 'high'],
    optionKeys: {
      low: 'composer.reasoning.low',
      medium: 'composer.reasoning.medium',
      high: 'composer.reasoning.high',
    },
  },
  { key: 'agent.max_turns', kind: 'int', labelKey: 'settings.configFile.field.maxTurns' },
  { key: 'agent.allow_writes', kind: 'bool', labelKey: 'settings.configFile.field.allowWrites' },
  {
    key: 'web.search.primary',
    kind: 'enum',
    labelKey: 'settings.configFile.field.searchPrimary',
    options: ['firecrawl', 'tavily', 'brave', 'exa', 'builtin', 'browser'],
    optionKeys: {
      builtin: 'settings.configFile.search.builtin',
      browser: 'settings.configFile.search.browser',
    },
  },
  { key: 'gateway.host', kind: 'str', labelKey: 'settings.configFile.field.gatewayHost' },
  { key: 'gateway.port', kind: 'int', labelKey: 'settings.configFile.field.gatewayPort' },
]

export function configFieldSpec(key: string): ConfigFieldSpec | undefined {
  return CONFIG_FIELDS.find((field) => field.key === key)
}

/**
 * Render order: known whitelist keys in the table's semantic order, then any
 * extra key the backend writes but this build does not know (as plain text).
 */
export function configRenderKeys(config: SystemConfigRecord): string[] {
  const writable = new Set(config.writable_keys)
  const keys = CONFIG_FIELDS.filter((field) => writable.has(field.key)).map((field) => field.key)
  const known = new Set(keys)
  for (const key of config.writable_keys) {
    if (!known.has(key)) {
      keys.push(key)
    }
  }
  return keys
}

/** Draft value: strings for text/int/enum inputs, booleans for switches. */
export type ConfigDraftValue = string | boolean | null
export type ConfigDrafts = Record<string, ConfigDraftValue>

export interface ConfigChange {
  key: string
  value: SystemConfigValue
}

export interface ConfigSaveFailure {
  key: string
  /** Dot path reported by the backend (`detail.field`), falling back to `key`. */
  field: string
  message: string
  status: number
}

/** Server values -> editable drafts. `null` stays empty so "Not set" is honest. */
export function configDrafts(config: SystemConfigRecord): ConfigDrafts {
  const drafts: ConfigDrafts = {}
  for (const key of config.writable_keys) {
    const value = config.values[key] ?? null
    const spec = configFieldSpec(key)
    if (spec?.kind === 'bool') {
      drafts[key] = value === null ? null : value === true
    } else {
      drafts[key] = value === null ? '' : String(value)
    }
  }
  return drafts
}

function draftPayload(key: string, draft: ConfigDraftValue): SystemConfigValue {
  const spec = configFieldSpec(key)
  if (spec?.kind === 'bool') {
    return draft === true
  }
  const text = typeof draft === 'string' ? draft : ''
  if (spec?.kind === 'int') {
    const trimmed = text.trim()
    // Only convert real integers; anything else is sent as-is so the backend
    // rejects it with a 422 that names the field (no guessing client-side).
    return /^-?\d+$/.test(trimmed) ? Number(trimmed) : text
  }
  return text
}

/** A draft is dirty when it differs from the file value; `null` means untouched. */
export function isConfigDraftDirty(
  config: SystemConfigRecord,
  key: string,
  draft: ConfigDraftValue
): boolean {
  const server = config.values[key] ?? null
  const spec = configFieldSpec(key)
  if (spec?.kind === 'bool') {
    return draft !== null && draft !== (server === true)
  }
  if (spec?.kind === 'enum') {
    // Enum inputs cannot clear a value: an empty draft means "no change".
    if (typeof draft !== 'string' || draft === '') {
      return false
    }
    return draft !== String(server ?? '')
  }
  return (typeof draft === 'string' ? draft : '') !== String(server ?? '')
}

/** Changed writable keys only, in the backend's key order. */
export function collectConfigChanges(
  config: SystemConfigRecord,
  drafts: ConfigDrafts
): ConfigChange[] {
  const changes: ConfigChange[] = []
  for (const key of config.writable_keys) {
    if (!Object.prototype.hasOwnProperty.call(drafts, key)) {
      continue
    }
    const draft = drafts[key]
    if (!isConfigDraftDirty(config, key, draft)) {
      continue
    }
    changes.push({ key, value: draftPayload(key, draft) })
  }
  return changes
}

/** Turn any write error into a stable, displayable failure (422 field included). */
export function toConfigSaveFailure(key: string, error: unknown): ConfigSaveFailure {
  if (error instanceof ApiError) {
    const reported = error.details.field
    return {
      key,
      field: typeof reported === 'string' && reported !== '' ? reported : key,
      message: error.message,
      status: error.status,
    }
  }
  if (error instanceof Error) {
    return { key, field: key, message: error.message, status: 0 }
  }
  return { key, field: key, message: String(error), status: 0 }
}

export interface ConfigSaveDeps {
  /** One key per request; must reject with `ApiError` on failure. */
  put: (key: string, value: SystemConfigValue) => Promise<unknown>
  /** Re-read the file after writing so the UI shows what actually landed. */
  reload: () => Promise<SystemConfigRecord>
}

export interface ConfigSaveOutcome {
  changes: ConfigChange[]
  failures: ConfigSaveFailure[]
  /** Fresh server snapshot; `null` when the re-read failed. */
  refreshed: SystemConfigRecord | null
  reloadError: unknown | null
}

/**
 * Save changed keys sequentially, then re-read. Failures are collected instead
 * of aborting the remaining keys, and the re-read always runs so a partial save
 * is visible as-is.
 */
export async function saveConfigDrafts(
  config: SystemConfigRecord,
  drafts: ConfigDrafts,
  deps: ConfigSaveDeps
): Promise<ConfigSaveOutcome> {
  const changes = collectConfigChanges(config, drafts)
  const failures: ConfigSaveFailure[] = []
  for (const change of changes) {
    try {
      await deps.put(change.key, change.value)
    } catch (exc) {
      failures.push(toConfigSaveFailure(change.key, exc))
    }
  }
  let refreshed: SystemConfigRecord | null = null
  let reloadError: unknown = null
  try {
    refreshed = await deps.reload()
  } catch (exc) {
    reloadError = exc
  }
  return { changes, failures, refreshed, reloadError }
}

export type ConfigNotice = 'saved' | 'no-changes' | null

export interface ConfigFilesViewProps {
  config: SystemConfigRecord
  drafts: ConfigDrafts
  saving: boolean
  notice: ConfigNotice
  failures: readonly ConfigSaveFailure[]
  loadError: UiError | null
  opening: boolean
  openError: UiError | null
  onDraft: (key: string, draft: ConfigDraftValue) => void
  onSave: () => void
  onRetry: () => void
  onOpenDir: () => void
}

const CARD_FLEX = { flex: 'none' } as const

function fieldLabel(spec: ConfigFieldSpec | undefined, key: string, t: (key: MessageKey) => string): string {
  return spec === undefined ? key : t(spec.labelKey)
}

function optionLabel(spec: ConfigFieldSpec, option: string, t: (key: MessageKey) => string): string {
  const key = spec.optionKeys?.[option]
  return key === undefined ? option : t(key)
}

function FieldInput({
  spec,
  keyName,
  draft,
  saving,
  label,
  onDraft,
}: {
  spec: ConfigFieldSpec | undefined
  keyName: string
  draft: ConfigDraftValue
  saving: boolean
  label: string
  onDraft: (key: string, draft: ConfigDraftValue) => void
}): JSX.Element {
  const { t } = useI18n()
  if (spec?.kind === 'bool') {
    return (
      <span data-config-input={keyName}>
        <Switch
          checked={draft === true}
          disabled={saving}
          label={label}
          onChange={(next) => onDraft(keyName, next)}
        />
      </span>
    )
  }
  if (spec?.kind === 'enum' && spec.options !== undefined) {
    const current = typeof draft === 'string' ? draft : ''
    return (
      <select
        className="ds-cfg-select"
        aria-label={label}
        data-config-input={keyName}
        value={current}
        disabled={saving}
        onChange={(event) => onDraft(keyName, event.target.value)}
      >
        {current === '' ? <option value="">{t('settings.configFile.unset')}</option> : null}
        {spec.options.map((option) => (
          <option key={option} value={option}>
            {optionLabel(spec, option, t)}
          </option>
        ))}
      </select>
    )
  }
  return (
    <input
      className="ds-cfg-input"
      aria-label={label}
      data-config-input={keyName}
      type={spec?.kind === 'int' ? 'number' : 'text'}
      step={spec?.kind === 'int' ? 1 : undefined}
      value={typeof draft === 'string' ? draft : ''}
      placeholder={t('settings.configFile.unset')}
      disabled={saving}
      onChange={(event) => onDraft(keyName, event.target.value)}
    />
  )
}

/** Presentational card: no fetching, so tests can render any backend snapshot. */
export function ConfigFilesView({
  config,
  drafts,
  saving,
  notice,
  failures,
  loadError,
  opening,
  openError,
  onDraft,
  onSave,
  onRetry,
  onOpenDir,
}: ConfigFilesViewProps): JSX.Element {
  const { t } = useI18n()
  const keys = configRenderKeys(config)

  return (
    <section className="ds-cfg-sec" style={CARD_FLEX} data-settings-config>
      <SectionHead
        eyebrow={t('settings.configFile.eyebrow')}
        title={t('settings.configFile.title')}
        hint={t('settings.configFile.hint')}
        actions={
          <>
            <button
              type="button"
              className="ds-cfg-btn"
              data-config-open-dir
              disabled={opening}
              onClick={onOpenDir}
            >
              {opening ? t('settings.configFile.opening') : t('settings.configFile.openDir')}
            </button>
            <button
              type="button"
              className="ds-cfg-btn"
              data-config-save
              disabled={saving || keys.length === 0}
              onClick={onSave}
            >
              {saving ? t('settings.configFile.saving') : t('settings.configFile.save')}
            </button>
          </>
        }
      />
      {config.config_file !== '' ? (
        <p className="ds-cfg-hint" data-config-file>
          <code className="ds-cfg-table__url" title={config.config_file}>
            {config.config_file}
          </code>
        </p>
      ) : null}
      {!config.exists ? (
        <p className="ds-cfg-hint" data-config-missing>
          {t('settings.configFile.missing')}
        </p>
      ) : null}
      <ErrorBanner error={loadError} />
      <ErrorBanner error={openError} />
      {loadError !== null ? (
        <button type="button" className="ds-cfg-btn" data-config-retry onClick={onRetry}>
          {t('common.retry')}
        </button>
      ) : null}
      {failures.map((failure) => (
        <div
          className="ds-cfg-error"
          role="alert"
          key={failure.key}
          data-config-error={failure.field}
        >
          <span className="ds-cfg-error__code">{failure.field}</span>
          <span className="ds-cfg-error__text">{failure.message}</span>
          {failure.status > 0 ? (
            <span className="ds-cfg-error__status">HTTP {failure.status}</span>
          ) : null}
        </div>
      ))}
      {notice === 'saved' ? (
        <p className="ds-cfg-notice" data-config-saved>
          {t('settings.configFile.saved')} · {t('settings.configFile.savedHint')}
        </p>
      ) : null}
      {notice === 'no-changes' ? (
        <p className="ds-cfg-hint" data-config-nochanges>
          {t('settings.configFile.noChanges')}
        </p>
      ) : null}
      {keys.length === 0 ? (
        <p className="ds-cfg-empty">{t('settings.configFile.empty')}</p>
      ) : (
        keys.map((key) => {
          const spec = configFieldSpec(key)
          const label = fieldLabel(spec, key, t)
          const value = config.values[key] ?? null
          const draft = drafts[key] ?? (spec?.kind === 'bool' ? null : '')
          return (
            <div className="ds-cfg-row" key={key} data-config-row={key}>
              <div>
                <p className="ds-cfg-row__label">{label}</p>
                <code className="ds-cfg-mono">{key}</code>
              </div>
              <div>
                <p className="ds-cfg-hint">{t('settings.configFile.fileValue')}</p>
                {value === null ? (
                  <span className="ds-cfg-hint" data-config-unset={key}>
                    {t('settings.configFile.unset')}
                  </span>
                ) : (
                  <code className="ds-cfg-mono" data-config-value={key}>
                    {String(value)}
                  </code>
                )}
                <FieldInput
                  spec={spec}
                  keyName={key}
                  draft={draft}
                  saving={saving}
                  label={label}
                  onDraft={onDraft}
                />
              </div>
            </div>
          )
        })
      )}
      {config.limits.length > 0 ? (
        <p className="ds-cfg-sec__foot" data-config-limits>
          {config.limits.join(' · ')}
        </p>
      ) : null}
    </section>
  )
}

/** Container: loads on mount, saves changed keys one by one, then re-reads. */
export function ConfigFilesCard(): JSX.Element {
  const { t } = useI18n()
  const [config, setConfig] = useState<SystemConfigRecord | null>(null)
  const [drafts, setDrafts] = useState<ConfigDrafts>({})
  const [loadError, setLoadError] = useState<UiError | null>(null)
  const [saving, setSaving] = useState(false)
  const [notice, setNotice] = useState<ConfigNotice>(null)
  const [failures, setFailures] = useState<ConfigSaveFailure[]>([])
  const [opening, setOpening] = useState(false)
  const [openError, setOpenError] = useState<UiError | null>(null)

  const load = useCallback(async (signal?: AbortSignal): Promise<void> => {
    setLoadError(null)
    try {
      const next = await fetchSystemConfig(signal)
      setConfig(next)
      setDrafts(configDrafts(next))
    } catch (exc) {
      if (signal?.aborted === true) {
        return
      }
      setLoadError(toUiError(exc))
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  function onDraft(key: string, draft: ConfigDraftValue): void {
    setNotice(null)
    setDrafts((previous) => ({ ...previous, [key]: draft }))
  }

  async function onSave(): Promise<void> {
    if (config === null || saving) {
      return
    }
    const changes = collectConfigChanges(config, drafts)
    if (changes.length === 0) {
      setFailures([])
      setNotice('no-changes')
      return
    }

    setSaving(true)
    setNotice(null)
    setFailures([])
    setLoadError(null)

    const outcome = await saveConfigDrafts(config, drafts, {
      put: (key, value) => putSystemConfig(key, value),
      reload: () => fetchSystemConfig(),
    })

    if (outcome.refreshed !== null) {
      setConfig(outcome.refreshed)
      const fresh = configDrafts(outcome.refreshed)
      // Keep the user's draft for rejected keys so they can correct it.
      for (const failure of outcome.failures) {
        if (Object.prototype.hasOwnProperty.call(drafts, failure.key)) {
          fresh[failure.key] = drafts[failure.key]
        }
      }
      setDrafts(fresh)
    }
    if (outcome.reloadError !== null) {
      setLoadError(toUiError(outcome.reloadError))
    }

    setSaving(false)
    if (outcome.failures.length === 0 && outcome.refreshed !== null) {
      setNotice('saved')
    } else {
      setFailures(outcome.failures)
    }
  }

  async function onOpenDir(): Promise<void> {
    setOpening(true)
    setOpenError(null)
    try {
      await openSystemDir('config')
    } catch (exc) {
      setOpenError(toUiError(exc))
    } finally {
      setOpening(false)
    }
  }

  if (config === null) {
    return (
      <section className="ds-cfg-sec" style={CARD_FLEX} data-settings-config>
        <SectionHead
          eyebrow={t('settings.configFile.eyebrow')}
          title={t('settings.configFile.title')}
          hint={t('settings.configFile.hint')}
        />
        <ErrorBanner error={loadError} />
        {loadError !== null ? (
          <button type="button" className="ds-cfg-btn" data-config-retry onClick={() => void load()}>
            {t('common.retry')}
          </button>
        ) : (
          <p className="ds-cfg-empty">{t('settings.configFile.loading')}</p>
        )}
      </section>
    )
  }

  return (
    <ConfigFilesView
      config={config}
      drafts={drafts}
      saving={saving}
      notice={notice}
      failures={failures}
      loadError={loadError}
      opening={opening}
      openError={openError}
      onDraft={onDraft}
      onSave={() => void onSave()}
      onRetry={() => void load()}
      onOpenDir={() => void onOpenDir()}
    />
  )
}
