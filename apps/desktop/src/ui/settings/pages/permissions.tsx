/**
 * 权限与工作区 — design screen `permissions`.
 *
 * Wired: `agent.allow_writes` (the 写文件 row's 允许/禁止; 询问 has no backend and is
 * disabled) and `approvals.destructive_commands` (the second-confirmation switch is
 * exactly ask vs allow). The remaining rows keep the design's shape and are marked
 * `data-wired="false"`.
 */

import type { JSX } from 'react'
import { useI18n } from '@/i18n'
import { PageHead, Panel, Row, Seg, Switch } from '../primitives'
import { TextArea } from '../fields'
import { configBool, configString, useSystemConfig } from '../useConfig'
import { useToast } from '../context'

type CapabilityRow = 'read' | 'write' | 'exec' | 'search'

const ROWS: readonly CapabilityRow[] = ['read', 'write', 'exec', 'search']
const WIRED: Partial<Record<CapabilityRow, boolean>> = { write: true }

export default function PermissionsPage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const sys = useSystemConfig()

  const allowWrites = configBool(sys.values, 'agent.allow_writes')
  const approvals = configString(sys.values, 'approvals.destructive_commands')
  const confirmDanger = approvals === 'ask'

  const save = async (key: string, value: boolean | string): Promise<void> => {
    if (await sys.save(key, value)) {
      toast.show(t('settings.v2.common.saved'))
    }
  }

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.group.agent')}
        title={t('settings.v2.permissions.title')}
        desc={t('settings.v2.permissions.desc')}
      />

      <Panel title={t('settings.v2.permissions.p1.title')} desc={t('settings.v2.permissions.p1.desc')}>
        {ROWS.map((row) => {
          const wired = WIRED[row] === true
          const value = row === 'write' ? (allowWrites === null ? null : allowWrites ? 'allow' : 'deny') : null
          return (
            <Row
              key={row}
              rowKey={`permissions.${row}`}
              label={t(`settings.v2.permissions.r.${row}.label` as 'settings.v2.permissions.r.write.label')}
              hint={t(`settings.v2.permissions.r.${row}.hint` as 'settings.v2.permissions.r.write.hint')}
              ctl={
                <Seg
                  ariaLabel={t('settings.v2.permissions.r.write.label')}
                  value={value}
                  onChange={(next) => {
                    if (wired) {
                      void save('agent.allow_writes', next === 'allow')
                    }
                  }}
                  options={[
                    { value: 'allow', label: t('settings.v2.permissions.opt.allow'), wired },
                    { value: 'ask', label: t('settings.v2.permissions.opt.ask'), wired: false },
                    { value: 'deny', label: t('settings.v2.permissions.opt.deny'), wired },
                  ]}
                />
              }
            />
          )
        })}
      </Panel>

      <Panel title={t('settings.v2.permissions.p2.title')} desc={t('settings.v2.permissions.p2.desc')}>
        <Row
          rowKey="permissions.mode"
          tall
          label={t('settings.v2.permissions.r.mode.label')}
          ctl={
            <select
              className="field"
              style={{ minWidth: 200 }}
              disabled
              data-wired="false"
              aria-label={t('settings.v2.permissions.r.mode.label')}
            >
              <option>{t('settings.v2.permissions.r.mode.isolated')}</option>
              <option>{t('settings.v2.permissions.r.mode.direct')}</option>
              <option>{t('settings.v2.permissions.r.mode.readonly')}</option>
              <option>{t('settings.v2.permissions.r.mode.sandbox')}</option>
            </select>
          }
        />
        <Row
          rowKey="permissions.confirmDanger"
          label={t('settings.v2.permissions.r.confirm.label')}
          hint={t('settings.v2.permissions.r.confirm.hint')}
          ctl={
            <Switch
              checked={confirmDanger}
              label={t('settings.v2.permissions.r.confirm.label')}
              onChange={(next) => {
                void save('approvals.destructive_commands', next ? 'ask' : 'allow')
              }}
            />
          }
        />
        <Row
          rowKey="permissions.allowDirs"
          stack
          label={t('settings.v2.permissions.r.dirs.label')}
          hint={t('settings.v2.permissions.r.dirs.hint')}
          ctl={<TextArea value="" rows={3} ariaLabel={t('settings.v2.permissions.r.dirs.label')} disabled />}
        />
      </Panel>

      <Panel title={t('settings.v2.permissions.p3.title')}>
        <Row
          rowKey="permissions.requireVerifier"
          label={t('settings.v2.permissions.r.verifier.label')}
          hint={t('settings.v2.permissions.r.verifier.hint')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.permissions.r.verifier.label')}
              onChange={() => undefined}
            />
          }
        />
        <Row
          rowKey="permissions.autoResolve"
          label={t('settings.v2.permissions.r.conflict.label')}
          hint={t('settings.v2.permissions.r.conflict.hint')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.permissions.r.conflict.label')}
              onChange={() => undefined}
            />
          }
        />
      </Panel>
    </>
  )
}
