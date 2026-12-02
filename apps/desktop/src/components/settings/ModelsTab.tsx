/** 配置中心 · 模型与供应商（od-04）。 */

import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import {
  applyImport,
  fetchImportSources,
  fetchProviders,
  testProvider,
  updateProvider,
} from './settingsApi'
import type { ImportSource, ProviderRecord, ProviderTestResult } from './settingsApi'
import { providerTestBadge, summarizeImportSources } from './settingsModel'
import { ErrorBanner, SectionHead, Switch, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'

export interface ProviderCardProps {
  provider: ProviderRecord
  test: ProviderTestResult | null
  testing: boolean
  toggling: boolean
  onTest: () => void
  onToggle: (next: boolean) => void
}

export function ProviderCard({
  provider,
  test,
  testing,
  toggling,
  onTest,
  onToggle,
}: ProviderCardProps): JSX.Element {
  const t = useT()
  const badge = providerTestBadge(test)
  const statusKey = testing ? 'settings.provider.testing' : badge.statusKey
  return (
    <article className="ds-provider-card ds-cfg-provider" data-provider-id={provider.id}>
      <div className="ds-cfg-provider__id">
        <span className="ds-cfg-provider__name">{provider.name}</span>
        <span className="ds-cfg-chip ds-cfg-chip--mono">{provider.type}</span>
        <span className={`ds-cfg-status ds-cfg-status--${testing ? 'idle' : badge.tone}`}>
          {t(statusKey as never)}
          {badge.tone === 'ok' && !testing ? ` · ${badge.detail}` : ''}
          {badge.tone === 'fail' && !testing ? ` · ${badge.detail}` : ''}
        </span>
      </div>

      <div className="ds-cfg-provider__fields">
        <div className="ds-cfg-field">
          <span className="ds-cfg-field__k">Base URL</span>
          <span className="ds-cfg-field__v" title={provider.base_url}>
            {provider.base_url || '—'}
          </span>
        </div>
        <div className="ds-cfg-field">
          <span className="ds-cfg-field__k">{t('settings.provider.model')}</span>
          <span className="ds-cfg-field__v">{provider.default_model || '—'}</span>
        </div>
        <div className="ds-cfg-field">
          <span className="ds-cfg-field__k">{t('settings.provider.key')}</span>
          <span className={`ds-cfg-field__v ${provider.has_key ? 'is-ok' : 'is-muted'}`}>
            {provider.has_key ? t('settings.provider.keyConfigured') : t('settings.provider.keyMissing')}
          </span>
        </div>
        <div className="ds-cfg-provider__models">
          <span className="ds-cfg-field__k">{t('settings.provider.modelsCount', { count: provider.models.length })}</span>
          {provider.models.slice(0, 4).map((model) => (
            <span key={model} className="ds-cfg-chip ds-cfg-chip--mono">
              {model}
            </span>
          ))}
        </div>
      </div>

      <div className="ds-cfg-provider__acts">
        <button type="button" className="ds-cfg-btn" onClick={onTest} disabled={testing}>
          {testing ? t('settings.provider.testing') : t('settings.provider.test')}
        </button>
        <Switch
          checked={provider.enabled}
          disabled={toggling}
          label={t('settings.provider.enable')}
          onChange={onToggle}
        />
      </div>
    </article>
  )
}

export interface ImportPanelProps {
  sources: readonly ImportSource[]
  busy: string | null
  notice: string | null
  error: UiError | null
  onRefresh: () => void
  onApply: (sourceId: string, itemIds: string[]) => void
}

export function ImportPanel({
  sources,
  busy,
  notice,
  error,
  onRefresh,
  onApply,
}: ImportPanelProps): JSX.Element {
  const t = useT()
  const [pendingId, setPendingId] = useState<string | null>(null)
  const summary = summarizeImportSources(sources)
  const pending = sources.find((source) => source.id === pendingId) ?? null

  return (
    <section className="ds-cfg-sec ds-cfg-sec--import" aria-label={t('settings.import.title')}>
      <SectionHead
        eyebrow={t('settings.import.eyebrow')}
        title={t('settings.import.title')}
        count={t('settings.import.detected', { count: summary.detected })}
        hint={t('settings.import.readOnly')}
        actions={
          <button type="button" className="ds-cfg-btn" onClick={onRefresh} disabled={busy !== null}>
            {t('settings.refresh')}
          </button>
        }
      />
      <ErrorBanner error={error} />
      {notice !== null ? <p className="ds-cfg-notice">{notice}</p> : null}

      {pending === null ? (
        <div className="ds-cfg-import-list">
          {sources.map((source) => (
            <div key={source.id} className={`ds-cfg-import-row${source.detected ? '' : ' is-missing'}`}>
              <span className="ds-cfg-import-row__name">{source.label}</span>
              <span className="ds-cfg-import-row__state">
                {source.detected ? t('settings.import.items', { count: source.count }) : t('settings.import.notDetected')}
              </span>
              <span className="ds-cfg-import-row__path" title={source.paths[0] ?? ''}>
                {source.paths[0] ?? '—'}
              </span>
              <button
                type="button"
                className="ds-cfg-btn ds-cfg-btn--primary"
                disabled={!source.detected || source.count === 0 || busy !== null}
                onClick={() => setPendingId(source.id)}
              >
                {t('settings.import.preview')}
              </button>
            </div>
          ))}
          {sources.length === 0 ? <p className="ds-cfg-empty">{t('settings.import.none')}</p> : null}
        </div>
      ) : (
        <div className="ds-cfg-import-confirm">
          <div className="ds-cfg-import-confirm__head">
            <strong>{t('settings.import.confirmTitle', { count: pending.count })}</strong>
            <span>{t('settings.import.confirmHint')}</span>
          </div>
          <ul className="ds-cfg-import-items">
            {pending.items.map((item) => (
              <li key={item.id}>
                <span className="ds-cfg-chip ds-cfg-chip--mono">{item.id}</span>
                <span>{item.command} {item.args.join(' ')}</span>
              </li>
            ))}
          </ul>
          <div className="ds-cfg-import-confirm__acts">
            <button type="button" className="ds-cfg-btn" onClick={() => setPendingId(null)}>
              {t('common.cancel')}
            </button>
            <button
              type="button"
              className="ds-cfg-btn ds-cfg-btn--primary"
              disabled={busy !== null}
              onClick={() => onApply(pending.id, pending.items.map((item) => item.id))}
            >
              {busy === pending.id ? t('settings.import.importing') : t('settings.import.confirm')}
            </button>
          </div>
        </div>
      )}
    </section>
  )
}

export default function ModelsTab(): JSX.Element {
  const t = useT()
  const [providers, setProviders] = useState<ProviderRecord[] | null>(null)
  const [tests, setTests] = useState<Record<string, ProviderTestResult | null>>({})
  const [testingId, setTestingId] = useState<string | null>(null)
  const [togglingId, setTogglingId] = useState<string | null>(null)
  const [error, setError] = useState<UiError | null>(null)
  const [sources, setSources] = useState<ImportSource[]>([])
  const [importError, setImportError] = useState<UiError | null>(null)
  const [importBusy, setImportBusy] = useState<string | null>(null)
  const [importNotice, setImportNotice] = useState<string | null>(null)

  const loadProviders = useCallback(async (): Promise<void> => {
    setError(null)
    try {
      setProviders(await fetchProviders())
    } catch (caught) {
      setProviders([])
      setError(toUiError(caught))
    }
  }, [])

  const loadSources = useCallback(async (): Promise<void> => {
    setImportError(null)
    try {
      setSources(await fetchImportSources())
    } catch (caught) {
      setImportError(toUiError(caught))
    }
  }, [])

  useEffect(() => {
    void loadProviders()
    void loadSources()
  }, [loadProviders, loadSources])

  const handleTest = async (provider: ProviderRecord): Promise<void> => {
    setTestingId(provider.id)
    try {
      const result = await testProvider(provider.id)
      setTests((current) => ({ ...current, [provider.id]: result }))
    } catch (caught) {
      const ui = toUiError(caught)
      setTests((current) => ({
        ...current,
        [provider.id]: {
          ok: false,
          provider_id: provider.id,
          model: provider.default_model,
          latency_ms: 0,
          status_code: ui.status || null,
          error_code: ui.code,
          message: ui.message,
        },
      }))
    } finally {
      setTestingId(null)
    }
  }

  const handleToggle = async (provider: ProviderRecord, next: boolean): Promise<void> => {
    setTogglingId(provider.id)
    try {
      const updated = await updateProvider(provider, next)
      setProviders((current) =>
        current === null ? current : current.map((item) => (item.id === updated.id ? updated : item))
      )
    } catch (caught) {
      setError(toUiError(caught))
    } finally {
      setTogglingId(null)
    }
  }

  const handleImport = async (sourceId: string, itemIds: string[]): Promise<void> => {
    setImportBusy(sourceId)
    setImportError(null)
    try {
      const count = await applyImport(sourceId, itemIds)
      setImportNotice(t('settings.import.imported', { count }))
      await loadSources()
    } catch (caught) {
      setImportNotice(null)
      setImportError(toUiError(caught))
    } finally {
      setImportBusy(null)
    }
  }

  const list = providers ?? []
  return (
    <div className="ds-cfg-page ds-cfg-page--models">
      <section className="ds-cfg-sec ds-cfg-sec--grow" aria-label={t('settings.provider.title')}>
        <SectionHead
          eyebrow={t('settings.provider.eyebrow')}
          title={t('settings.provider.title')}
          count={String(list.length)}
          hint={t('settings.provider.hint')}
          actions={
            <button type="button" className="ds-cfg-btn" onClick={() => void loadProviders()}>
              {t('settings.refresh')}
            </button>
          }
        />
        <ErrorBanner error={error} />
        <div className="ds-cfg-provider-list ds-cfg-scroll">
          {providers === null ? <p className="ds-cfg-empty">{t('common.loading')}</p> : null}
          {providers !== null && list.length === 0 ? (
            <p className="ds-cfg-empty">{t('settings.provider.none')}</p>
          ) : null}
          {list.map((provider) => (
            <ProviderCard
              key={provider.id}
              provider={provider}
              test={tests[provider.id] ?? null}
              testing={testingId === provider.id}
              toggling={togglingId === provider.id}
              onTest={() => void handleTest(provider)}
              onToggle={(next) => void handleToggle(provider, next)}
            />
          ))}
        </div>

        {list.length > 0 ? (
          <div className="ds-cfg-diag">
            <div className="ds-cfg-diag__head">
              <span className="ds-cfg-eyebrow">{t('settings.provider.diag')}</span>
              <span className="ds-cfg-hint">{t('settings.provider.diagHint')}</span>
            </div>
            <div className="ds-cfg-diag__grid">
              {list.map((provider) => {
                const badge = providerTestBadge(tests[provider.id] ?? null)
                return (
                  <div key={provider.id} className={`ds-cfg-diag__card is-${badge.tone}`}>
                    <span className="ds-cfg-diag__name">{provider.name}</span>
                    <span className={`ds-cfg-status ds-cfg-status--${badge.tone}`}>
                      {t(badge.statusKey as never)}
                      {badge.detail !== '' ? ` · ${badge.detail}` : ''}
                    </span>
                    <span className="ds-cfg-diag__meta">
                      {tests[provider.id] === null || tests[provider.id] === undefined
                        ? t('settings.provider.diagNever')
                        : `${provider.base_url} · ${provider.default_model}`}
                    </span>
                  </div>
                )
              })}
            </div>
          </div>
        ) : null}
      </section>

      <ImportPanel
        sources={sources}
        busy={importBusy}
        notice={importNotice}
        error={importError}
        onRefresh={() => void loadSources()}
        onApply={(sourceId, itemIds) => void handleImport(sourceId, itemIds)}
      />
    </div>
  )
}
