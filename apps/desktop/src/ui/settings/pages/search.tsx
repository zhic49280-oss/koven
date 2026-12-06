/**
 * 搜索 — design screen `search`.
 *
 * Real: the provider segment comes from `GET /search/providers` (only configured
 * sources are clickable), switching calls `PUT /search/provider`, and 测试 sends a
 * real probe (`POST /search/test`). The key row shows the masked value of the
 * selected source's own secret ref. Count / rules rows have no endpoint.
 */

import type { JSX } from 'react'
import { useState } from 'react'
import { useI18n } from '@/i18n'
import { Btn, Chip, PageHead, Panel, PathBox, Row, Seg, Switch } from '../primitives'
import { NumberField, TextArea } from '../fields'
import {
  fetchSearchSources,
  fetchSecrets,
  probeSearchSource,
  selectSearchSource,
} from '@/ui/settingsApi'
import { messageOf, useResource } from '../useConfig'
import { useToast } from '../context'

function secretIdOf(ref: string): string {
  const parts = ref.split(':')
  return parts.length === 0 ? ref : (parts[parts.length - 1] ?? '')
}

export default function SearchPage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const sources = useResource('settings-search', (signal) => fetchSearchSources(signal))
  const secrets = useResource('settings-search-secrets', (signal) => fetchSecrets(signal))
  const [busy, setBusy] = useState(false)

  const providers = sources.data?.providers ?? []
  const selected = sources.data?.selected ?? ''
  const active = providers.find((item) => item.id === selected) ?? null
  const masked = (() => {
    if (active === null) {
      return ''
    }
    const id = secretIdOf(active.secret_ref)
    return secrets.data?.find((item) => item.id === id)?.masked ?? ''
  })()

  const switchSource = async (id: string): Promise<void> => {
    setBusy(true)
    try {
      await selectSearchSource(id)
      sources.reload()
      toast.show(t('settings.v2.common.saved'))
    } catch (caught) {
      toast.show(messageOf(caught))
    } finally {
      setBusy(false)
    }
  }

  const probe = async (): Promise<void> => {
    if (active === null) {
      return
    }
    setBusy(true)
    try {
      const result = await probeSearchSource(active.id)
      if (result.ok) {
        toast.show(`${t('settings.v2.search.r.key.ok')} · ${result.latency_ms}ms`)
      } else {
        toast.show(result.message || result.error_code || t('settings.v2.search.r.key.failed'))
      }
    } catch (caught) {
      toast.show(messageOf(caught))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.group.runtime')}
        title={t('settings.v2.search.title')}
        desc={t('settings.v2.search.desc')}
      />

      <Panel title={t('settings.v2.search.p1.title')} desc={t('settings.v2.search.p1.desc')}>
        <Row
          rowKey="search.provider"
          label={t('settings.v2.search.r.provider.label')}
          hint={t('settings.v2.search.r.provider.hint')}
          ctl={
            <Seg
              ariaLabel={t('settings.v2.search.r.provider.label')}
              value={selected === '' ? null : selected}
              onChange={(next) => {
                if (!busy) {
                  void switchSource(next)
                }
              }}
              options={providers.map((provider) => ({
                value: provider.id,
                label: provider.name,
                wired: provider.configured,
              }))}
            />
          }
        />
        <Row
          rowKey="search.key"
          label={t('settings.v2.search.r.key.label')}
          hint={t('settings.v2.search.r.key.hint')}
          ctl={
            <div className="row-ctl">
              <PathBox>{masked === '' ? t('settings.v2.common.unknown') : masked}</PathBox>
              <Btn wired={active !== null && !busy} onClick={() => void probe()}>
                {t('settings.v2.common.test')}
              </Btn>
            </div>
          }
        />
        <Row
          rowKey="search.count"
          label={t('settings.v2.search.r.count.label')}
          ctl={
            <div className="row-ctl">
              <NumberField
                value={null}
                width={64}
                disabled
                ariaLabel={t('settings.v2.search.r.count.label')}
                onCommit={() => undefined}
              />
              <span className="mono dim">{t('settings.v2.search.r.count.unit')}</span>
            </div>
          }
        />
        <Row
          rowKey="search.extract"
          label={t('settings.v2.search.r.extract.label')}
          hint={t('settings.v2.search.r.extract.hint')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.search.r.extract.label')}
              onChange={() => undefined}
            />
          }
        />
        <Row
          rowKey="search.safe"
          label={t('settings.v2.search.r.safe.label')}
          hint={t('settings.v2.search.r.safe.hint')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.search.r.safe.label')}
              onChange={() => undefined}
            />
          }
        />
      </Panel>

      <Panel title={t('settings.v2.search.p2.title')}>
        <Row
          rowKey="search.allow"
          stack
          label={t('settings.v2.search.r.allow.label')}
          ctl={<TextArea value="" rows={3} ariaLabel={t('settings.v2.search.r.allow.label')} disabled />}
        />
        <Row
          rowKey="search.deny"
          stack
          label={t('settings.v2.search.r.deny.label')}
          ctl={<TextArea value="" ariaLabel={t('settings.v2.search.r.deny.label')} disabled />}
        />
      </Panel>

      {sources.error !== null ? (
        <Panel title={t('settings.v2.search.p1.title')}>
          <Row
            label={<span>{sources.error}</span>}
            ctl={
              <Btn variant="ghost" onClick={sources.reload}>
                {t('settings.v2.common.retry')}
              </Btn>
            }
          />
        </Panel>
      ) : null}

      {active === null ? (
        <Panel>
          <Row label={t('settings.v2.search.r.provider.hint')} ctl={<Chip>{t('settings.v2.common.unknown')}</Chip>} />
        </Panel>
      ) : null}
    </>
  )
}
