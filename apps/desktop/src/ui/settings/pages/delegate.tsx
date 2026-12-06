/**
 * 子代理 — design screen `delegate`.
 *
 * Wired: `delegation.max_concurrent_children` (同时运行上限) and
 * `delegation.worktree_isolation` (共享工作区: on = shared, so isolation is off).
 * The rest of the boundary rows have no setting behind them yet.
 */

import type { JSX } from 'react'
import { useI18n } from '@/i18n'
import { PageHead, Panel, Row, Switch } from '../primitives'
import { NumberField } from '../fields'
import { configBool, configNumber, useSystemConfig } from '../useConfig'
import { useToast } from '../context'

export default function DelegatePage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const sys = useSystemConfig()

  const concurrent = configNumber(sys.values, 'delegation.max_concurrent_children')
  const isolated = configBool(sys.values, 'delegation.worktree_isolation')
  const shared = isolated === null ? false : !isolated

  const save = async (key: string, value: number | boolean): Promise<void> => {
    if (await sys.save(key, value)) {
      toast.show(t('settings.v2.common.saved'))
    }
  }

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.group.runtime')}
        title={t('settings.v2.delegate.title')}
        desc={t('settings.v2.delegate.desc')}
      />

      <Panel title={t('settings.v2.delegate.p1.title')} desc={t('settings.v2.delegate.p1.desc')}>
        <Row
          rowKey="delegate.concurrent"
          label={t('settings.v2.delegate.r.concurrent.label')}
          ctl={
            <div className="row-ctl">
              <NumberField
                value={concurrent}
                min={1}
                max={30}
                width={64}
                ariaLabel={t('settings.v2.delegate.r.concurrent.label')}
                disabled={!sys.loaded}
                onCommit={(next) => {
                  void save('delegation.max_concurrent_children', next)
                }}
              />
              <span className="mono dim">{t('settings.v2.delegate.r.concurrent.unit')}</span>
            </div>
          }
        />
        <Row
          rowKey="delegate.model"
          tall
          label={t('settings.v2.delegate.r.model.label')}
          ctl={
            <select
              className="field"
              disabled
              data-wired="false"
              aria-label={t('settings.v2.delegate.r.model.label')}
            >
              <option>{t('settings.v2.delegate.r.model.follow')}</option>
            </select>
          }
        />
        <Row
          rowKey="delegate.timeout"
          label={t('settings.v2.delegate.r.timeout.label')}
          ctl={
            <div className="row-ctl">
              <NumberField
                value={null}
                width={64}
                disabled
                ariaLabel={t('settings.v2.delegate.r.timeout.label')}
                onCommit={() => undefined}
              />
              <span className="mono dim">{t('settings.v2.delegate.r.timeout.unit')}</span>
            </div>
          }
        />
      </Panel>

      <Panel title={t('settings.v2.delegate.p2.title')} desc={t('settings.v2.delegate.p2.desc')}>
        <Row
          rowKey="delegate.allow"
          label={t('settings.v2.delegate.r.allow.label')}
          hint={t('settings.v2.delegate.r.allow.hint')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.delegate.r.allow.label')}
              onChange={() => undefined}
            />
          }
        />
        <Row
          rowKey="delegate.nested"
          label={t('settings.v2.delegate.r.nested.label')}
          hint={t('settings.v2.delegate.r.nested.hint')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.delegate.r.nested.label')}
              onChange={() => undefined}
            />
          }
        />
        <Row
          rowKey="delegate.shared"
          label={t('settings.v2.delegate.r.shared.label')}
          hint={t('settings.v2.delegate.r.shared.hint')}
          ctl={
            <Switch
              checked={shared}
              label={t('settings.v2.delegate.r.shared.label')}
              onChange={(next) => {
                void save('delegation.worktree_isolation', !next)
              }}
            />
          }
        />
        <Row
          rowKey="delegate.retry"
          label={t('settings.v2.delegate.r.retry.label')}
          hint={t('settings.v2.delegate.r.retry.hint')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.delegate.r.retry.label')}
              onChange={() => undefined}
            />
          }
        />
      </Panel>
    </>
  )
}
