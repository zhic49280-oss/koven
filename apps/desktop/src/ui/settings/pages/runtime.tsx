/**
 * 终端与浏览器 — design screen `runtime`.
 *
 * Wired: `terminal.shell` (options are the backend's own enum), `terminal.timeout_s`
 * and `browser.headless`. Working directory / env inheritance / proxy have no
 * setting behind them in this build.
 */

import type { JSX } from 'react'
import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { PageHead, Panel, PathBox, Row, Switch } from '../primitives'
import { NumberField } from '../fields'
import { configBool, configNumber, configString, useSystemConfig } from '../useConfig'
import { useToast } from '../context'

const SHELL_OPTIONS: readonly { value: string; key: MessageKey }[] = [
  { value: 'auto', key: 'settings.v2.runtime.shell.auto' },
  { value: 'pwsh', key: 'settings.v2.runtime.shell.pwsh' },
  { value: 'powershell', key: 'settings.v2.runtime.shell.powershell' },
  { value: 'cmd', key: 'settings.v2.runtime.shell.cmd' },
]

export default function RuntimePage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const sys = useSystemConfig()

  const shell = configString(sys.values, 'terminal.shell')
  const timeout = configNumber(sys.values, 'terminal.timeout_s')
  const headless = configBool(sys.values, 'browser.headless')

  const save = async (key: string, value: string | number | boolean): Promise<void> => {
    if (await sys.save(key, value)) {
      toast.show(t('settings.v2.common.saved'))
    }
  }

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.group.runtime')}
        title={t('settings.v2.runtime.title')}
        desc={t('settings.v2.runtime.desc')}
      />

      <Panel title={t('settings.v2.runtime.p1.title')} desc={t('settings.v2.runtime.p1.desc')}>
        <Row
          rowKey="runtime.shell"
          tall
          label={t('settings.v2.runtime.r.shell.label')}
          ctl={
            <select
              className="field"
              style={{ minWidth: 180 }}
              value={shell ?? ''}
              aria-label={t('settings.v2.runtime.r.shell.label')}
              onChange={(event) => {
                void save('terminal.shell', event.target.value)
              }}
            >
              {shell === null ? <option value="">{t('settings.v2.common.notSet')}</option> : null}
              {SHELL_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {t(option.key)}
                </option>
              ))}
            </select>
          }
        />
        <Row
          rowKey="runtime.cwd"
          label={t('settings.v2.runtime.r.cwd.label')}
          ctl={<PathBox>{t('settings.v2.common.unknown')}</PathBox>}
        />
        <Row
          rowKey="runtime.timeout"
          label={t('settings.v2.runtime.r.timeout.label')}
          hint={t('settings.v2.runtime.r.timeout.hint')}
          ctl={
            <div className="row-ctl">
              <NumberField
                value={timeout}
                min={5}
                max={3600}
                width={78}
                ariaLabel={t('settings.v2.runtime.r.timeout.label')}
                disabled={!sys.loaded}
                onCommit={(next) => {
                  void save('terminal.timeout_s', next)
                }}
              />
              <span className="mono dim">{t('settings.v2.runtime.r.timeout.unit')}</span>
            </div>
          }
        />
        <Row
          rowKey="runtime.env"
          label={t('settings.v2.runtime.r.env.label')}
          hint={t('settings.v2.runtime.r.env.hint')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.runtime.r.env.label')}
              onChange={() => undefined}
            />
          }
        />
      </Panel>

      <Panel title={t('settings.v2.runtime.p2.title')} desc={t('settings.v2.runtime.p2.desc')}>
        <Row
          rowKey="runtime.browser"
          label={t('settings.v2.runtime.r.browser.label')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.runtime.r.browser.label')}
              onChange={() => undefined}
            />
          }
        />
        <Row
          rowKey="runtime.headless"
          label={t('settings.v2.runtime.r.headless.label')}
          hint={t('settings.v2.runtime.r.headless.hint')}
          ctl={
            <Switch
              checked={headless === true}
              label={t('settings.v2.runtime.r.headless.label')}
              onChange={(next) => {
                void save('browser.headless', next)
              }}
            />
          }
        />
        <Row
          rowKey="runtime.profile"
          label={t('settings.v2.runtime.r.profile.label')}
          hint={t('settings.v2.runtime.r.profile.hint')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.runtime.r.profile.label')}
              onChange={() => undefined}
            />
          }
        />
        <Row
          rowKey="runtime.proxy"
          tall
          label={t('settings.v2.runtime.r.proxy.label')}
          ctl={
            <input
              className="field mono w-full"
              style={{ maxWidth: 280 }}
              value=""
              disabled
              data-wired="false"
              aria-label={t('settings.v2.runtime.r.proxy.label')}
            />
          }
        />
      </Panel>
    </>
  )
}
