/**
 * 扩展 — design screen `extensions`.
 *
 * Real: `GET /capabilities` → installed MCP servers, each with a live enable switch
 * (`PUT /mcp/servers/{id}`). Installing a local bundle needs a path picker this build
 * does not expose, so the two install buttons are disabled with `data-wired="false"`.
 */

import type { JSX } from 'react'
import { useState } from 'react'
import { useI18n } from '@/i18n'
import { Btn, Chip, PageHead, Panel, Row, Switch } from '../primitives'
import { fetchCapabilities, setMcpServerEnabled } from '@/ui/settingsApi'
import { messageOf, useResource } from '../useConfig'
import { useToast } from '../context'

export default function ExtensionsPage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const capabilities = useResource('settings-capabilities', (signal) => fetchCapabilities(signal))
  const [busy, setBusy] = useState<string | null>(null)

  const installed = (capabilities.data?.mcp ?? []).filter((entry) => entry.installed)

  const toggle = async (id: string, next: boolean): Promise<void> => {
    const entry = installed.find((item) => item.id === id)
    if (entry === undefined) {
      return
    }
    setBusy(id)
    try {
      await setMcpServerEnabled(entry, next)
      capabilities.reload()
      toast.show(t('settings.v2.common.saved'))
    } catch (caught) {
      toast.show(messageOf(caught))
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.group.tools')}
        title={t('settings.v2.extensions.title')}
        desc={t('settings.v2.extensions.desc')}
      />

      <Panel
        title={t('settings.v2.extensions.p1.title')}
        desc={t('settings.v2.extensions.p1.desc', { count: installed.length })}
      >
        {installed.map((entry) => (
          <div className="ext" key={entry.id} data-ext={entry.id}>
            <span className="ic">{(entry.name || entry.id).slice(0, 2)}</span>
            <div>
              <b>{entry.name || entry.id}</b>
              <span>
                {entry.description || entry.command}
                {` · ${t('settings.v2.extensions.permissions')}: ${entry.risk_level}`}
              </span>
            </div>
            <div className="r">
              <Chip state={entry.enabled ? 'ok' : ''}>
                {entry.enabled ? t('settings.v2.extensions.enabled') : t('settings.v2.extensions.disabled')}
              </Chip>
              <Switch
                checked={entry.enabled}
                wired={busy !== entry.id}
                label={entry.name || entry.id}
                onChange={(next) => {
                  void toggle(entry.id, next)
                }}
              />
            </div>
          </div>
        ))}
        {installed.length === 0 ? (
          <div className="ext">
            <span className="ic">—</span>
            <div>
              <b>{t('settings.v2.extensions.p1.title')}</b>
              <span>
                {capabilities.loading ? t('settings.v2.common.loading') : capabilities.error ?? t('settings.v2.extensions.none')}
              </span>
            </div>
            <div className="r">
              <Btn variant="ghost" onClick={capabilities.reload}>
                {t('settings.v2.common.retry')}
              </Btn>
            </div>
          </div>
        ) : null}
        <div style={{ padding: '12px 16px', borderTop: '1px solid var(--border-soft)', display: 'flex', gap: 8 }}>
          <Btn wired={false}>{t('settings.v2.extensions.install')}</Btn>
          <Btn variant="ghost" wired={false}>
            {t('settings.v2.extensions.openDir')}
          </Btn>
        </div>
      </Panel>

      <Panel title={t('settings.v2.extensions.p2.title')} desc={t('settings.v2.extensions.p2.desc')}>
        <Row
          rowKey="extensions.permissions"
          label={t('settings.v2.extensions.r.permissions.label')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.extensions.r.permissions.label')}
              onChange={() => undefined}
            />
          }
        />
        <Row
          rowKey="extensions.exec"
          label={t('settings.v2.extensions.r.exec.label')}
          hint={t('settings.v2.extensions.r.exec.hint')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.extensions.r.exec.label')}
              onChange={() => undefined}
            />
          }
        />
      </Panel>
    </>
  )
}
