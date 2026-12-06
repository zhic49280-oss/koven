/**
 * 模型与路由 — design screen `models`, with its two views (分配 / 来源与模型).
 *
 * Real: the four assignment rows write `PUT /roles/{role}` (provider / model /
 * reasoning_effort) and the sources table reads `GET /providers` with a real
 * `POST /providers/{id}/test`. Usage rows have no read endpoint in this build, so
 * they say "未接入读数" instead of inventing numbers.
 */

import type { JSX } from 'react'
import { useEffect, useState } from 'react'
import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { RoleId } from '@/types/swarm'
import { Chip, PageHead, Panel, Row } from '../primitives'
import { fetchProviders, fetchRoles, testProvider, updateRole } from '@/api/settings'
import type { ProviderRecord, RoleProfileRecord } from '@/api/settings'
import { messageOf, useResource } from '../useConfig'
import { useSettingsGo, useToast } from '../context'
import { providerLogoSrc, providerMonogram } from '@/lib/settings/providerIcons'

type ModelView = 'assign' | 'providers'

const ASSIGN_ROWS: readonly { role: RoleId; labelKey: MessageKey; hintKey: MessageKey }[] = [
  { role: 'architect', labelKey: 'settings.v2.models.r.lead.label', hintKey: 'settings.v2.models.r.lead.hint' },
  { role: 'backend', labelKey: 'settings.v2.models.r.build.label', hintKey: 'settings.v2.models.r.build.hint' },
  { role: 'researcher', labelKey: 'settings.v2.models.r.fast.label', hintKey: 'settings.v2.models.r.fast.hint' },
  { role: 'verifier', labelKey: 'settings.v2.models.r.review.label', hintKey: 'settings.v2.models.r.review.hint' },
]

const EFFORTS: readonly RoleProfileRecord['reasoning_effort'][] = ['low', 'medium', 'high']

/**
 * 来源表里的一枚品牌标识：有真图就用 `assets/providers/<logo_id>`，没有才落两字缩写。
 * 缩写不内联品牌色 —— 同一枚深色底在浅色主题里会变成深字压深底（~2:1）。
 */
export function ProviderLogo({ id, name }: { id: string; name: string }): JSX.Element {
  const src = providerLogoSrc(id)
  if (src !== undefined) {
    return <img className="logo" src={src} alt="" />
  }
  const mono = providerMonogram(id)
  return (
    <span className="logo" data-mono="true">
      {mono?.text ?? name.slice(0, 1).toUpperCase()}
    </span>
  )
}

function sourceState(provider: ProviderRecord): '' | 'ok' | 'warn' | 'bad' {
  if (!provider.has_key) {
    return ''
  }
  if (provider.last_test !== null && provider.last_test !== undefined && !provider.last_test.ok) {
    return 'bad'
  }
  return 'ok'
}

