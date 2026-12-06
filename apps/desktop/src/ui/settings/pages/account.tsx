/**
 * 连接与授权 — design screen `account` (settings v2, handoff §9/§10).
 *
 * One read builds the whole page from the backend's single provider catalog
 * (`GET /providers/catalog`) plus the real status sources: `/secrets`, `/providers`,
 * `/secrets/import/cli`, `/oauth/providers` and per-provider `/oauth/{p}/status`.
 *
 * v2 layout: a connection overview (four `.meter` rows + `.sec-foot` risk fold),
 * three numbered `.grp` lists (subscription / official CLI / API key) whose rows are
 * `src-logo · conn-id (+ cap-tag) · conn-st · conn-acts`, then a measured-usage panel
 * and the footnote. Every count and meter value is real; nothing is padded with zeros.
 *
 * Wired actions: paste + verify an API key (`/providers/from-preset`), test a source,
 * remove a key, read a CLI token (risk ack required) and start a subscription login
 * (risk ack required, device code shown, status polled). Disconnecting a CLI/OAuth
 * credential has no endpoint in this build and is disabled.
 */

import type { JSX } from 'react'
import { useState } from 'react'
import { useI18n } from '@/i18n'
import { Btn, BtnLink, Chip, Group, Meter, PageHead, Panel, Row } from '../primitives'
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
import { SourceLogo } from '../SourceLogo'
import { AuthDeviceCodeBoundary } from '@/ui/boundary'

