/**
 * 记忆 — design screen `memory`.
 *
 * Real reads and writes: `GET /memory` returns the two files with their real size,
 * `DELETE /memory/{target}` clears one — with a two-step confirm because it cannot be
 * undone. `memory.enabled` is the write switch. Per-entry edit does not exist in the
 * backend, so the list shows whole files and the export row stays disabled.
 */

import type { JSX } from 'react'
import { useState } from 'react'
import { useI18n } from '@/i18n'
import { Btn, Chip, PageHead, Panel, Row, Switch } from '../primitives'
import { NumberField } from '../fields'
import { clearMemory, fetchMemory } from '@/ui/settingsApi'
import type { MemoryFileRecord, MemoryTarget } from '@/ui/settingsApi'
import { configBool, messageOf, useResource, useSystemConfig } from '../useConfig'
import { useToast } from '../context'

function firstLine(file: MemoryFileRecord): string {
  const line = file.content
    .split('\n')
    .map((item) => item.trim())
    .find((item) => item !== '' && !item.startsWith('#') && !item.startsWith('---'))
  return line ?? ''
}

export default function MemoryPage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const sys = useSystemConfig()
  const memory = useResource('settings-memory', (signal) => fetchMemory(signal))
  const [pending, setPending] = useState<MemoryTarget | 'all' | null>(null)

  const enabled = configBool(sys.values, 'memory.enabled')
  const files = memory.data?.files ?? []

  const runClear = async (target: MemoryTarget | 'all'): Promise<void> => {
    const targets: MemoryTarget[] = target === 'all' ? ['memory', 'user'] : [target]
    try {
      for (const item of targets) {
        await clearMemory(item)
      }
      toast.show(t('settings.v2.memory.cleared'))
      memory.reload()
    } catch (caught) {
      toast.show(messageOf(caught))
    } finally {
      setPending(null)
    }
  }

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.group.agent')}
        title={t('settings.v2.memory.title')}
        desc={t('settings.v2.memory.desc')}
      />

      <Panel title={t('settings.v2.memory.p1.title')} desc={t('settings.v2.memory.p1.desc')}>
        <Row
          rowKey="memory.enabled"
          label={t('settings.v2.memory.r.enabled.label')}
          ctl={
            <Switch
              checked={enabled === true}
              label={t('settings.v2.memory.r.enabled.label')}
              onChange={(next) => {
                void sys.save('memory.enabled', next).then((ok) => {
                  if (ok) {
                    toast.show(t('settings.v2.common.saved'))
                  }
                })
              }}
            />
          }
        />
        <Row
          rowKey="memory.autoWrite"
          label={t('settings.v2.memory.r.auto.label')}
          hint={t('settings.v2.memory.r.auto.hint')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.memory.r.auto.label')}
              onChange={() => undefined}
            />
          }
        />
        <Row
          rowKey="memory.retrieve"
          label={t('settings.v2.memory.r.retrieve.label')}
          hint={t('settings.v2.memory.r.retrieve.hint')}
          ctl={
            <NumberField
              value={null}
              width={70}
              disabled
              ariaLabel={t('settings.v2.memory.r.retrieve.label')}
              onCommit={() => undefined}
            />
          }
        />
      </Panel>

      <Panel
        title={t('settings.v2.memory.p2.title')}
        desc={t('settings.v2.memory.p2.desc', { count: files.length })}
        tag={memory.error !== null ? t('settings.v2.memory.list.failed') : undefined}
      >
        {files.map((file) => (
          <div className="mem-item" key={file.target}>
            <div>
              <p>{firstLine(file) || t('settings.v2.memory.list.empty')}</p>
              <time>
                {`${file.path} · ${file.chars} / ${file.limit}`}
              </time>
            </div>
            <Btn
              variant="ghost"
              onClick={() => {
                if (pending === file.target) {
                  void runClear(file.target)
                } else {
                  setPending(file.target)
                }
              }}
            >
              {pending === file.target
                ? t('settings.v2.memory.list.confirm')
                : t('settings.v2.memory.list.delete')}
            </Btn>
          </div>
        ))}
        {files.length === 0 ? (
          <div className="mem-item">
            <div>
              <p>{memory.loading ? t('settings.v2.common.loading') : t('settings.v2.memory.list.none')}</p>
              <time>{memory.error ?? ''}</time>
            </div>
            <Chip>{t('settings.v2.common.unknown')}</Chip>
          </div>
        ) : null}
      </Panel>

      <Panel title={t('settings.v2.memory.p3.title')}>
        <Row
          rowKey="memory.export"
          label={t('settings.v2.memory.r.export.label')}
          hint={t('settings.v2.memory.r.export.hint')}
          ctl={<Btn wired={false}>{t('settings.v2.memory.r.export.action')}</Btn>}
        />
        <Row
          rowKey="memory.clear"
          label={t('settings.v2.memory.r.clear.label')}
          hint={t('settings.v2.memory.r.clear.hint')}
          ctl={
            <Btn
              variant="danger"
              wired={files.length > 0}
              onClick={() => {
                if (pending === 'all') {
                  void runClear('all')
                } else {
                  setPending('all')
                }
              }}
            >
              {pending === 'all'
                ? t('settings.v2.memory.list.confirm')
                : t('settings.v2.memory.r.clear.action')}
            </Btn>
          }
        />
      </Panel>
    </>
  )
}