export default function ModelsPage({ initialView = 'assign' }: { initialView?: ModelView }): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const go = useSettingsGo()
  const [view, setView] = useState<ModelView>(initialView)
  const [busy, setBusy] = useState<string | null>(null)
  const rolesRes = useResource('settings-roles', (signal) => fetchRoles(signal))
  const providersRes = useResource('settings-providers', (signal) => fetchProviders(signal))

  useEffect(() => {
    setView(initialView)
  }, [initialView])

  const providers = (providersRes.data ?? []).filter((provider) => provider.enabled)
  const roles = rolesRes.data ?? []
  const enabledSources = (providersRes.data ?? []).filter((provider) => provider.enabled && provider.has_key)
  const modelCount = enabledSources.reduce((total, provider) => total + provider.models.length, 0)

  const patchRole = async (
    role: RoleId,
    patch: Parameters<typeof updateRole>[1],
    label: string
  ): Promise<void> => {
    setBusy(role)
    try {
      await updateRole(role, patch)
      rolesRes.reload()
      toast.show(`${label} · ${t('settings.v2.common.saved')}`)
    } catch (caught) {
      toast.show(messageOf(caught))
    } finally {
      setBusy(null)
    }
  }

  const runTest = async (provider: ProviderRecord): Promise<void> => {
    setBusy(provider.id)
    try {
      const result = await testProvider(provider.id)
      if (result.ok) {
        toast.show(`${t('settings.v2.models.r.test.ok')} · ${result.latency_ms}ms · ${result.status_code ?? '—'}`)
      } else {
        toast.show(result.message || result.error_code || t('settings.v2.models.r.test.failed'))
      }
      providersRes.reload()
    } catch (caught) {
      toast.show(messageOf(caught))
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.group.sources')}
        title={t('settings.v2.models.title')}
        desc={t('settings.v2.models.desc')}
      />

      <div className="row" style={{ padding: '0 0 14px', border: 0 }}>
        <div className="seg" role="tablist" style={{ marginLeft: 'auto' }}>
          <button
            type="button"
            aria-pressed={view === 'assign'}
            data-pane="assign"
            onClick={() => setView('assign')}
          >
            {t('settings.v2.models.pane.assign')}
          </button>
          <button
            type="button"
            aria-pressed={view === 'providers'}
            data-pane="providers"
            onClick={() => setView('providers')}
          >
            {t('settings.v2.models.pane.providers')}
          </button>
        </div>
      </div>

      {view === 'assign' ? (
        <>
          <Panel
            title={t('settings.v2.models.p1.title')}
            desc={t('settings.v2.models.p1.desc')}
            tag={t('settings.v2.models.p1.tag', { sources: enabledSources.length, models: modelCount })}
          >
            {ASSIGN_ROWS.map((row) => {
              const profile = roles.find((item) => item.role === row.role)
              const current = profile?.provider_id ?? ''
              const models = providers.find((provider) => provider.id === current)?.models ?? []
              return (
                <Row
                  key={row.role}
                  rowKey={`models.role.${row.role}`}
                  tall
                  label={t(row.labelKey)}
                  hint={t(row.hintKey)}
                  ctl={
                    <div className="row-ctl">
                      <select
                        className="field"
                        value={current}
                        aria-label={t(row.labelKey)}
                        onChange={(event) => {
                          const provider = providers.find((item) => item.id === event.target.value)
                          const model = provider?.models[0] ?? ''
                          void patchRole(
                            row.role,
                            { provider_id: event.target.value, model },
                            t(row.labelKey)
                          )
                        }}
                      >
                        <option value="">{t('settings.v2.models.r.follow')}</option>
                        {providers.map((provider) => (
                          <option key={provider.id} value={provider.id}>
                            {provider.name}
                          </option>
                        ))}
                      </select>
                      <select
                        className="field"
                        value={profile?.model ?? ''}
                        aria-label={`${t(row.labelKey)} · ${t('settings.v2.models.r.model')}`}
                        onChange={(event) => {
                          void patchRole(row.role, { model: event.target.value }, t(row.labelKey))
                        }}
                      >
                        {profile?.model === undefined || profile.model === '' ? (
                          <option value="">{t('settings.v2.models.r.follow')}</option>
                        ) : null}
                        {models.map((model) => (
                          <option key={model} value={model}>
                            {model}
                          </option>
                        ))}
                      </select>
                      <select
                        className="field"
                        value={profile?.reasoning_effort ?? 'medium'}
                        aria-label={`${t(row.labelKey)} · ${t('settings.v2.models.r.effort')}`}
                        onChange={(event) => {
                          void patchRole(
                            row.role,
                            { reasoning_effort: event.target.value as RoleProfileRecord['reasoning_effort'] },
                            t(row.labelKey)
                          )
                        }}
                      >
                        {EFFORTS.map((effort) => (
                          <option key={effort} value={effort}>
                            {effort}
                          </option>
                        ))}
                      </select>
                    </div>
                  }
                />
              )
            })}
            <Row
              rowKey="models.fallback"
              tall
              label={t('settings.v2.models.r.fallback.label')}
              hint={t('settings.v2.models.r.fallback.hint')}
              ctl={
                <select
                  className="field"
                  disabled
                  data-wired="false"
                  aria-label={t('settings.v2.models.r.fallback.label')}
                >
                  <option>{t('settings.v2.models.r.fallback.next')}</option>
                  <option>{t('settings.v2.models.r.fallback.none')}</option>
                </select>
              }
            />
            {busy !== null ? (
              <Row label={t('settings.v2.common.saving')} ctl={<Chip>{busy}</Chip>} />
            ) : null}
            {rolesRes.error !== null ? (
              <Row
                label={<span>{rolesRes.error}</span>}
                ctl={
                  <button type="button" className="btn btn-ghost" onClick={rolesRes.reload}>
                    {t('settings.v2.common.retry')}
                  </button>
                }
              />
            ) : null}
          </Panel>

          <Panel title={t('settings.v2.models.p2.title')} desc={t('settings.v2.models.p2.desc')} tag="GET /sessions/{id}/usage">
            <Row
              rowKey="models.usage.context"
              label={t('settings.v2.models.r.ctx.label')}
              hint={t('settings.v2.models.r.ctx.hint')}
              ctl={<Chip>{t('settings.v2.models.usage.none')}</Chip>}
            />
            <Row
              rowKey="models.usage.cache"
              label={t('settings.v2.models.r.cache.label')}
              hint={t('settings.v2.models.r.cache.hint')}
              ctl={<Chip>{t('settings.v2.models.usage.none')}</Chip>}
            />
            <Row
              rowKey="models.usage.speed"
              label={t('settings.v2.models.r.speed.label')}
              ctl={<Chip>{t('settings.v2.models.usage.none')}</Chip>}
            />
            <Row
              rowKey="models.usage.cost"
              label={t('settings.v2.models.r.cost.label')}
              hint={t('settings.v2.models.r.cost.hint')}
              ctl={<Chip>{t('settings.v2.models.usage.cost')}</Chip>}
            />
          </Panel>
        </>
      ) : (
        <Panel
          title={t('settings.v2.models.p3.title')}
          desc={t('settings.v2.models.p3.desc')}
          tag={t('settings.v2.models.p3.tag', { sources: enabledSources.length, total: providersRes.data?.length ?? 0 })}
          style={{ overflow: 'hidden' }}
        >
          <table className="table">
            <thead>
              <tr>
                <th>{t('settings.v2.models.th.source')}</th>
                <th>{t('settings.v2.models.th.kind')}</th>
                <th>{t('settings.v2.models.th.state')}</th>
                <th>{t('settings.v2.models.th.models')}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {(providersRes.data ?? []).map((provider) => (
                <tr key={`${provider.id}:${provider.type}`}>
                  <td>
                    <div className="name">
                      <ProviderLogo id={provider.id} name={provider.name} />
                      {provider.name}
                    </div>
                  </td>
                  <td className="num">{provider.type}</td>
                  <td>
                    <Chip state={sourceState(provider)}>
                      {provider.has_key
                        ? t('settings.v2.models.state.configured')
                        : t('settings.v2.models.state.missing')}
                    </Chip>
                  </td>
                  <td className="num">{provider.has_key ? provider.models.length : '—'}</td>
                  <td>
                    <div className="row-actions">
                      {provider.has_key ? (
                        <button
                          type="button"
                          className="btn btn-ghost"
                          disabled={busy === provider.id}
                          onClick={() => {
                            void runTest(provider)
                          }}
                        >
                          {t('settings.v2.common.test')}
                        </button>
                      ) : (
                        <button type="button" className="btn btn-ghost" onClick={() => go('account')}>
                          {t('settings.v2.models.goConnect')}
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div style={{ padding: '12px 16px', borderTop: '1px solid var(--border-soft)', display: 'flex', gap: 8, alignItems: 'center' }}>
            <button type="button" className="btn" onClick={() => go('account')}>
              {t('settings.v2.models.addSource')}
            </button>
            <span className="hint">{t('settings.v2.models.addSource.hint')}</span>
          </div>
          {providersRes.error !== null ? (
            <Row
              label={<span>{providersRes.error}</span>}
              ctl={
                <button type="button" className="btn btn-ghost" onClick={providersRes.reload}>
                  {t('settings.v2.common.retry')}
                </button>
              }
            />
          ) : null}
        </Panel>
      )}
    </>
  )
}

