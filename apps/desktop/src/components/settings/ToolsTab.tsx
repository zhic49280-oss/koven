/** 配置中心 · 工具与密钥（od-09）。 */

import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import { fetchSecretCatalog, fetchSecrets, saveSecret, testSecret } from './settingsApi'
import type { SecretCatalogItem, SecretStatusItem } from './settingsApi'
import { ErrorBanner, SectionHead, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'

const GROUPS = [
  { id: 'search', titleKey: 'settings.tools.group.search' as const },
  { id: 'code', titleKey: 'settings.tools.group.code' as const },
  { id: 'media', titleKey: 'settings.tools.group.media' as const },
  { id: 'other', titleKey: 'settings.tools.group.other' as const },
]

export function ToolsTab(): JSX.Element {
  const t = useT()
  const [catalog, setCatalog] = useState<SecretCatalogItem[]>([])
  const [status, setStatus] = useState<Record<string, SecretStatusItem>>({})
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState('')
  const [probe, setProbe] = useState<Record<string, string>>({})
  const [error, setError] = useState<UiError | null>(null)

  const load = useCallback(async () => {
    try {
      const [items, states] = await Promise.all([fetchSecretCatalog(), fetchSecrets()])
      setCatalog(items.filter((item) => item.category !== 'model'))
      setStatus(Object.fromEntries(states.map((item) => [item.id, item])))
      setError(null)
    } catch (exc) {
      setError(toUiError(exc))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  async function onSave(id: string): Promise<void> {
    const value = (drafts[id] ?? '').trim()
    if (!value) return
    setBusy(id)
    try {
      await saveSecret(id, value)
      setDrafts((prev) => ({ ...prev, [id]: '' }))
      await load()
    } catch (exc) {
      setError(toUiError(exc))
    } finally {
      setBusy('')
    }
  }

  async function onTest(id: string): Promise<void> {
    setBusy(id)
    try {
      const result = await testSecret(id)
      const label = result.ok
        ? `${result.latency_ms ?? 0}ms`
        : (result.message || t('settings.tools.test.failed'))
      setProbe((prev) => ({ ...prev, [id]: label }))
    } catch (exc) {
      setError(toUiError(exc))
    } finally {
      setBusy('')
    }
  }

  function renderRow(item: SecretCatalogItem): JSX.Element {
    const state = status[item.id]
    const configured = Boolean(state?.configured)
    const evidence = probe[item.id] ?? (configured ? (state?.masked ?? '') : '')
    return (
      <article className="ds-cfg-table__row" role="row" data-tool-row data-tool-state={configured ? 'configured' : 'empty'}>
        <div className="ds-cfg-table__id" role="cell">
          <span className="ds-cfg-table__name">{item.name}</span>
          <span className="ds-cfg-chip">{item.note || item.category}</span>
        </div>
        <span className="ds-cfg-table__url" role="cell" title={item.test_kind}>
          {item.test_kind}
        </span>
        <div className="ds-cfg-table__key" role="cell">
          <input
            className="ds-cfg-input"
            type="password"
            value={drafts[item.id] ?? ''}
            placeholder={configured ? '••••••••' : t('settings.tools.key.placeholder')}
            onChange={(event) => setDrafts((prev) => ({ ...prev, [item.id]: event.target.value }))}
          />
        </div>
        <div className="ds-cfg-table__status" role="cell">
          <span className="ds-cfg-dot" data-state={configured ? 'ok' : 'idle'} />
          <span>{configured ? t('settings.tools.state.configured') : t('settings.tools.state.empty')}</span>
          {evidence ? <span className="ds-cfg-ev">{evidence}</span> : null}
        </div>
        <div className="ds-cfg-table__acts" role="cell">
          <button type="button" className="ds-btn" disabled={busy === item.id || !(drafts[item.id] ?? '').trim()} onClick={() => void onSave(item.id)}>
            {t('settings.tools.save')}
          </button>
          <button type="button" className="ds-btn" disabled={busy === item.id || !configured} onClick={() => void onTest(item.id)} data-tool-test>
            {t('settings.tools.test')}
          </button>
        </div>
      </article>
    )
  }

  return (
    <div className="ds-cfg-pane" data-pane="tools">
      <SectionHead eyebrow={t('settings.subtitle.tools')} title={t('settings.tools.title')} hint={t('settings.tools.hint')} />
      {error ? <ErrorBanner error={error} /> : null}
      {GROUPS.map((group) => {
        const items = catalog.filter((item) => item.category === group.id)
        if (items.length === 0) return null
        return (
          <section className="ds-cfg-block" key={group.id} data-ds="tool-group" data-group={group.id}>
            <h3 className="ds-cfg-block__title">{t(group.titleKey)}</h3>
            <div className="ds-cfg-table" role="table">
              {items.map(renderRow)}
            </div>
          </section>
        )
      })}
    </div>
  )
}
