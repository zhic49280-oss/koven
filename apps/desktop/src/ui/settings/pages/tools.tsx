/**
 * 工具与密钥 — design screen `tools`.
 *
 * Real: the 8 tools are `config.yaml`'s `tools.disabled` list (one switch per tool,
 * one PUT with the whole list), and the 4 keys are the real secret catalog entries
 * (`GET /secrets`, `PUT /secrets/{id}`, `POST /secrets/{id}/test`). The command
 * allow-list row has no setting behind it and stays disabled.
 */

import type { JSX } from 'react'
import { useCallback, useState } from 'react'
import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { Btn, Chip, PageHead, Panel, Row, Switch } from '../primitives'
import { TextArea } from '../fields'
import { fetchSecrets, saveSecret, testSecret } from '@/ui/settingsApi'
import type { SecretStatusItem } from '@/ui/settingsApi'
import { configList, messageOf, useResource, useSystemConfig } from '../useConfig'
import { useToast } from '../context'

const TOOLS: readonly { name: string; key: MessageKey }[] = [
  { name: 'read_file', key: 'settings.v2.tools.d.read_file' },
  { name: 'write_file', key: 'settings.v2.tools.d.write_file' },
  { name: 'edit_file', key: 'settings.v2.tools.d.edit_file' },
  { name: 'run_command', key: 'settings.v2.tools.d.run_command' },
  { name: 'search_code', key: 'settings.v2.tools.d.search_code' },
  { name: 'web_search', key: 'settings.v2.tools.d.web_search' },
  { name: 'web_extract', key: 'settings.v2.tools.d.web_extract' },
  { name: 'git_inspect', key: 'settings.v2.tools.d.git_inspect' },
]

/** The four keys the design lists; ids are the secret catalog's own ids. */
const KEYS: readonly { id: string; name: string; useKey: MessageKey }[] = [
  { id: 'tavily', name: 'Tavily', useKey: 'settings.v2.tools.u.tavily' },
  { id: 'firecrawl', name: 'Firecrawl', useKey: 'settings.v2.tools.u.firecrawl' },
  { id: 'fal', name: 'fal.ai（FLUX）', useKey: 'settings.v2.tools.u.fal' },
  { id: 'github', name: 'GitHub', useKey: 'settings.v2.tools.u.github' },
]

