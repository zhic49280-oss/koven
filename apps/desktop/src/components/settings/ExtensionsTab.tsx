/** 配置中心 · 精选扩展（od-05 MCP 目录）。 */

import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import { fetchCatalog, installCatalogEntry } from './settingsApi'
import type { McpCatalogEntry } from './settingsApi'
import { initialInstallState, installReducer } from './settingsModel'
import type { InstallState } from './settingsModel'
import { ErrorBanner, SectionHead, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'

/** 产品要求的 4 个精选条目；目录里被移除时其余卡片照常展示。 */
export const CURATED_EXTENSION_IDS = [
  'playwright',
  'windows-computer-use',
  'python-mcp',
  'web-search',
] as const

const AUTHORIZED_ROLES: Record<string, string[]> = {
  playwright: ['frontend', 'verifier'],
  'windows-computer-use': ['frontend', 'verifier'],
  'python-mcp': ['backend', 'security'],
  'web-search': ['researcher', 'docs'],
}

/** 随包分发的 Python server 不下载外部包，界面标「已内置」。 */
export function isBuiltinExtension(entry: McpCatalogEntry): boolean {
  return entry.category === 'builtin' || entry.requires === 'python'
}

export function curateExtensions(catalog: readonly McpCatalogEntry[]): McpCatalogEntry[] {
  const picked: McpCatalogEntry[] = []
  for (const id of CURATED_EXTENSION_IDS) {
    const entry = catalog.find((item) => item.id === id)
    if (entry !== undefined) {
      picked.push(entry)
    }
  }
  for (const entry of catalog) {
    if (picked.length >= 4) {
      break
    }
    if (!picked.some((item) => item.id === entry.id)) {
      picked.push(entry)
    }
  }
  return picked
}

export interface ExtensionCardProps {
  entry: McpCatalogEntry
  installed: boolean
  installing: boolean
  confirming: boolean
  error: UiError | null
  onInstall: () => void
}

export function ExtensionCard({
  entry,
  installed,
  installing,
  confirming,
  error,
  onInstall,
}: ExtensionCardProps): JSX.Element {
  const t = useT()
  const runtimeOk = entry.runtime_available
  return (
    <article className={`ds-ext-card${installed ? ' is-installed' : ''}`} data-extension-id={entry.id}>
      <div className="ds-ext-card__head">
        <strong>{entry.name}</strong>
        <span className={`ds-cfg-tag is-risk-${entry.risk_level}`}>
          {t(`settings.ext.risk.${entry.risk_level}` as never)}
        </span>
        {isBuiltinExtension(entry) ? (
          <span className="ds-cfg-chip">{t('settings.ext.builtin')}</span>
        ) : null}
        <span className="ds-cfg-chip ds-cfg-chip--mono">{entry.requires}</span>
      </div>
      <p className="ds-ext-card__desc">{entry.description}</p>
      <div className="ds-ext-card__roles">
        <span className="ds-ext-card__label">{t('settings.ext.authorized')}</span>
        {(AUTHORIZED_ROLES[entry.id] ?? []).map((role) => (
          <span key={role} className="ds-cfg-chip">
            {t(`roles.${role}` as never)}
          </span>
        ))}
      </div>
      <div className="ds-ext-card__meta" title={`${entry.command} ${entry.args.join(' ')}`}>
        <span>{entry.command} {entry.args.join(' ')}</span>
        {entry.runtime.path !== '' ? (
          <span className="ds-ext-card__path" title={entry.runtime.path}>
            {entry.runtime.path.split(/[\/]/).pop()}
          </span>
        ) : null}
      </div>
      <div className="ds-ext-card__status">
        <span className={`ds-cfg-dot ${installed ? 'is-ok' : runtimeOk ? 'is-live' : 'is-blocked'}`} aria-hidden="true" />
        {installed
          ? t('settings.ext.installed')
          : runtimeOk
            ? t('settings.ext.ready')
            : `${t('settings.ext.runtimeMissing')} · ${entry.requires}`}
      </div>
      {error !== null ? <ErrorBanner error={error} /> : null}
      <div className="ds-ext-card__acts">
        {entry.requires_confirm && !installed ? (
          <span className="ds-cfg-hint">{t('settings.ext.highRisk')}</span>
        ) : null}
        <button
          type="button"
          className={`ds-cfg-btn ${installed ? '' : 'ds-cfg-btn--primary'}`}
          disabled={installed || installing}
          onClick={onInstall}
        >
          {installed
            ? t('settings.ext.installedShort')
            : installing
              ? t('settings.ext.installing')
              : confirming
                ? t('settings.ext.confirmInstall')
                : t('settings.ext.install')}
        </button>
      </div>
    </article>
  )
}

export default function ExtensionsTab(): JSX.Element {
  const t = useT()
  const [catalog, setCatalog] = useState<McpCatalogEntry[] | null>(null)
  const [installState, setInstallState] = useState<InstallState>({ installed: [], errors: {}, lastInstalled: null })
  const [installingId, setInstallingId] = useState<string | null>(null)
  const [confirmingId, setConfirmingId] = useState<string | null>(null)
  const [errors, setErrors] = useState<Record<string, UiError | null>>({})
  const [loadError, setLoadError] = useState<UiError | null>(null)

  const load = useCallback(async (): Promise<void> => {
    setLoadError(null)
    try {
      const payload = await fetchCatalog()
      setCatalog(payload.catalog)
      setInstallState(initialInstallState(payload.catalog))
    } catch (caught) {
      setCatalog([])
      setLoadError(toUiError(caught))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const handleInstall = async (entry: McpCatalogEntry): Promise<void> => {
    if (entry.requires_confirm && confirmingId !== entry.id) {
      setConfirmingId(entry.id)
      return
    }
    setInstallingId(entry.id)
    setErrors((current) => ({ ...current, [entry.id]: null }))
    try {
      await installCatalogEntry(entry.id, entry.requires_confirm)
      setInstallState((current) => installReducer(current, { type: 'installed', id: entry.id }))
      setConfirmingId(null)
    } catch (caught) {
      const ui = toUiError(caught)
      setErrors((current) => ({ ...current, [entry.id]: ui }))
      setInstallState((current) =>
        installReducer(current, { type: 'failed', id: entry.id, code: ui.code })
      )
    } finally {
      setInstallingId(null)
    }
  }

  const entries = catalog === null ? [] : curateExtensions(catalog)
  return (
    <div className="ds-cfg-page ds-cfg-page--extensions">
      <section className="ds-cfg-sec ds-cfg-sec--grow" aria-label={t('settings.ext.title')}>
        <SectionHead
          eyebrow={t('settings.ext.eyebrow')}
          title={t('settings.ext.title')}
          count={t('settings.ext.count', { count: entries.length })}
          hint={t('settings.ext.hint')}
          actions={
            <button type="button" className="ds-cfg-btn" onClick={() => void load()}>
              {t('settings.refresh')}
            </button>
          }
        />
        <ErrorBanner error={loadError} />
        {catalog === null ? <p className="ds-cfg-empty">{t('common.loading')}</p> : null}
        <div className="ds-ext-grid">
          {entries.map((entry) => (
            <ExtensionCard
              key={entry.id}
              entry={entry}
              installed={installState.installed.includes(entry.id)}
              installing={installingId === entry.id}
              confirming={confirmingId === entry.id}
              error={errors[entry.id] ?? null}
              onInstall={() => void handleInstall(entry)}
            />
          ))}
          {catalog !== null && entries.length === 0 ? (
            <p className="ds-cfg-empty">{t('settings.ext.none')}</p>
          ) : null}
        </div>
        <p className="ds-cfg-sec__foot">{t('settings.ext.foot')}</p>
      </section>
    </div>
  )
}
