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
import { Btn, Chip, PageHead, Panel, Row, Seg, Switch } from '../primitives'
import { TextArea } from '../fields'
import { SourceLogo } from '../SourceLogo'
import {
  fetchImageConfig,
  fetchImageModels,
  fetchSecrets,
  putImageConfig,
  saveSecret,
  testSecret,
} from '@/api/settings'
import type { SecretStatusItem } from '@/api/settings'
import { configList, messageOf, useResource, useSystemConfig } from '../useConfig'
import { useSettingsGo, useToast } from '../context'

const TOOLS: readonly { name: string; key: MessageKey; noteKey: MessageKey }[] = [
  { name: 'read_file', key: 'settings.v2.tools.d.read_file', noteKey: 'settings.v2.tools.fact.read' },
  { name: 'write_file', key: 'settings.v2.tools.d.write_file', noteKey: 'settings.v2.tools.fact.write' },
  { name: 'edit_file', key: 'settings.v2.tools.d.edit_file', noteKey: 'settings.v2.tools.fact.write' },
  { name: 'run_command', key: 'settings.v2.tools.d.run_command', noteKey: 'settings.v2.tools.fact.exec' },
  { name: 'search_code', key: 'settings.v2.tools.d.search_code', noteKey: 'settings.v2.tools.fact.read' },
  { name: 'web_search', key: 'settings.v2.tools.d.web_search', noteKey: 'settings.v2.tools.fact.search' },
  { name: 'web_extract', key: 'settings.v2.tools.d.web_extract', noteKey: 'settings.v2.tools.fact.search' },
  { name: 'git_inspect', key: 'settings.v2.tools.d.git_inspect', noteKey: 'settings.v2.tools.fact.read' },
]

/** The four keys the design lists; ids are the secret catalog's own ids. */
const KEYS: readonly { id: string; name: string }[] = [
  { id: 'tavily', name: 'Tavily' },
  { id: 'firecrawl', name: 'Firecrawl' },
  { id: 'fal', name: 'fal.ai（FLUX）' },
  { id: 'github', name: 'GitHub' },
]

/** Backend capability code → the short tag the catalog uses. Unknown codes are dropped. */
const CAP_KEYS: Record<string, MessageKey> = {
  search: 'settings.v2.cap.search',
  extract: 'settings.v2.cap.extract',
  image: 'settings.v2.cap.image',
  subscription: 'settings.v2.cap.subscription',
}

/** 生图不可用原因：后端给机器码，界面只翻自己认识的那几个。 */
function imageReasonKey(reason: string): MessageKey {
  if (reason === 'NO_TOKEN') {
    return 'settings.v2.wiring.image.reason.noToken'
  }
  if (reason === 'PROVIDER_UNSUPPORTED') {
    return 'settings.v2.wiring.image.reason.providerUnsupported'
  }
  if (reason === 'BACKEND_UNSUPPORTED') {
    return 'settings.v2.wiring.image.reason.backendUnsupported'
  }
  return 'settings.v2.wiring.image.reason.unknown'
}
}