export default function ToolsPage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const sys = useSystemConfig()
  const secrets = useResource('settings-secrets', (signal) => fetchSecrets(signal))
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState<string | null>(null)

  const disabled = configList(sys.values, 'tools.disabled') ?? []
  const enabledCount = TOOLS.filter((tool) => !disabled.includes(tool.name)).length
  const statusOf = useCallback(
    (id: string): SecretStatusItem | null =>
      secrets.data?.find((item) => item.id === id) ?? null,
    [secrets.data]
  )

  const toggleTool = async (name: string, on: boolean): Promise<void> => {
    const next = on ? disabled.filter((item) => item !== name) : [...disabled, name]
    if (await sys.save('tools.disabled', next)) {
      toast.show(t('settings.v2.common.saved'))
    }
  }

  const submitKey = async (id: string): Promise<void> => {
    const value = draft.trim()
    if (value === '') {
      toast.show(t('settings.v2.tools.key.empty'))
      return
    }
    setBusy(id)
    try {
      await saveSecret(id, value)
      setEditing(null)
      setDraft('')
      secrets.reload()
      toast.show(t('settings.v2.tools.key.saved'))
    } catch (caught) {
      toast.show(messageOf(caught))
    } finally {
      setBusy(null)
    }
  }

  const runTest = async (id: string): Promise<void> => {
    setBusy(id)
    try {
      const result = await testSecret(id)
      if (result.supported === false) {
        toast.show(t('settings.v2.tools.key.unsupported'))
      } else if (result.ok) {
        toast.show(
          `${t('settings.v2.tools.key.ok')} · ${result.latency_ms ?? 0}ms · ${result.status_code ?? '—'}`
        )
      } else {
        toast.show(result.message ?? result.error_code ?? t('settings.v2.tools.key.failed'))
      }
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
        title={t('settings.v2.tools.title')}
        desc={t('settings.v2.tools.desc')}
      />

      <Panel
        title={t('settings.v2.tools.p1.title')}
        desc={t('settings.v2.tools.p1.desc')}
        tag={t('settings.v2.tools.p1.tag', { count: enabledCount })}
      >
        {TOOLS.map((tool) => (
          <Row
            key={tool.name}
            rowKey={`tools.${tool.name}`}
            label={<span style={{ fontFamily: 'var(--font-mono)', fontSize: '11.5px' }}>{tool.name}</span>}
            hint={t(tool.key)}
            ctl={
              <Switch
                checked={!disabled.includes(tool.name)}
                label={tool.name}
                onChange={(next) => {
                  void toggleTool(tool.name, next)
                }}
              />
            }
          />
        ))}
      </Panel>

      <Panel
        title={t('settings.v2.tools.p2.title')}
        desc={t('settings.v2.tools.p2.desc')}
        tag={t('settings.v2.tools.p2.tag', { count: KEYS.length })}
      >
        {KEYS.map((key) => {
          const status = statusOf(key.id)
          const configured = status?.configured === true
          return (
            <Row
              key={key.id}
              rowKey={`tools.key.${key.id}`}
              label={key.name}
              hint={
                <span className="mono" style={{ fontSize: '10.5px' }}>
                  {configured ? `${status?.masked ?? ''} · ${t(key.useKey)}` : t(key.useKey)}
                </span>
              }
              ctl={
                <div className="row-ctl">
                  <Chip state={configured ? 'ok' : ''}>
                    {configured ? t('settings.v2.tools.key.configured') : t('settings.v2.tools.key.missing')}
                  </Chip>
                  {editing === key.id ? (
                    <>
                      <input
                        className="field mono"
                        style={{ width: 200 }}
                        value={draft}
                        autoFocus
                        placeholder={t('settings.v2.tools.key.placeholder')}
                        aria-label={key.name}
                        onChange={(event) => setDraft(event.target.value)}
                      />
                      <Btn
                        variant="primary"
                        wired={busy !== key.id}
                        onClick={() => {
                          void submitKey(key.id)
                        }}
                      >
                        {t('settings.v2.tools.key.save')}
                      </Btn>
                      <Btn
                        variant="ghost"
                        onClick={() => {
                          setEditing(null)
                          setDraft('')
                        }}
                      >
                        {t('settings.v2.common.cancel')}
                      </Btn>
                    </>
                  ) : (
                    <>
                      <Btn
                        onClick={() => {
                          setEditing(key.id)
                          setDraft('')
                        }}
                      >
                        {configured ? t('settings.v2.tools.key.replace') : t('settings.v2.tools.key.paste')}
                      </Btn>
                      {configured ? (
                        <Btn
                          variant="ghost"
                          wired={busy !== key.id}
                          onClick={() => {
                            void runTest(key.id)
                          }}
                        >
                          {t('settings.v2.common.test')}
                        </Btn>
                      ) : null}
                    </>
                  )}
                </div>
              }
            />
          )
        })}
        {secrets.error !== null ? (
          <div className="row">
            <div className="row-label">
              <span>{secrets.error}</span>
            </div>
            <div className="row-ctl">
              <Btn variant="ghost" onClick={secrets.reload}>
                {t('settings.v2.common.retry')}
              </Btn>
            </div>
          </div>
        ) : null}
      </Panel>

      <Panel title={t('settings.v2.tools.p3.title')} desc={t('settings.v2.tools.p3.desc')}>
        <div className="row stack">
          <TextArea value="" ariaLabel={t('settings.v2.tools.p3.title')} disabled />
        </div>
      </Panel>
    </>
  )
}
