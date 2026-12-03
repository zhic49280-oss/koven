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
  { id: 'image', titleKey: 'settings.tools.group.image' as const },
  { id: 'media', titleKey: 'settings.tools.group.media' as const },
  { id: 'other', titleKey: 'settings.tools.group.other' as const },
]

/** 图像条目在目录里都带 provider_hint；其余 media 条目是语音。 */
export function isImageTool(item: SecretCatalogItem): boolean {
  return item.category === 'media' && item.provider_hint.trim() !== ''
}

export function groupTools(items: SecretCatalogItem[], groupId: string): SecretCatalogItem[] {
  if (groupId === 'image') {
    return items.filter(isImageTool)
  }
  return items.filter((item) => item.category === groupId && !isImageTool(item))
}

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
    const takesKey = item.via === 'api_key'
    const configured = takesKey && Boolean(state?.configured)
    const evidence = takesKey ? (probe[item.id] ?? (configured ? (state?.masked ?? '') : '')) : ''
    return (
      <article
        className="ds-cfg-table__row"
        role="row"
        data-tool-row
        data-tool-via={item.via}
        data-tool-state={configured ? 'configured' : 'empty'}
      >
        <div className="ds-cfg-table__id" role="cell" title={item.note}>
          <span className="ds-cfg-table__name">{item.name}</span>
          <span className="ds-cfg-chip">{item.category}</span>
          {takesKey ? null : (
            <span className="ds-cfg-chip">{t(`settings.tools.via.${item.via}` as never)}</span>
          )}
        </div>
        <span className="ds-cfg-table__url" role="cell" title={item.test_kind}>
          {item.test_kind}
        </span>
        <div className="ds-cfg-table__key" role="cell">
          {takesKey ? (
            <input
              className="ds-cfg-input"
              type="password"
              value={drafts[item.id] ?? ''}
              placeholder={configured ? '••••••••' : t('settings.tools.key.placeholder')}
              onChange={(event) => setDrafts((prev) => ({ ...prev, [item.id]: event.target.value }))}
            />
          ) : (
            <span className="ds-cfg-field__v is-muted">{item.provider_hint}</span>
          )}
        </div>
        <div className="ds-cfg-table__status" role="cell">
          <span className={`ds-cfg-dot${configured ? ' is-ok' : ''}`} />
          <span>
            {takesKey
              ? configured
                ? t('settings.tools.state.configured')
                : t('settings.tools.state.empty')
              : t('settings.tools.state.subscription')}
          </span>
          {evidence ? <span className="ds-cfg-ev">{evidence}</span> : null}
        </div>
        <div className="ds-cfg-table__acts" role="cell">
          {takesKey ? (
            <button
              type="button"
              className="ds-btn"
              disabled={busy === item.id || !(drafts[item.id] ?? '').trim()}
              onClick={() => void onSave(item.id)}
            >
              {t('settings.tools.save')}
            </button>
          ) : null}
          <button
            type="button"
            className="ds-btn"
            disabled={busy === item.id || !configured || !item.supported}
            title={item.supported ? undefined : t('settings.tools.test.unsupported')}
            onClick={() => void onTest(item.id)}
            data-tool-test
          >
            {t('settings.tools.test')}
          </button>
        </div>
      </article>
    )
  }

  return (
    <div className="ds-cfg-pane" data-pane="tools">
      <SectionHead eyebrow={t('settings.center')} title={t('settings.tools.title')} hint={t('settings.tools.hint')} />
      {error ? <ErrorBanner error={error} /> : null}
      {GROUPS.map((group) => {
        const items = groupTools(catalog, group.id)
        if (items.length === 0) return null
        return (
          <section className="ds-cfg-block" key={group.id} data-ds="tool-group" data-group={group.id}>
            <h3 className="ds-cfg-block__title">{t(group.titleKey)}</h3>
            <div className="ds-cfg-table ds-cfg-table--tools" role="table">
              {items.map(renderRow)}
            </div>
          </section>
        )
      })}
    </div>
  )
}
