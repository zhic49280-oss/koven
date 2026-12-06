/**
 * 连接与授权 — design screen `account`.
 *
 * One read builds the whole page from the backend's single provider catalog
 * (`GET /providers/catalog`) plus the real status sources: `/secrets`, `/providers`,
 * `/secrets/import/cli`, `/oauth/providers` and per-provider `/oauth/{p}/status`.
 *
 * Wired actions: paste + verify an API key (`/providers/from-preset`), test a source,
 * remove a key, read a CLI token (risk ack required) and start a subscription login
 * (risk ack required, device code shown, status polled). Disconnecting a CLI/OAuth
 * credential has no endpoint in this build and is disabled.
 */

import type { JSX } from 'react'
import { useState } from 'react'
import { useI18n } from '@/i18n'
import { Btn, Chip, PageHead, Panel, Row } from '../primitives'
import {
  clearProviderKey,
  createProviderFromPreset,
  fetchCliSources,
  fetchOauthProviders,
  fetchOauthStatus,
  fetchProviderCatalog,
  fetchProviders,
  fetchSecrets,
  importCliSource,
  testProvider,
} from '@/api/settings'
import type {
  CliSourceRecord,
  CliSourcesRecord,
  OAuthProviderRecord,
  ProviderCatalogEntry,
  ProviderRecord,
  SecretStatusItem,
} from '@/api/settings'
import { messageOf, useResource } from '../useConfig'
import { useSettingsGo, useToast } from '../context'
import Modal from '../Modal'
import { AuthDeviceCodeBoundary } from '@/ui/boundary'

type Surface = 'subscription_login' | 'official_cli' | 'api_key'

interface AccountData {
  catalog: ProviderCatalogEntry[]
  secrets: SecretStatusItem[]
  providers: ProviderRecord[]
  cli: CliSourcesRecord
  oauth: OAuthProviderRecord[]
  states: Record<string, string>
}

/** The provider whose device-code card is open; the boundary owns the flow. */
interface DeviceTarget {
  provider: string
  riskNote: string
}

const SEARCH_SECRETS = ['tavily', 'brave', 'exa', 'firecrawl']
const IMAGE_SECRETS = ['fal', 'replicate', 'stability', 'siliconflow']

function loadAccount(signal: AbortSignal): Promise<AccountData> {
  return Promise.all([
    fetchProviderCatalog(signal),
    fetchSecrets(signal),
    fetchProviders(signal),
    fetchCliSources(signal),
    fetchOauthProviders(signal),
  ]).then(async ([catalog, secrets, providers, cli, oauth]) => {
    const states: Record<string, string> = {}
    for (const entry of oauth) {
      if (!entry.supported) {
        continue
      }
      try {
        states[entry.provider] = (await fetchOauthStatus(entry.provider, signal)).state
      } catch {
        states[entry.provider] = ''
      }
    }
    return { catalog, secrets, providers, cli, oauth, states }
  })
}