export default function ToolsPage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const go = useSettingsGo()
  const sys = useSystemConfig()
  const secrets = useResource('settings-secrets', (signal) => fetchSecrets(signal))
  const image = useResource('settings-image', (signal) => fetchImageConfig(signal))
  const imageCatalog = useResource('settings-image-models', (signal) => fetchImageModels(signal))
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState<string | null>(null)

  const disabled = configList(sys.values, 'tools.disabled') ?? []
  const enabledCount = TOOLS.filter((tool) => !disabled.includes(tool.name)).length
  // 目录单独读 `GET /image/models`；该端点没回目录时才退回配置里那份。
  const imageModels =
    imageCatalog.data !== null && imageCatalog.data.models.length > 0
      ? imageCatalog.data.models
      : (image.data?.models ?? [])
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

  /** 生图来源：只有 Nous 订阅的 FAL 已接线；未登录时按钮禁用，原因写在行内。 */
  const saveImage = async (patch: { provider?: string; model?: string }): Promise<void> => {
    setBusy('image')
    try {
      await putImageConfig(patch)
      image.reload()
      imageCatalog.reload()
      toast.show(t('settings.v2.common.saved'))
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
          <div className="row" key={tool.name} data-settings-row={`tools.${tool.name}`}>
            <div className="row-label">
              <b className="mono-name">{tool.name}</b>
            </div>
            <div className="row-ctl">
              <Switch
                checked={!disabled.includes(tool.name)}
                label={tool.name}
                onChange={(next) => {
                  void toggleTool(tool.name, next)
                }}
              />
              <span className="rnote">{t(tool.noteKey)}</span>
            </div>
          </div>
        ))}
      </Panel>

      <Panel title={t('settings.v2.wiring.image.title')} desc={t('settings.v2.wiring.image.desc')}>
        <Row
          rowKey="image.provider"
          label={t('settings.v2.wiring.image.provider.label')}
          hint={t('settings.v2.wiring.image.provider.hint')}
          ctl={
            <Seg
              ariaLabel={t('settings.v2.wiring.image.provider.label')}
              value={
                image.data === null || image.data.provider_selected === ''
                  ? null
                  : image.data.provider
              }
              onChange={() => {
                void saveImage({ provider: 'nous' })
              }}
              options={[
                {
                  value: 'nous',
                  label: t('settings.v2.wiring.image.provider.nous'),
                  wired: image.data?.token_present === true && busy !== 'image',
                },
              ]}
            />
          }
        />
        <Row
          rowKey="image.model"
          label={t('settings.v2.wiring.image.model.label')}
          ctl={
            <div className="row-ctl">
              <select
                className="field"
                style={{ minWidth: 200 }}
                value={image.data?.model ?? ''}
                disabled={image.data?.token_present !== true || busy === 'image'}
                aria-label={t('settings.v2.wiring.image.model.label')}
                onChange={(event) => {
                  void saveImage({ model: event.target.value })
                }}
              >
                {imageModels.length === 0 ? (
                  <option value="">{t('settings.v2.wiring.image.models.unknown')}</option>
                ) : null}
                {imageModels.map((model) => (
                  <option key={model.id} value={model.id}>
                    {model.label}
                  </option>
                ))}
              </select>
              {image.data !== null && !image.data.ready ? (
                <span className="hint" data-testid="settings-image-reason">
                  {t(imageReasonKey(image.data.reason))}
                </span>
              ) : null}
            </div>
          }
        />
        <Row
          rowKey="image.state"
          label={t('settings.v2.wiring.image.state.label')}
          ctl={
            <Chip state={image.data?.ready === true ? 'ok' : ''}>
              {image.data === null
                ? t('settings.v2.common.unknown')
                : image.data.ready
                  ? t('settings.v2.wiring.image.state.ready')
                  : t('settings.v2.wiring.image.state.notReady')}
            </Chip>
          }
        />
        {image.error !== null ? (
          <Row
            label={<span>{image.error}</span>}
            ctl={
              <Btn variant="ghost" onClick={image.reload}>
                {t('settings.v2.common.retry')}
              </Btn>
            }
          />
        ) : null}
      </Panel>

      <Panel
        title={t('settings.v2.tools.p2.title')}
        desc={t('settings.v2.tools.p2.desc')}
        tag={t('settings.v2.tools.p2.tag', { count: KEYS.length })}
      >
        {KEYS.map((key) => {
          const status = statusOf(key.id)
          const configured = status?.configured === true
          const caps = (status?.capabilities ?? []).filter((cap) => cap in CAP_KEYS)
          return (
            <div
              className="conn"
              key={key.id}
              data-conn={key.id}
              data-state={configured ? 'ok' : 'idle'}
            >
              <SourceLogo id={key.id} name={key.name} />
              <div className="conn-id">
                <div className="conn-name">
                  {key.name}
                  {caps.map((cap) => (
                    <span className="cap-tag" key={cap}>
                      {t(CAP_KEYS[cap] as MessageKey)}
                    </span>
                  ))}
                </div>
                {configured && status?.masked !== '' ? (
                  <div className="conn-sub">{status.masked}</div>
                ) : null}
              </div>
              <span className="conn-st">
                {configured
                  ? t('settings.v2.tools.key.configured')
                  : t('settings.v2.tools.key.missing')}
              </span>
              <div className="conn-acts">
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
            </div>
          )
        })}
        <div className="panel-foot">
          <Btn variant="ghost" onClick={() => go('account')}>
            {t('settings.v2.tools.p2.foot')}
          </Btn>
        </div>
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
