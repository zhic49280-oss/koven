/**
 * 网关与连接 — design screen `gateway`.
 *
 * Real: `gateway.port` and `gateway.host` (the design's "局域网访问" switch is exactly
 * `0.0.0.0` vs `127.0.0.1`), plus a live reachability probe (the same read the shell
 * uses). Access tokens / allow-list rows have no endpoint in this build, so they stay
 * disabled with `data-wired="false"`.
 */

import type { JSX } from 'react'
import { useI18n } from '@/i18n'
import { Btn, Chip, PageHead, Panel, PathBox, Row, Switch } from '../primitives'
import { NumberField, TextArea } from '../fields'
import { configNumber, configString, messageOf, useSystemConfig } from '../useConfig'
import { useToast } from '../context'

const HOST_ANY = '0.0.0.0'
const HOST_LOCAL = '127.0.0.1'

export default function GatewayPage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const sys = useSystemConfig()

  const host = configString(sys.values, 'gateway.host')
  const port = configNumber(sys.values, 'gateway.port')
  const lan = host === HOST_ANY
  const connected = sys.loaded && sys.error === null
  const disabled = !sys.loaded

  const save = async (key: string, value: string | number): Promise<void> => {
    const ok = await sys.save(key, value)
    if (ok) {
      toast.show(t('settings.v2.common.saved'))
    }
  }

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.group.workspace')}
        title={t('settings.v2.gateway.title')}
        desc={t('settings.v2.gateway.desc')}
      />

      <Panel
        title={t('settings.v2.gateway.p1.title')}
        desc={t('settings.v2.gateway.p1.desc')}
        tag={host !== null && port !== null ? `${host}:${port}` : undefined}
      >
        <Row
          rowKey="gateway.state"
          label={t('settings.v2.gateway.r.state.label')}
          hint={
            sys.error === null
              ? t('settings.v2.gateway.r.state.hint')
              : messageOf(sys.error)
          }
          ctl={
            connected ? (
              <Chip state="ok">{t('settings.v2.gateway.r.state.on')}</Chip>
            ) : (
              <Chip state="bad">{t('settings.v2.gateway.r.state.off')}</Chip>
            )
          }
        />
        <Row
          rowKey="gateway.port"
          label={t('settings.v2.gateway.r.port.label')}
          hint={t('settings.v2.gateway.r.port.hint')}
          ctl={
            <NumberField
              value={port}
              min={1}
              max={65535}
              ariaLabel={t('settings.v2.gateway.r.port.label')}
              disabled={disabled}
              onCommit={(next) => {
                void save('gateway.port', next)
              }}
            />
          }
        />
        <Row
          rowKey="gateway.autostart"
          label={t('settings.v2.gateway.r.autostart.label')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.gateway.r.autostart.label')}
              onChange={() => undefined}
            />
          }
        />
        <Row
          rowKey="gateway.lan"
          label={t('settings.v2.gateway.r.lan.label')}
          hint={t('settings.v2.gateway.r.lan.hint')}
          ctl={
            <Switch
              checked={lan}
              label={t('settings.v2.gateway.r.lan.label')}
              onChange={(next) => {
                void save('gateway.host', next ? HOST_ANY : HOST_LOCAL)
              }}
            />
          }
        />
      </Panel>

      <Panel title={t('settings.v2.gateway.p2.title')} desc={t('settings.v2.gateway.p2.desc')}>
        <Row
          rowKey="gateway.token"
          label={t('settings.v2.gateway.r.token.label')}
          ctl={
            <div className="row-ctl">
              <PathBox>{t('settings.v2.gateway.r.token.value')}</PathBox>
              <Btn wired={false}>{t('settings.v2.gateway.r.token.regen')}</Btn>
            </div>
          }
        />
        <Row
          rowKey="gateway.origins"
          stack
          label={t('settings.v2.gateway.r.origins.label')}
          hint={t('settings.v2.gateway.r.origins.hint')}
          ctl={<TextArea value="" ariaLabel={t('settings.v2.gateway.r.origins.label')} disabled />}
        />
        <Row
          rowKey="gateway.logs"
          label={t('settings.v2.gateway.r.logs.label')}
          hint={t('settings.v2.gateway.r.logs.hint')}
          ctl={<Btn wired={false}>{t('settings.v2.gateway.r.logs.open')}</Btn>}
        />
      </Panel>
    </>
  )
}