export default function AccountPage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const go = useSettingsGo()
  const res = useResource<AccountData>('settings-account', loadAccount)
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [acked, setAcked] = useState<Record<string, boolean>>({})
  const [busy, setBusy] = useState<string | null>(null)
  const [device, setDevice] = useState<DeviceTarget | null>(null)
  // Disconnecting a CLI / OAuth credential has no endpoint in this build: the
  // confirmation opens (so the copy and the risk are visible) but its confirm
  // button stays `data-wired="false"` instead of pretending to succeed.
  const [disconnect, setDisconnect] = useState<{ name: string } | null>(null)

  const data = res.data
  const providers = data?.providers ?? []
  const cliSources = data?.cli.sources ?? []
  const oauthStates = data?.states ?? {}

  const surfaceEntries = (surface: Surface): ProviderCatalogEntry[] =>
    (data?.catalog ?? []).filter((entry) => entry.surface === surface)

  const providerOf = (id: string): ProviderRecord | undefined =>
    providers.find((provider) => provider.id === id)

  const secretOf = (id: string): SecretStatusItem | undefined =>
    data?.secrets.find((item) => item.id === id)

  const cliOf = (entry: ProviderCatalogEntry): CliSourceRecord | undefined =>
    cliSources.find((source) => source.source === (entry.cli_source || entry.id))

  const configuredSecrets = (ids: readonly string[]): number =>
    ids.filter((id) => secretOf(id)?.configured === true).length

  const connectedSources = providers.filter((provider) => provider.has_key)
  const modelCount = connectedSources.reduce((total, provider) => total + provider.models.length, 0)

  const toastError = (caught: unknown): void => {
    toast.show(messageOf(caught))
  }

  const saveKey = async (entry: ProviderCatalogEntry): Promise<void> => {
    const value = draft.trim()
    if (value === '') {
      toast.show(t('settings.v2.account.key.empty'))
      return
    }
    if (entry.preset_id === '') {
      toast.show(t('settings.v2.account.key.unsupported'))
      return
    }
    setBusy(entry.id)
    try {
      const result = await createProviderFromPreset({ preset_id: entry.preset_id, api_key: value })
      setEditing(null)
      setDraft('')
      res.reload()
      toast.show(
        result.test.ok
          ? `${t('settings.v2.account.key.ok')} · ${result.test.latency_ms}ms`
          : result.test.message || result.test.error_code || t('settings.v2.account.key.failed')
      )
    } catch (caught) {
      toastError(caught)
    } finally {
      setBusy(null)
    }
  }

  const testSource = async (provider: ProviderRecord): Promise<void> => {
    setBusy(provider.id)
    try {
      const result = await testProvider(provider.id)
      res.reload()
      toast.show(
        result.ok
          ? `${t('settings.v2.account.key.ok')} · ${result.latency_ms}ms · ${result.status_code ?? '—'}`
          : result.message || result.error_code || t('settings.v2.account.key.failed')
      )
    } catch (caught) {
      toastError(caught)
    } finally {
      setBusy(null)
    }
  }

  const removeKey = async (provider: ProviderRecord): Promise<void> => {
    setBusy(provider.id)
    try {
      await clearProviderKey(provider.id)
      res.reload()
      toast.show(t('settings.v2.account.key.removed'))
    } catch (caught) {
      toastError(caught)
    } finally {
      setBusy(null)
    }
  }

  const readCli = async (source: CliSourceRecord): Promise<void> => {
    setBusy(source.source)
    try {
      await importCliSource(source.source, true)
      res.reload()
      toast.show(t('settings.v2.account.cli.read'))
    } catch (caught) {
      toastError(caught)
    } finally {
      setBusy(null)
    }
  }

  // The device-code card starts the real flow: `POST /oauth/{p}/start` and the
  // `GET /oauth/{p}/status` polling live inside the boundary now.
  const openDevice = (entry: ProviderCatalogEntry): void => {
    const provider = entry.oauth_provider || entry.id
    const riskNote = (data?.oauth ?? []).find((row) => row.provider === provider)?.risk_note ?? ''
    setDevice({ provider, riskNote })
  }

  const renderAck = (id: string): JSX.Element => (
    <label className="ack">
      <input
        type="checkbox"
        checked={acked[id] === true}
        onChange={(event) => setAcked((prev) => ({ ...prev, [id]: event.target.checked }))}
      />
      <span>{t('settings.v2.account.ack')}</span>
    </label>
  )

  const renderKeyRow = (entry: ProviderCatalogEntry): JSX.Element => {
    const provider = providerOf(entry.id)
    const on = provider?.has_key === true
    const secret = secretOf(entry.id)
    return (
      <div className="conn" key={`${entry.id}:${entry.auth_kind}`} data-conn={entry.id}>
        <div className="conn-left">
          <span className="slogo">{entry.label.slice(0, 1)}</span>
          <div style={{ minWidth: 0 }}>
            <div className="conn-name">
              {entry.label}
              <span className="flow">{t('settings.v2.account.flow.key')}</span>
            </div>
            <div className="conn-sub">
              {on
                ? `${t('settings.v2.account.key.configured')} · ${secret?.masked ?? '—'}`
                : t('settings.v2.account.key.missing')}
            </div>
          </div>
        </div>
        <div className="conn-right">
          <Chip state={on ? 'ok' : ''}>
            {on ? t('settings.v2.account.state.configured') : t('settings.v2.account.state.idle')}
          </Chip>
          {editing === entry.id ? (
            <>
              <input
                className="field mono"
                style={{ width: 200 }}
                value={draft}
                autoFocus
                placeholder={t('settings.v2.account.key.placeholder')}
                aria-label={entry.label}
                onChange={(event) => setDraft(event.target.value)}
              />
              <Btn variant="primary" wired={busy !== entry.id} onClick={() => void saveKey(entry)}>
                {t('settings.v2.account.key.save')}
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
                  setEditing(entry.id)
                  setDraft('')
                }}
              >
                {on ? t('settings.v2.account.key.replace') : t('settings.v2.account.key.paste')}
              </Btn>
              {on && provider !== undefined ? (
                <>
                  <Btn variant="ghost" wired={busy !== entry.id} onClick={() => void testSource(provider)}>
                    {t('settings.v2.common.test')}
                  </Btn>
                  <Btn variant="ghost" wired={busy !== entry.id} onClick={() => void removeKey(provider)}>
                    {t('settings.v2.account.remove')}
                  </Btn>
                </>
              ) : null}
            </>
          )}
        </div>
      </div>
    )
  }

  const renderCliRow = (entry: ProviderCatalogEntry): JSX.Element => {
    const source = cliOf(entry)
    const on = source?.detected === true
    const acknowledged = acked[entry.id] === true
    return (
      <div className="conn" key={`${entry.id}:${entry.auth_kind}`} data-conn={entry.id}>
        <div className="conn-left">
          <span className="slogo">{entry.label.slice(0, 1)}</span>
          <div style={{ minWidth: 0 }}>
            <div className="conn-name">
              {entry.label}
              <span className="flow">{t('settings.v2.account.flow.cli')}</span>
            </div>
            <div className="conn-sub">{source?.how_to || entry.how_to || t('settings.v2.common.unknown')}</div>
          </div>
        </div>
        <div className="conn-right">
          {!on ? renderAck(entry.id) : null}
          <Chip state={on ? 'ok' : source?.detected === false ? 'bad' : ''}>
            {on ? t('settings.v2.account.state.read') : t('settings.v2.account.state.missing')}
          </Chip>
          <Btn
            wired={on || (source !== undefined && acknowledged && busy !== entry.id)}
            title={acknowledged ? undefined : t('settings.v2.account.ack.required')}
            onClick={() => {
              if (source !== undefined) {
                void readCli(source)
              }
            }}
          >
            {on ? t('settings.v2.account.cli.refresh') : t('settings.v2.account.cli.readAction')}
          </Btn>
          <Btn variant="ghost" onClick={() => setDisconnect({ name: entry.label })}>
            {t('settings.v2.account.disconnect')}
          </Btn>
        </div>
      </div>
    )
  }

  const renderSubRow = (entry: ProviderCatalogEntry): JSX.Element => {
    const providerId = entry.oauth_provider || entry.id
    const state = oauthStates[providerId] ?? ''
    const on = state === 'authorized'
    const acknowledged = acked[entry.id] === true
    const deviceOpen = device !== null && device.provider === providerId
    return (
      <div className="conn" key={`${entry.id}:${entry.auth_kind}`} data-conn={entry.id}>
        <div className="conn-left">
          <span className="slogo">{entry.label.slice(0, 1)}</span>
          <div style={{ minWidth: 0 }}>
            <div className="conn-name">
              {entry.label}
              <span className="flow">{t('settings.v2.account.flow.sub')}</span>
            </div>
            <div className="conn-sub">
              {on
                ? t('settings.v2.account.state.authorized')
                : state === 'pending' || deviceOpen
                  ? t('settings.v2.account.state.waiting')
                  : t('settings.v2.account.state.idle')}
            </div>
          </div>
        </div>
        <div className="conn-right">
          {!on ? renderAck(entry.id) : null}
          <Chip state={on ? 'ok' : deviceOpen || state === 'pending' ? 'warn' : ''}>
            {on ? t('settings.v2.account.state.connected') : t('settings.v2.account.state.idle')}
          </Chip>
          <Btn
            wired={on ? false : acknowledged && !deviceOpen}
            title={acknowledged ? undefined : t('settings.v2.account.ack.required')}
            onClick={() => {
              openDevice(entry)
            }}
          >
            {deviceOpen || state === 'pending'
              ? t('settings.v2.account.state.waiting')
              : t('settings.v2.account.login')}
          </Btn>
          <Btn variant="ghost" onClick={() => setDisconnect({ name: entry.label })}>
            {t('settings.v2.account.disconnect')}
          </Btn>
        </div>
        {deviceOpen && device !== null ? (
          <div className="devbox" data-testid={`device-code-${providerId}`}>
            <AuthDeviceCodeBoundary
              provider={providerId}
              label={entry.label}
              riskNote={device.riskNote}
              autoStart
              onAuthorized={() => {
                setDevice(null)
                res.reload()
                toast.show(t('settings.v2.account.loggedIn'))
              }}
            />
          </div>
        ) : null}
      </div>
    )
  }

  const subCount = (data?.catalog ?? []).filter((entry) => entry.surface === 'subscription_login').length
  const cliCount = (data?.catalog ?? []).filter((entry) => entry.surface === 'official_cli').length
  const keyCount = (data?.catalog ?? []).filter((entry) => entry.surface === 'api_key').length

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.group.sources')}
        title={t('settings.v2.account.title')}
        desc={t('settings.v2.account.desc')}
      />

      <Panel
        title={t('settings.v2.account.p0.title')}
        desc={t('settings.v2.account.p0.desc')}
        tag="GET /providers/catalog"
      >
        <div className="srcline">
          <div className="srcc">
            <span className="k">{t('settings.v2.account.kind.sub')}</span>
            <b>{`${(data?.catalog ?? []).filter((e) => e.surface === 'subscription_login' && oauthStates[e.oauth_provider || e.id] === 'authorized').length} / ${subCount}`}</b>
            <span className="s">{t('settings.v2.account.kind.sub.note')}</span>
          </div>
          <div className="srcc">
            <span className="k">{t('settings.v2.account.kind.cli')}</span>
            <b>{`${cliSources.filter((source) => source.detected).length} / ${cliCount}`}</b>
            <span className="s">{t('settings.v2.account.kind.cli.note')}</span>
          </div>
          <div className="srcc">
            <span className="k">{t('settings.v2.account.kind.key')}</span>
            <b>{`${connectedSources.length} / ${keyCount}`}</b>
            <span className="s">{t('settings.v2.account.kind.key.note')}</span>
          </div>
        </div>
        <div className="riskbar">
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
            <path d="M8 2.5 14 13H2z" />
            <path d="M8 6.4v3M8 11.2v.4" />
          </svg>
          <span>{t('settings.v2.account.risk')}</span>
        </div>
      </Panel>

      <Panel title={t('settings.v2.account.p1.title')} desc={t('settings.v2.account.p1.desc')} tag={t('settings.v2.account.p1.tag')}>
        {surfaceEntries('subscription_login').map(renderSubRow)}
      </Panel>

      <Panel title={t('settings.v2.account.p2.title')} desc={t('settings.v2.account.p2.desc')} tag={t('settings.v2.account.p2.tag')}>
        {surfaceEntries('official_cli').map(renderCliRow)}
      </Panel>

      <Panel title={t('settings.v2.account.p3.title')} desc={t('settings.v2.account.p3.desc')} tag={t('settings.v2.account.p3.tag')}>
        {surfaceEntries('api_key').map(renderKeyRow)}
      </Panel>

      <Panel title={t('settings.v2.account.p4.title')} desc={t('settings.v2.account.p4.desc')}>
        <div className="cap-table">
          <div className="what">
            <b>{t('settings.v2.account.cap.models')}</b>
            <span>{t('settings.v2.account.cap.models.note')}</span>
          </div>
          <span className="where">
            {t('settings.v2.account.cap.models.value', { sources: connectedSources.length, models: modelCount })}
          </span>
          <button type="button" className="btn btn-ghost" onClick={() => go('models')}>
            {t('settings.v2.account.cap.models.action')}
          </button>
        </div>
        <div className="cap-table">
          <div className="what">
            <b>{t('settings.v2.account.cap.search')}</b>
            <span>{t('settings.v2.account.cap.search.note')}</span>
          </div>
          <span className="where">{`${configuredSecrets(SEARCH_SECRETS)} / ${SEARCH_SECRETS.length} ${t('settings.v2.account.cap.configured')}`}</span>
          <button type="button" className="btn btn-ghost" onClick={() => go('tools')}>
            {t('settings.v2.account.cap.action')}
          </button>
        </div>
        <div className="cap-table">
          <div className="what">
            <b>{t('settings.v2.account.cap.image')}</b>
            <span>{t('settings.v2.account.cap.image.note')}</span>
          </div>
          <span className="where">{`${configuredSecrets(IMAGE_SECRETS)} / ${IMAGE_SECRETS.length} ${t('settings.v2.account.cap.configured')}`}</span>
          <button type="button" className="btn btn-ghost" onClick={() => go('tools')}>
            {t('settings.v2.account.cap.action')}
          </button>
        </div>
        <div className="cap-table">
          <div className="what">
            <b>{t('settings.v2.account.cap.exec')}</b>
            <span>{t('settings.v2.account.cap.exec.note')}</span>
          </div>
          <span className="where">{t('settings.v2.account.cap.exec.state')}</span>
          <Chip state="ok">{t('settings.v2.account.cap.exec.ok')}</Chip>
        </div>
      </Panel>

      <Panel title={t('settings.v2.account.p5.title')} desc={t('settings.v2.account.p5.desc')}>
        <Row
          rowKey="account.quota.sub"
          label={t('settings.v2.account.r.quota.sub')}
          hint={t('settings.v2.account.r.quota.sub.hint')}
          ctl={
            <>
              <Chip>{t('settings.v2.models.usage.none')}</Chip>
              <Btn variant="ghost" wired={false}>
                {t('settings.v2.account.r.console')}
              </Btn>
            </>
          }
        />
        <Row
          rowKey="account.quota.search"
          label={t('settings.v2.account.r.quota.search')}
          hint={t('settings.v2.account.r.quota.search.hint')}
          ctl={<Chip>{t('settings.v2.account.r.quota.byKey')}</Chip>}
        />
        <Row
          rowKey="account.quota.image"
          label={t('settings.v2.account.r.quota.image')}
          hint={t('settings.v2.account.r.quota.image.hint')}
          ctl={<Chip>{t('settings.v2.account.r.quota.byAccount')}</Chip>}
        />
        <Row
          rowKey="account.usage"
          label={t('settings.v2.account.r.usage')}
          hint={t('settings.v2.account.r.usage.hint')}
          ctl={
            <Btn variant="ghost" onClick={() => go('models')}>
              {t('settings.v2.account.r.usage.action')}
            </Btn>
          }
        />
      </Panel>

      {res.error !== null ? (
        <Panel>
          <Row
            label={<span>{res.error}</span>}
            ctl={
              <Btn variant="ghost" onClick={res.reload}>
                {t('settings.v2.common.retry')}
              </Btn>
            }
          />
        </Panel>
      ) : null}

      <Modal
        open={disconnect !== null}
        id="connDialog"
        title={t('settings.v2.account.disconnect.title', { name: disconnect?.name ?? '' })}
        onClose={() => setDisconnect(null)}
        footer={
          <>
            <Btn variant="ghost" onClick={() => setDisconnect(null)}>
              {t('settings.v2.common.cancel')}
            </Btn>
            <Btn wired={false} title={t('settings.v2.account.disconnect.unwired')}>
              {t('settings.v2.account.disconnect.confirm')}
            </Btn>
          </>
        }
      >
        <p className="dlg-p">{t('settings.v2.account.disconnect.body1')}</p>
        <p className="dlg-p">{t('settings.v2.account.disconnect.body2')}</p>
        <p className="dlg-p">{t('settings.v2.account.disconnect.body3')}</p>
      </Modal>
    </>
  )
}
