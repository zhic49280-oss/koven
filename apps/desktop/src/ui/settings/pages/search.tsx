/**
 * 搜索 — design screen `search`.
 *
 * Real and wired:
 * - 检索通道 / 正文抓取 come from `GET /search/backends`; each option carries the
 *   backend's own `available` + `reason`, so an option without a key or login is
 *   disabled instead of being optimistically switched. Choosing issues
 *   `PUT /search/backends` (one field per write) and re-reads the real state.
 * - 订阅登录 shows `GET /search/managed` (local login fact + gateway origins);
 *   it never claims entitlement that only the service can answer.
 * - 密钥 row shows the masked value of the selected source's own secret ref, and
 *   测试 sends a real probe (`POST /search/test`).
 * Count / rules rows still have no endpoint and stay disabled.
 */

import type { JSX } from 'react'
import { useMemo, useState } from 'react'
import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { Btn, Chip, PageHead, Panel, PathBox, Row, Seg, Switch } from '../primitives'
import { NumberField, TextArea } from '../fields'
import {
  fetchSearchBackends,
  fetchSecrets,
  probeSearchSource,
  putSearchBackends,
} from '@/api/settings'
import type { SearchBackendOption, SearchChannelRecord } from '@/api/settings'
import { messageOf, useResource } from '../useConfig'
import { useToast } from '../context'

function secretIdOf(ref: string): string {
  const parts = ref.split(':')
  return parts.length === 0 ? ref : (parts[parts.length - 1] ?? '')
}

/** 不可用原因：后端给机器码，界面只翻自己认识的那几个；其余照抄 hint。 */
function reasonKey(option: SearchBackendOption): MessageKey {
  if (option.reason === 'MISSING_KEY') {
    return 'settings.v2.wiring.reason.missingKey'
  }
  if (option.reason === 'NO_TOKEN') {
    return 'settings.v2.wiring.reason.noToken'
  }
  return 'settings.v2.wiring.reason.unsupported'
}

function blockedLine(
  options: readonly SearchBackendOption[],
  t: (key: MessageKey, vars?: Record<string, string>) => string
): string {
  return options
    .filter((option) => !option.available)
    .map((option) => `${option.label} · ${option.hint.length > 0 ? option.hint : t(reasonKey(option))}`)
    .join('；')
}

function channelSeg(
  channel: SearchChannelRecord,
  busy: boolean,
  onPick: (id: string) => void,
  ariaLabel: string
): JSX.Element {
  return (
    <Seg
      ariaLabel={ariaLabel}
      value={channel.selected === '' ? null : channel.selected}
      onChange={(next) => {
        if (!busy) {
          onPick(next)
        }
      }}
      options={channel.options.map((option) => ({
        value: option.id,
        label: option.label,
        wired: option.available,
      }))}
    />
  )
}

export default function SearchPage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const backends = useResource('settings-search-backends', (signal) => fetchSearchBackends(signal))
  const secrets = useResource('settings-search-secrets', (signal) => fetchSecrets(signal))
  const [busy, setBusy] = useState(false)

  const search = backends.data?.search
  const extract = backends.data?.extract
  const searchOptions = search?.options ?? []
  const extractOptions = extract?.options ?? []
  const managed = backends.data?.managed ?? null
  const active = searchOptions.find((item) => item.id === search?.selected) ?? null
  const masked = (() => {
    if (active === null) {
      return ''
    }
    const id = secretIdOf(active.secret_ref)
    return secrets.data?.find((item) => item.id === id)?.masked ?? ''
  })()
  const blockedSearch = useMemo(() => blockedLine(searchOptions, t), [searchOptions, t])
  const blockedExtract = useMemo(() => blockedLine(extractOptions, t), [extractOptions, t])

  const saveChannel = async (patch: { search?: string; extract?: string }): Promise<void> => {
    setBusy(true)
    try {
      await putSearchBackends(patch)
      backends.reload()
      toast.show(t('settings.v2.common.saved'))
    } catch (caught) {
      // 后端拒绝时配置没变：只报原因，界面仍显示真实选中项。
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
          rowKey="search.backend"
          label={t('settings.v2.wiring.search.backend.label')}
          hint={t('settings.v2.wiring.search.backend.hint')}
          ctl={
            search === undefined ? (
              <Chip>{t('settings.v2.common.unknown')}</Chip>
            ) : (
              channelSeg(
                search,
                busy,
                (id) => {
                  void saveChannel({ search: id })
                },
                t('settings.v2.wiring.search.backend.label')
              )
            )
          }
        />
        <Row
          rowKey="search.managed"
          label={t('settings.v2.wiring.managed.label')}
          hint={t('settings.v2.wiring.managed.hint')}
          ctl={
            <div className="row-ctl">
              <Chip state={managed?.token_present === true ? 'ok' : ''}>
                {managed?.token_present === true
                  ? t('settings.v2.wiring.managed.signedIn')
                  : t('settings.v2.wiring.managed.signedOut')}
              </Chip>
              <PathBox>
                {managed === null || managed.search.gateway === ''
                  ? t('settings.v2.common.unknown')
                  : t('settings.v2.wiring.managed.gateway', {
                      search: managed.search.gateway,
                      extract: managed.extract.gateway,
                    })}
              </PathBox>
            </div>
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
          rowKey="search.extract"
          label={t('settings.v2.wiring.search.extract.label')}
          hint={t('settings.v2.wiring.search.extract.hint')}
          ctl={
            extract === undefined ? (
              <Chip>{t('settings.v2.common.unknown')}</Chip>
            ) : (
              channelSeg(
                extract,
                busy,
                (id) => {
                  void saveChannel({ extract: id })
                },
                t('settings.v2.wiring.search.extract.label')
              )
            )
          }
        />
        {blockedSearch.length > 0 || blockedExtract.length > 0 ? (
          <Row
            rowKey="search.blocked"
            stack
            label={t('settings.v2.wiring.blocked.label')}
            ctl={
              <span className="hint" data-testid="settings-search-blocked">
                {[blockedSearch, blockedExtract].filter((line) => line.length > 0).join('；')}
              </span>
            }
          />
        ) : null}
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

      {backends.error !== null ? (
        <Panel title={t('settings.v2.search.p1.title')}>
          <Row
            label={<span>{backends.error}</span>}
            ctl={
              <Btn variant="ghost" onClick={backends.reload}>
                {t('settings.v2.common.retry')}
              </Btn>
            }
          />
        </Panel>
      ) : null}

      {backends.data !== null && searchOptions.length === 0 ? (
        <Panel>
          <Row
            label={t('settings.v2.search.r.provider.hint')}
            ctl={<Chip>{t('settings.v2.common.unknown')}</Chip>}
          />
        </Panel>
      ) : null}
    </>
  )
}