type Surface = 'subscription_login' | 'official_cli' | 'api_key'
type ConnState = 'ok' | 'warn' | 'bad' | 'idle'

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
  const [riskOpen, setRiskOpen] = useState(false)
  // Disconnecting a CLI / OAuth credential has no endpoint in this build: the
  // confirmation opens (so the copy and the risk are visible) but its confirm
  // button stays `data-wired="false"` instead of pretending to succeed.
  const [disconnect, setDisconnect] = useState<{ name: string } | null>(null)

  const data = res.data
  const providers = data?.providers ?? []
  const cliSources = data?.cli.sources ?? []
  const oauthStates = data?.states ?? {}

  // Unsupported sources are not operable entries: they never reach the list.
  const surfaceEntries = (surface: Surface): ProviderCatalogEntry[] =>
    (data?.catalog ?? []).filter((entry) => entry.surface === surface && entry.supported !== false)

  const providerOf = (id: string): ProviderRecord | undefined =>
    providers.find((provider) => provider.id === id)

  const secretOf = (id: string): SecretStatusItem | undefined =>
    data?.secrets.find((item) => item.id === id)

  const cliOf = (entry: ProviderCatalogEntry): CliSourceRecord | undefined =>
    cliSources.find((source) => source.source === (entry.cli_source || entry.id))

  const configuredSecrets = (ids: readonly string[]): number =>
    ids.filter((id) => secretOf(id)?.configured === true).length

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

  // `/providers/catalog` is the model-source catalog: every entry is an OAuth
  // subscription, an official CLI login or an API-key preset, so `模型` is the
  // capability it really has. The backend carries no per-provider image flag, so
  // nothing beyond this is invented.
  const renderCaps = (): JSX.Element => <span className="cap-tag">{t('settings.v2.cap.models')}</span>

  const renderLogo = (entry: ProviderCatalogEntry): JSX.Element => (
    <SourceLogo id={entry.logo_id || entry.id} name={entry.label} />
  )

  const renderKeyRow = (entry: ProviderCatalogEntry): JSX.Element => {
    const provider = providerOf(entry.id)
    const on = provider?.has_key === true
    const secret = secretOf(entry.id)
    const state: ConnState = on ? 'ok' : 'idle'
    return (
      <div
        className="conn"
        key={`${entry.id}:${entry.auth_kind}`}
        data-conn={entry.id}
        data-state={state}
      >
        {renderLogo(entry)}
        <div className="conn-id">
          <div className="conn-name">
            {entry.label}
            {renderCaps()}
          </div>
          <div className="conn-sub">
            {on
              ? `${t('settings.v2.account.key.configured')} · ${secret?.masked ?? '—'}`
              : t('settings.v2.account.key.missing')}
          </div>
        </div>
        <span className="conn-st" title={t('settings.v2.account.flow.key')}>
          <i />
          {on ? t('settings.v2.account.state.configured') : t('settings.v2.account.state.idle')}
        </span>
        <div className="conn-acts">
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
    const state: ConnState = on ? 'ok' : source !== undefined ? 'bad' : 'idle'
    const stateText = on
      ? t('settings.v2.account.state.read')
      : source !== undefined
        ? t('settings.v2.account.state.missing')
        : t('settings.v2.account.state.idle')
    return (
      <div
        className="conn"
        key={`${entry.id}:${entry.auth_kind}`}
        data-conn={entry.id}
        data-state={state}
      >
        {renderLogo(entry)}
        <div className="conn-id">
          <div className="conn-name">
            {entry.label}
            {renderCaps()}
          </div>
          <div className="conn-sub">{source?.how_to || entry.how_to || t('settings.v2.common.unknown')}</div>
        </div>
        <span className="conn-st" title={t('settings.v2.account.flow.cli')}>
          <i />
          {stateText}
        </span>
        <div className="conn-acts">
          {!on ? renderAck(entry.id) : null}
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
    const waiting = deviceOpen || state === 'pending'
    const visual: ConnState = on ? 'ok' : waiting ? 'warn' : 'idle'
    const stateText = on
      ? t('settings.v2.account.state.connected')
      : waiting
        ? t('settings.v2.account.state.waiting')
        : t('settings.v2.account.state.idle')
    const brief = on
      ? t('settings.v2.account.state.authorized')
      : waiting
        ? t('settings.v2.account.state.authorized.waiting')
        : t('settings.v2.account.state.subBrief')
    return (
      <div
        className="conn"
        key={`${entry.id}:${entry.auth_kind}`}
        data-conn={entry.id}
        data-state={visual}
      >
        {renderLogo(entry)}
        <div className="conn-id">
          <div className="conn-name">
            {entry.label}
            {renderCaps()}
          </div>
          <div className="conn-sub">{brief}</div>
        </div>
        <span className="conn-st" title={t('settings.v2.account.flow.sub')}>
          <i />
          {stateText}
        </span>
        <div className="conn-acts">
          {!on ? renderAck(entry.id) : null}
          <Btn
            wired={on ? false : acknowledged && !deviceOpen}
            title={acknowledged ? undefined : t('settings.v2.account.ack.required')}
            onClick={() => {
              openDevice(entry)
            }}
          >
            {waiting ? t('settings.v2.account.state.waiting') : t('settings.v2.account.login')}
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

  const catalogEntries = (data?.catalog ?? []).filter((entry) => entry.supported !== false)
  const subEntries = surfaceEntries('subscription_login')
  const cliEntries = surfaceEntries('official_cli')
  const keyEntries = surfaceEntries('api_key')
  // Before the first read resolves, counts stay unknown (`—`), never a coded 0.
  const loaded = data !== null
  const countOf = (on: number, total: number): string => (loaded ? `${on}/${total}` : '—')

  const connectedSources = providers.filter((provider) => provider.has_key)
  const modelCount = connectedSources.reduce((total, provider) => total + provider.models.length, 0)
  const subOn = subEntries.filter(
    (entry) => oauthStates[entry.oauth_provider || entry.id] === 'authorized'
  ).length
  const cliOn = cliEntries.filter((entry) => cliOf(entry)?.detected === true).length
  const keyOn = keyEntries.filter((entry) => providerOf(entry.id)?.has_key === true).length
  const connectedTotal = subOn + cliOn + keyOn
  const allTotal = catalogEntries.length
  const searchOn = configuredSecrets(SEARCH_SECRETS)
  const imageOn = configuredSecrets(IMAGE_SECRETS)

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.group.sources')}
        title={t('settings.v2.account.title')}
        desc={t('settings.v2.account.desc')}
      />

      <Panel
        title={t('settings.v2.account.summary.title')}
        tag={
          loaded
            ? t('settings.v2.account.summary.tag', {
                sources: connectedTotal,
                total: allTotal,
                models: modelCount,
              })
            : t('settings.v2.common.loading')
        }
        id="settings-account-summary"
      >
        <div className="meters">
          <Meter
            name="models"
            label={t('settings.v2.account.meter.models')}
            ratio={allTotal === 0 ? 0 : connectedTotal / allTotal}
            value={
              loaded
                ? t('settings.v2.account.meter.models.value', {
                    sources: connectedTotal,
                    models: modelCount,
                  })
                : t('settings.v2.common.loading')
            }
            action={{ label: t('settings.v2.account.meter.view'), onClick: () => go('models') }}
          />
          <Meter
            name="search"
            label={t('settings.v2.account.meter.search')}
            ratio={searchOn / SEARCH_SECRETS.length}
            value={
              loaded
                ? t('settings.v2.account.meter.configured', {
                    n: searchOn,
                    total: SEARCH_SECRETS.length,
                  })
                : t('settings.v2.common.loading')
            }
            action={{ label: t('settings.v2.account.meter.configure'), onClick: () => go('tools') }}
          />
          <Meter
            name="image"
            label={t('settings.v2.account.meter.image')}
            ratio={imageOn / IMAGE_SECRETS.length}
            value={
              loaded
                ? t('settings.v2.account.meter.configured', {
                    n: imageOn,
                    total: IMAGE_SECRETS.length,
                  })
                : t('settings.v2.common.loading')
            }
            action={{ label: t('settings.v2.account.meter.configure'), onClick: () => go('tools') }}
          />
          <Meter
            name="exec"
            label={t('settings.v2.account.meter.exec')}
            ratio={1}
            value={t('settings.v2.account.meter.exec.value')}
          />
        </div>
        <div className="sec-foot">
          <span>{t('settings.v2.account.secfoot')}</span>
          <BtnLink
            id="riskToggle"
            testId="account-risk-toggle"
            ariaExpanded={riskOpen}
            ariaControls="riskBox"
            onClick={() => setRiskOpen((open) => !open)}
          >
            {t('settings.v2.account.riskToggle')}
          </BtnLink>
        </div>
        <div className="riskbox" id="riskBox" data-testid="account-riskbox" hidden={!riskOpen}>
          <p>
            <b>{t('settings.v2.account.risk.b')}</b>
            {t('settings.v2.account.risk.1')}
          </p>
          <p>{t('settings.v2.account.risk.2')}</p>
          <p>{t('settings.v2.account.risk.3')}</p>
        </div>
      </Panel>

      <Group
        id="settings-account-sub"
        title={t('settings.v2.account.p1.title')}
        count={countOf(subOn, subEntries.length)}
        hint={t('settings.v2.account.grp.sub.hint')}
      >
        {subEntries.map(renderSubRow)}
      </Group>

      <Group
        id="settings-account-cli"
        title={t('settings.v2.account.p2.title')}
        count={countOf(cliOn, cliEntries.length)}
        hint={t('settings.v2.account.grp.cli.hint')}
      >
        {cliEntries.map(renderCliRow)}
      </Group>

      <Group
        id="settings-account-key"
        title={t('settings.v2.account.p3.title')}
        count={countOf(keyOn, keyEntries.length)}
        hint={t('settings.v2.account.grp.key.hint')}
      >
        {keyEntries.map(renderKeyRow)}
      </Group>

      <Panel
        title={t('settings.v2.account.p5.title')}
        desc={t('settings.v2.account.p5.desc')}
        tag={t('settings.v2.account.p5.tag')}
      >
        <Row
          rowKey="account.quota.sub"
          label={t('settings.v2.account.r.quota.sub')}
          note={t('settings.v2.account.r.quota.sub.hint')}
          ctl={
            <>
              <Chip>{t('settings.v2.models.usage.none')}</Chip>
              <BtnLink wired={false} onClick={() => undefined}>
                {t('settings.v2.account.r.console')}
              </BtnLink>
            </>
          }
        />
        <Row
          rowKey="account.quota.search"
          label={t('settings.v2.account.r.quota.search')}
          note={t('settings.v2.account.r.quota.search.hint')}
          ctl={<Chip>{t('settings.v2.account.r.quota.byKey')}</Chip>}
        />
        <Row
          rowKey="account.usage"
          label={t('settings.v2.account.r.usage')}
          note={t('settings.v2.account.r.usage.hint')}
          ctl={
            <BtnLink onClick={() => go('models')}>
              {t('settings.v2.account.r.usage.action')}
            </BtnLink>
          }
        />
      </Panel>

      <p className="footnote">{t('settings.v2.account.footnote')}</p>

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
        <div className="riskline">{t('settings.v2.account.disconnect.risk')}</div>
        <p className="dlg-p">{t('settings.v2.account.disconnect.body2')}</p>
        <p className="dlg-p">{t('settings.v2.account.disconnect.body3')}</p>
      </Modal>
    </>
  )
}
