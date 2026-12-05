/**
 * Settings · Account & sign-in (od-10).
 *
 * Single source of truth: `GET /providers/catalog`. Every column here is a
 * `surface` of that one list — the page keeps no provider list of its own:
 *
 *   subscription_login → real subscription grants (device code / PKCE)
 *   official_cli       → read the token an official CLI already wrote
 *   api_key            → keys minted on the vendor site (incl. OAuth→key exchange)
 *
 * The backend keys entries by `(id, auth_kind)`: one provider may be listed in
 * two columns (xAI signs in and takes a key). Rows are never merged by id.
 *
 * `supported=false` entries never reach this page: a row nobody can act on is
 * misinformation, not a fallback. Everything the rows display (label, logo id,
 * how_to, risk note, detection state) comes from a backend field.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import {
  fetchCliSources,
  fetchOauthProviders,
  fetchOauthStatus,
  fetchProviderCatalog,
  fetchSecretCatalog,
  fetchSecrets,
  importCliSource,
  saveSecret,
  startOauth,
} from './settingsApi'
import type {
  CliSourceRecord,
  OAuthProviderRecord,
  OAuthStartRecord,
  ProviderCatalogEntry,
  SecretCatalogItem,
  SecretStatusItem,
} from './settingsApi'
import { ProviderLogo } from './ProviderLogo'
import { ErrorBanner, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'

/** OAuth flow 的展示文案：界面不出现 device_code / loopback_pkce 原始值。 */
export function accountFlowLabelKey(flow: string): string {
  switch (flow) {
    case 'device_code':
      return 'settings.account.flow.device_code'
    case 'loopback_pkce':
      return 'settings.account.flow.loopback_pkce'
    case 'unsupported':
      return 'settings.account.flow.unsupported'
    default:
      // No flow yet (backend has not reported one): render no badge at all.
      return flow === '' ? '' : 'settings.account.flow.unsupported'
  }
}

export function cliStatusLabelKey(status: string): string {
  if (status === 'ok') return 'settings.account.cli.ok'
  if (status === 'unreadable') return 'settings.account.cli.unreadable'
  if (status === 'partial') return 'settings.account.cli.partial'
  if (status === 'unsupported') return 'settings.account.cli.unsupported'
  return 'settings.account.cli.missing'
}

export function oauthStateLabelKey(state: string): string {
  if (state === 'signed' || state === 'authorized') return 'settings.account.state.signed'
  if (state === 'expiring') return 'settings.account.state.expiring'
  if (state === 'failed' || state === 'error' || state === 'denied' || state === 'expired') {
    return 'settings.account.state.failed'
  }
  return 'settings.account.state.unsigned'
}

export function isSignedState(state: string): boolean {
  return state === 'signed' || state === 'authorized'
}

function oauthStateTone(state: string): 'ok' | 'warn' | 'fail' | 'idle' {
  if (isSignedState(state)) return 'ok'
  if (state === 'expiring') return 'warn'
  if (state === 'failed' || state === 'error' || state === 'denied' || state === 'expired') {
    return 'fail'
  }
  return 'idle'
}

/**
 * Reusing a vendor account credential needs the per-row acknowledgement; a key
 * minted on the vendor site does not. This is a property of the entry's
 * `surface`, not of a provider name — the old per-provider exception list is gone.
 */
export function surfaceRequiresAck(surface: string): boolean {
  return surface === 'subscription_login' || surface === 'official_cli'
}

export interface ProviderGroups {
  subscription: ProviderCatalogEntry[]
  officialCli: ProviderCatalogEntry[]
  apiKey: ProviderCatalogEntry[]
}

/**
 * Split the catalog by `surface`. `supported=false` and `local` entries are
 * dropped: this page only shows entries the user can actually act on.
 *
 * No de-duplication by id: the backend keys entries by `(id, auth_kind)` and one
 * provider may legitimately appear twice (xAI: subscription sign-in + API key;
 * Anthropic: official CLI + API key). React keys are `${id}:${auth_kind}`.
 */
export function groupProviderCatalog(entries: readonly ProviderCatalogEntry[]): ProviderGroups {
  const groups: ProviderGroups = { subscription: [], officialCli: [], apiKey: [] }
  for (const entry of entries) {
    if (entry.supported === false) continue
    if (entry.surface === 'subscription_login') {
      groups.subscription.push(entry)
    } else if (entry.surface === 'official_cli') {
      groups.officialCli.push(entry)
    } else if (entry.surface === 'api_key') {
      groups.apiKey.push(entry)
    }
  }
  return groups
}

/** Backend id used for `/oauth/{provider}/status|start`: the OAuth provider, else the entry id. */
export function oauthLoginId(entry: ProviderCatalogEntry): string {
  return entry.oauth_provider !== '' ? entry.oauth_provider : entry.id
}

/** Entries that carry a login button: subscription grants plus OAuth→key exchange. */
export function oauthLoginEntries(groups: ProviderGroups): ProviderCatalogEntry[] {
  return [...groups.subscription, ...groups.apiKey.filter((entry) => entry.auth_kind === 'oauth')]
}

export interface ApiKeyEntry {
  entry: ProviderCatalogEntry
  item: SecretCatalogItem
}

/**
 * API Key column = catalog entries whose key this page can actually write.
 *
 * The write path is `PUT /secrets/{id}`, so the id must exist in
 * `/secrets/catalog` (same backend catalog). Presets that only exist in the
 * provider-preset list are added on the Models page; the page explains that in
 * one footer line instead of rendering a write box that cannot work.
 *
 * Inside this one column the entries are collapsed per provider: an OAuth→key
 * exchange (OpenRouter) and its preset entry both write the same vault ref, so
 * they are one row (login button + paste field), not two identical rows. The
 * OAuth entry wins because it is the only one that carries `oauth_provider`.
 * Across columns nothing is merged: `(id, auth_kind)` stays the identity.
 */
export function apiKeyEntries(
  entries: readonly ProviderCatalogEntry[],
  secrets: readonly SecretCatalogItem[]
): ApiKeyEntry[] {
  const byId = new Map(secrets.map((item) => [item.id, item]))
  const byProvider = new Map<string, ApiKeyEntry>()
  for (const entry of entries) {
    const item = byId.get(entry.id)
    if (item === undefined) continue
    if (item.via === 'subscription' || item.via === 'cli') continue
    const current = byProvider.get(entry.id)
    const better =
      current === undefined ||
      (current.entry.auth_kind !== 'oauth' && entry.auth_kind === 'oauth')
    if (better) {
      byProvider.set(entry.id, { entry, item })
    }
  }
  return [...byProvider.values()]
}

export interface AccountView {
  subscription: ProviderCatalogEntry[]
  officialCli: ProviderCatalogEntry[]
  apiKeys: ApiKeyEntry[]
  /** Providers that need a per-provider `/oauth/{id}/status` call. */
  loginIds: string[]
  /** Distinct providers the API key column cannot write (added on the Models page). */
  hiddenApiKeyCount: number
}

/** The whole page's data shape, computed from the catalog + secret catalog alone. */
export function buildAccountView(
  entries: readonly ProviderCatalogEntry[],
  secrets: readonly SecretCatalogItem[]
): AccountView {
  const groups = groupProviderCatalog(entries)
  const apiKeys = apiKeyEntries(groups.apiKey, secrets)
  const loginIds = oauthLoginEntries(groups).map(oauthLoginId)
  const distinctApiKeyIds = new Set(groups.apiKey.map((entry) => entry.id)).size
  return {
    subscription: groups.subscription,
    officialCli: groups.officialCli,
    apiKeys,
    loginIds,
    hiddenApiKeyCount: distinctApiKeyIds - apiKeys.length,
  }
}

export interface OAuthRowProps {
  entry: ProviderCatalogEntry
  /** Flow reported by the backend for this provider; '' renders no badge. */
  flow: string
  /** Vendor-terms note from the backend; shown on hover only. */
  riskNote: string
  state?: OAuthStartRecord
  busy: boolean
  /** Default false: guarded sources keep the login button disabled (B-D7). */
  riskAccepted: boolean
  onRiskAccepted: (accepted: boolean) => void
  onLogin: (provider: string) => void
}

/** One sign-in row: logo / name / flow badge / device code or hint / state / login. */
export function OAuthRow({
  entry,
  flow,
  riskNote,
  state,
  busy,
  riskAccepted,
  onRiskAccepted,
  onLogin,
}: OAuthRowProps): JSX.Element {
  const t = useT()
  const provider = oauthLoginId(entry)
  const current = state?.state ?? 'unsigned'
  const signed = isSignedState(current)
  const userCode = state?.user_code ?? ''
  const verificationUri = state?.verification_uri ?? ''
  const verificationHref = state?.verification_uri_complete || verificationUri
  const meta = userCode
    ? [userCode, verificationUri].filter((part) => part !== '').join(' · ')
    : state?.browser_opened && current === 'pending'
      ? t('settings.account.browserOpened')
      : state?.authorization_url && current === 'pending'
        ? state.authorization_url
        : state?.provider_ready
          ? t('settings.account.ready')
          : '—'
  const note = riskNote !== '' ? riskNote : t('settings.account.risk.unknown')
  const ackRequired = surfaceRequiresAck(entry.surface)
  const flowKey = accountFlowLabelKey(flow)

  return (
    <article
      className="ds-cfg-table__row"
      role="row"
      data-account-row
      data-account-kind="oauth"
      data-account-id={provider}
      data-account-auth-kind={entry.auth_kind}
      data-account-state={current}
    >
      <div className="ds-cfg-table__id" role="cell">
        <ProviderLogo id={entry.logo_id} size={18} />
        <span className="ds-cfg-table__name" title={entry.label}>
          {entry.label}
        </span>
        {flowKey !== '' ? (
          <span className="ds-cfg-chip">{t(flowKey as never)}</span>
        ) : null}
      </div>

      <span className="ds-cfg-table__url" role="cell" title={meta}>
        {userCode !== '' ? (
          <span className="ds-cfg-device" data-account-device>
            <code className="ds-cfg-code" data-account-user-code>
              {userCode}
            </code>
            {verificationUri !== '' ? (
              <a
                className="ds-cfg-link"
                href={verificationHref}
                target="_blank"
                rel="noreferrer"
                title={verificationUri}
                data-account-verify-link
              >
                {verificationUri}
              </a>
            ) : null}
          </span>
        ) : (
          meta
        )}
      </span>

      <div className="ds-cfg-table__status" role="cell">
        <span className={`ds-cfg-status ds-cfg-status--${oauthStateTone(current)}`}>
          {t(oauthStateLabelKey(current) as never)}
        </span>
        <span
          className="ds-cfg-chip"
          data-account-risk-chip={ackRequired ? 'confirm' : 'official'}
          title={ackRequired ? note : t('settings.account.risk.official')}
        >
          {t(ackRequired ? 'settings.account.risk.confirm' : 'settings.account.risk.official')}
        </span>
      </div>

      <div className="ds-cfg-table__acts" role="cell">
        {ackRequired ? (
          <label
            className="ds-cfg-chip"
            data-account-ack={provider}
            data-risk-accepted={riskAccepted ? 'true' : 'false'}
            style={{ cursor: 'pointer', gap: 4 }}
            title={t('settings.account.risk.ackShort')}
          >
            <input
              type="checkbox"
              data-account-consent={provider}
              checked={riskAccepted}
              onChange={(event) => onRiskAccepted(event.target.checked)}
              style={{ margin: 0 }}
            />
            <span>{t('settings.account.risk.ackShort')}</span>
          </label>
        ) : null}
        <button
          type="button"
          className={`ds-cfg-btn${signed ? '' : ' ds-cfg-btn--primary'}`}
          data-account-login
          disabled={busy || (ackRequired && !riskAccepted)}
          title={ackRequired && !riskAccepted ? t('settings.account.risk.locked') : undefined}
          onClick={() => onLogin(provider)}
        >
          {signed ? t('settings.account.refresh') : t('settings.account.login')}
        </button>
      </div>
    </article>
  )
}

export interface CliRowProps {
  entry: ProviderCatalogEntry
  /** Detection snapshot for this source; absent = nothing was scanned/known. */
  source?: CliSourceRecord
  busy: boolean
  /** Default false: the read button stays disabled until acknowledged (B-D7). */
  riskAccepted: boolean
  onRiskAccepted: (accepted: boolean) => void
  onImport: (source: string) => void
  /** Action label handed down by the backend; falls back to i18n. */
  actionLabel?: string
  actionLabelLoggedIn?: string
}

/** One official-CLI row: logo / name / factual how-to / state / read. */
export function CliRow({
  entry,
  source,
  busy,
  riskAccepted,
  onRiskAccepted,
  onImport,
  actionLabel = '',
  actionLabelLoggedIn = '',
}: CliRowProps): JSX.Element {
  const t = useT()
  const sourceId = entry.cli_source !== '' ? entry.cli_source : entry.id
  const status = source?.status ?? 'missing'
  const detected = source?.detected === true
  const entries = source?.entries ?? []
  const first = entries[0]
  const entriesMeta =
    entries.length > 0
      ? [
          t('settings.account.entries', { count: entries.length }),
          first !== undefined ? first.expires_at : '',
        ]
          .filter((part) => part !== '')
          .join(' · ')
      : ''
  // `how_to` is the backend's factual one-liner (which CLI command to run).
  const howTo = source?.how_to !== undefined && source.how_to !== '' ? source.how_to : entry.how_to
  const meta = [howTo, entriesMeta].filter((part) => part !== '').join(' · ') || '—'
  const riskNote = source?.risk_note !== undefined && source.risk_note !== ''
    ? source.risk_note
    : t('settings.account.risk.unknown')
  const buttonLabel = detected
    ? actionLabelLoggedIn || source?.action_label_logged_in || t('settings.account.state.signed')
    : actionLabel || source?.action_label || t('settings.account.import')

  return (
    <article
      className="ds-cfg-table__row"
      role="row"
      data-account-row
      data-account-kind="cli"
      data-account-id={sourceId}
      data-account-auth-kind={entry.auth_kind}
      data-account-state={detected ? 'signed' : 'unsigned'}
    >
      <div className="ds-cfg-table__id" role="cell">
        <ProviderLogo id={entry.logo_id} size={18} />
        <span className="ds-cfg-table__name" title={entry.label}>
          {entry.label}
        </span>
        <span className="ds-cfg-chip">{t(cliStatusLabelKey(status) as never)}</span>
      </div>

      <span
        className="ds-cfg-table__url"
        role="cell"
        title={meta}
        data-account-cli-hint={howTo !== '' ? howTo : undefined}
      >
        {meta}
      </span>

      <div className="ds-cfg-table__status" role="cell">
        <span className={`ds-cfg-status ds-cfg-status--${detected ? 'ok' : 'idle'}`}>
          {detected ? t('settings.account.state.signed') : t('settings.account.state.unsigned')}
        </span>
      </div>

      <div className="ds-cfg-table__acts" role="cell">
        <label
          className="ds-cfg-chip"
          data-account-ack={sourceId}
          data-risk-accepted={riskAccepted ? 'true' : 'false'}
          style={{ cursor: 'pointer', gap: 4 }}
          title={riskNote}
        >
          <input
            type="checkbox"
            data-account-consent={sourceId}
            checked={riskAccepted}
            onChange={(event) => onRiskAccepted(event.target.checked)}
            style={{ margin: 0 }}
          />
          <span>{t('settings.account.risk.ackShort')}</span>
        </label>
        <button
          type="button"
          className="ds-cfg-btn"
          data-account-import
          disabled={status !== 'ok' || busy || !riskAccepted}
          title={!riskAccepted ? t('settings.account.risk.locked') : undefined}
          onClick={() => onImport(sourceId)}
        >
          {buttonLabel}
        </button>
      </div>
    </article>
  )
}

export interface ApiKeyLoginProps {
  flow: string
  state?: OAuthStartRecord
  busy: boolean
  onLogin: (provider: string) => void
}

export interface ApiKeyRowProps {
  entry: ProviderCatalogEntry
  item: SecretCatalogItem
  status?: SecretStatusItem
  draft: string
  busy: boolean
  onDraft: (id: string, value: string) => void
  onSave: (id: string) => void
  /** Present for OAuth→key exchange entries (the login runs on the vendor site). */
  login?: ApiKeyLoginProps
}

/** One API Key row: logo / name / paste field / state / (login) + save. */
export function ApiKeyRow({
  entry,
  item,
  status,
  draft,
  busy,
  onDraft,
  onSave,
  login,
}: ApiKeyRowProps): JSX.Element {
  const t = useT()
  const configured = status?.configured === true
  const current = login?.state?.state ?? 'unsigned'
  const signed = isSignedState(current)

  return (
    <article
      className="ds-cfg-table__row"
      role="row"
      data-account-row
      data-account-kind="apikey"
      data-account-id={item.id}
      data-account-auth-kind={entry.auth_kind}
      data-vault-ref={item.ref}
    >
      <div className="ds-cfg-table__id" role="cell">
        <ProviderLogo id={entry.logo_id} size={18} />
        <span className="ds-cfg-table__name" title={item.name}>
          {item.name}
        </span>
        <span className="ds-cfg-chip">{t('settings.account.apikey.kind')}</span>
      </div>

      <span
        className="ds-cfg-table__url"
        role="cell"
        style={{ display: 'flex', alignItems: 'center', gap: 6 }}
      >
        <input
          className="ds-cfg-input"
          type="password"
          data-account-apikey-input={item.id}
          aria-label={t('settings.account.apikey.inputLabelFor', { name: item.name })}
          placeholder={t('settings.account.apikey.placeholderFor', { name: item.name })}
          value={draft}
          onChange={(event) => onDraft(item.id, event.target.value)}
          style={{ flex: 1, minWidth: 0 }}
        />
        {configured && status?.masked ? (
          <span className="ds-cfg-mask" data-account-apikey-mask={item.id}>
            {status.masked}
          </span>
        ) : null}
      </span>

      <div className="ds-cfg-table__status" role="cell">
        <span className={`ds-cfg-status ds-cfg-status--${configured ? 'ok' : 'idle'}`}>
          {configured
            ? t('settings.account.apikey.configured')
            : t('settings.account.apikey.missing')}
        </span>
        <span className="ds-cfg-chip" data-account-risk-chip="official">
          {t('settings.account.risk.official')}
        </span>
      </div>

      <div className="ds-cfg-table__acts" role="cell">
        {login !== undefined ? (
          <button
            type="button"
            className="ds-cfg-btn"
            data-account-login
            disabled={login.busy}
            onClick={() => login.onLogin(entry.id)}
          >
            {signed ? t('settings.account.refresh') : t('settings.account.login')}
          </button>
        ) : null}
        <button
          type="button"
          className="ds-cfg-btn ds-cfg-btn--primary"
          data-account-apikey-save={item.id}
          disabled={busy || draft.trim() === ''}
          onClick={() => onSave(item.id)}
        >
          {t('settings.account.apikey.save')}
        </button>
      </div>
    </article>
  )
}

function AccountTableHead(): JSX.Element {
  const t = useT()
  return (
    <div className="ds-cfg-table__head" role="row">
      <span role="columnheader">{t('settings.account.col.name')}</span>
      <span role="columnheader">{t('settings.account.col.meta')}</span>
      <span role="columnheader">{t('settings.account.col.status')}</span>
      <span role="columnheader">{t('settings.account.col.actions')}</span>
    </div>
  )
}

/**
 * 计量口径三行：只有「未接入读数 / 按 Key 计量 / 按账号计量」三种说法。
 * 后端没有账单或配额端点（只有 `GET /sessions/{id}/usage` 的实测用量），
 * 所以这里不出现百分比、金额或剩余量。
 */
const METER_ROWS: readonly {
  id: 'subscription' | 'search' | 'image'
  labelKey: MessageKey
  valueKey: MessageKey
}[] = [
  { id: 'subscription', labelKey: 'settings.kv.meter.subscription', valueKey: 'settings.kv.meter.unmetered' },
  { id: 'search', labelKey: 'settings.kv.meter.search', valueKey: 'settings.kv.meter.byKey' },
  { id: 'image', labelKey: 'settings.kv.meter.image', valueKey: 'settings.kv.meter.byAccount' },
]

export function AccountTab(): JSX.Element {
  const t = useT()
  const [entries, setEntries] = useState<ProviderCatalogEntry[]>([])
  const [oauthDetail, setOauthDetail] = useState<Record<string, OAuthProviderRecord>>({})
  const [sources, setSources] = useState<Record<string, CliSourceRecord>>({})
  /** Action labels are backend copy for the read button; empty falls back to i18n. */
  const [cliLabels, setCliLabels] = useState<{ actionLabel: string; actionLabelLoggedIn: string }>({
    actionLabel: '',
    actionLabelLoggedIn: '',
  })
  const [secretCatalog, setSecretCatalog] = useState<SecretCatalogItem[]>([])
  const [secretStatus, setSecretStatus] = useState<Record<string, SecretStatusItem>>({})
  const [states, setStates] = useState<Record<string, OAuthStartRecord>>({})
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  // Per-entry acknowledgement; absent = false, so every guarded entry starts disabled (B-D7).
  const [consent, setConsent] = useState<Record<string, boolean>>({})
  const [busy, setBusy] = useState('')
  const [error, setError] = useState<UiError | null>(null)
  const pollTimers = useRef<Record<string, number>>({})
  const mountedRef = useRef(true)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      for (const id of Object.values(pollTimers.current)) {
        window.clearTimeout(id as number)
      }
      pollTimers.current = {}
    }
  }, [])

  const load = useCallback(async () => {
    try {
      const [catalog, oauthProviders, scan, items, secrets] = await Promise.all([
        fetchProviderCatalog(),
        fetchOauthProviders(),
        fetchCliSources(),
        fetchSecretCatalog(),
        fetchSecrets(),
      ])
      const view = buildAccountView(catalog, items)
      setEntries(catalog)
      // Detail only: flow + vendor-terms note. The list itself is the catalog.
      setOauthDetail(
        Object.fromEntries(
          oauthProviders.filter((item) => item.supported).map((item) => [item.provider, item])
        )
      )
      setSources(
        Object.fromEntries(
          scan.sources.filter((item) => item.supported).map((item) => [item.source, item])
        )
      )
      setCliLabels({
        actionLabel: scan.actionLabel,
        actionLabelLoggedIn: scan.actionLabelLoggedIn,
      })
      setSecretCatalog(items)
      setSecretStatus(Object.fromEntries(secrets.map((item) => [item.id, item])))
      const loginIds = view.loginIds
      const pairs = await Promise.all(
        loginIds.map(async (id) => [id, await fetchOauthStatus(id)] as const)
      )
      setStates(Object.fromEntries(pairs))
      setError(null)
    } catch (exc) {
      setError(toUiError(exc))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  function setAccepted(key: string, accepted: boolean): void {
    setConsent((prev) => ({ ...prev, [key]: accepted }))
  }

  async function pollStatus(provider: string, attempt = 0): Promise<void> {
    try {
      const next = await fetchOauthStatus(provider)
      if (!mountedRef.current) return
      setStates((prev: Record<string, OAuthStartRecord>) => {
        const current = prev[provider]
        return current ? { ...prev, [provider]: { ...current, ...next } } : prev
      })
      if (next.state === 'pending' && attempt < 150) {
        pollTimers.current[provider] = window.setTimeout(() => {
          void pollStatus(provider, attempt + 1)
        }, 2000)
      }
    } catch (exc) {
      if (mountedRef.current) setError(toUiError(exc))
    }
  }

  async function onLogin(provider: string): Promise<void> {
    const guarded = entries.some(
      (item) => oauthLoginId(item) === provider && surfaceRequiresAck(item.surface)
    )
    if (guarded && consent[`oauth:${provider}`] !== true) {
      setError({
        code: 'OAUTH_RISK_UNCONFIRMED',
        message: t('settings.account.risk.locked'),
        status: 0,
        hint: '',
      })
      return
    }
    const existing = pollTimers.current[provider]
    if (existing !== undefined) {
      window.clearTimeout(existing)
      delete pollTimers.current[provider]
    }
    setBusy(provider)
    try {
      // The visible checkbox is the gate; the backend still gets an explicit accept.
      const started = await startOauth(provider, true)
      setStates((prev) => ({ ...prev, [provider]: started }))
      setError(null)
      if (started.state === 'pending') {
        void pollStatus(provider)
      }
    } catch (exc) {
      setError(toUiError(exc))
    } finally {
      setBusy('')
    }
  }

  async function onImport(source: string): Promise<void> {
    if (consent[`cli:${source}`] !== true) {
      setError({
        code: 'CONFIRM_REQUIRED',
        message: t('settings.account.risk.locked'),
        status: 0,
        hint: '',
      })
      return
    }
    setBusy(source)
    try {
      await importCliSource(source, true)
      await load()
    } catch (exc) {
      setError(toUiError(exc))
    } finally {
      setBusy('')
    }
  }

  async function onSaveKey(id: string): Promise<void> {
    const value = (drafts[id] ?? '').trim()
    if (value === '') return
    setBusy(`secret:${id}`)
    try {
      await saveSecret(id, value)
      setDrafts((prev) => ({ ...prev, [id]: '' }))
      await load()
    } catch (exc) {
      setError(toUiError(exc))
    } finally {
      setBusy('')
    }
  }

  const view = buildAccountView(entries, secretCatalog)
  const total = view.subscription.length + view.officialCli.length + view.apiKeys.length

  return (
    <div className="ds-cfg-page ds-cfg-page--account" data-pane="account">
      <div className="ds-cfg-toolrow">
        <div className="ds-cfg-toolrow__title">
          <h2>{t('settings.account.title')}</h2>
          <span className="ds-cfg-count">{total}</span>
          <span className="ds-cfg-hint">{t('settings.account.hint')}</span>
        </div>
      </div>

      <ErrorBanner error={error} />

      <p className="ds-cfg-risk__lede" data-account-risk-summary>
        {t('settings.account.risk.summary')}
      </p>

      <section className="ds-cfg-sec ds-cfg-sec--account" data-ds="account-group" data-group="oauth">
        <header className="ds-cfg-head">
          <div className="ds-cfg-head__titles">
            <h2>{t('settings.account.group.oauth')}</h2>
            <span className="ds-cfg-count">{view.subscription.length}</span>
          </div>
          <p className="ds-cfg-hint">{t('settings.account.group.oauth.hint')}</p>
        </header>
        <div
          className="ds-cfg-table ds-cfg-table--account"
          role="table"
          aria-label={t('settings.account.group.oauth')}
        >
          <AccountTableHead />
          {view.subscription.length === 0 ? (
            <p className="ds-cfg-empty">{t('settings.account.empty')}</p>
          ) : (
            view.subscription.map((entry) => {
              const provider = oauthLoginId(entry)
              return (
                <OAuthRow
                  key={`${entry.id}:${entry.auth_kind}`}
                  entry={entry}
                  flow={oauthDetail[provider]?.flow ?? ''}
                  riskNote={oauthDetail[provider]?.risk_note ?? ''}
                  state={states[provider]}
                  busy={busy === provider}
                  riskAccepted={consent[`oauth:${provider}`] === true}
                  onRiskAccepted={(accepted) => setAccepted(`oauth:${provider}`, accepted)}
                  onLogin={(id) => void onLogin(id)}
                />
              )
            })
          )}
        </div>
      </section>

      <section className="ds-cfg-sec ds-cfg-sec--account" data-ds="account-group" data-group="cli">
        <header className="ds-cfg-head">
          <div className="ds-cfg-head__titles">
            <h2>{t('settings.account.group.cli')}</h2>
            <span className="ds-cfg-count">{view.officialCli.length}</span>
            <span className="ds-cfg-chip">{t('settings.account.risk.confirm')}</span>
          </div>
          <p className="ds-cfg-hint">{t('settings.account.group.cli.hint')}</p>
        </header>
        <div
          className="ds-cfg-table ds-cfg-table--account"
          role="table"
          aria-label={t('settings.account.group.cli')}
        >
          <AccountTableHead />
          {view.officialCli.length === 0 ? (
            <p className="ds-cfg-empty">{t('settings.account.empty')}</p>
          ) : (
            view.officialCli.map((entry) => {
              const sourceId = entry.cli_source !== '' ? entry.cli_source : entry.id
              return (
                <CliRow
                  key={`${entry.id}:${entry.auth_kind}`}
                  entry={entry}
                  source={sources[sourceId]}
                  busy={busy === sourceId}
                  riskAccepted={consent[`cli:${sourceId}`] === true}
                  onRiskAccepted={(accepted) => setAccepted(`cli:${sourceId}`, accepted)}
                  onImport={(source) => void onImport(source)}
                  actionLabel={cliLabels.actionLabel}
                  actionLabelLoggedIn={cliLabels.actionLabelLoggedIn}
                />
              )
            })
          )}
        </div>
      </section>

      <section className="ds-cfg-sec ds-cfg-sec--account" data-ds="account-group" data-group="apikey">
        <header className="ds-cfg-head">
          <div className="ds-cfg-head__titles">
            <h2>{t('settings.account.group.apikey')}</h2>
            <span className="ds-cfg-count">{view.apiKeys.length}</span>
          </div>
          <p className="ds-cfg-hint">{t('settings.account.group.apikey.hint')}</p>
        </header>
        <div
          className="ds-cfg-table ds-cfg-table--account"
          role="table"
          aria-label={t('settings.account.group.apikey')}
        >
          <AccountTableHead />
          {view.apiKeys.length === 0 ? (
            <p className="ds-cfg-empty">{t('settings.account.empty')}</p>
          ) : (
            view.apiKeys.map(({ entry, item }) => {
              const loginProvider = oauthLoginId(entry)
              return (
                <ApiKeyRow
                  key={`${entry.id}:${entry.auth_kind}`}
                  entry={entry}
                  item={item}
                  status={secretStatus[item.id]}
                  draft={drafts[item.id] ?? ''}
                  busy={busy === `secret:${item.id}`}
                  onDraft={(id, value) => setDrafts((prev) => ({ ...prev, [id]: value }))}
                  onSave={(id) => void onSaveKey(id)}
                  login={
                    entry.auth_kind === 'oauth'
                      ? {
                          flow: oauthDetail[loginProvider]?.flow ?? '',
                          state: states[loginProvider],
                          busy: busy === loginProvider,
                          onLogin: (id) => void onLogin(id),
                        }
                      : undefined
                  }
                />
              )
            })
          )}
        </div>
        {view.hiddenApiKeyCount > 0 ? (
          <p className="ds-cfg-hint" data-account-apikey-note>
            {t('settings.account.apikey.otherNote', { count: view.hiddenApiKeyCount })}
          </p>
        ) : null}
      </section>

      <section className="ds-cfg-sec ds-cfg-sec--account" data-account-metering>
        <header className="ds-cfg-head">
          <div className="ds-cfg-head__titles">
            <h2>{t('settings.kv.meter.title')}</h2>
          </div>
          <p className="ds-cfg-hint">{t('settings.kv.meter.hint')}</p>
        </header>
        {METER_ROWS.map((row) => (
          <div className="ds-cfg-row" key={row.labelKey} data-meter-row={row.id}>
            <div>
              <p className="ds-cfg-row__label">{t(row.labelKey)}</p>
            </div>
            <span className="ds-cfg-chip ds-cfg-chip--mono">{t(row.valueKey)}</span>
          </div>
        ))}
      </section>

      <p className="ds-cfg-hint" data-account-unsupported-note>
        {t('settings.account.unsupported.note')}
      </p>
    </div>
  )
}
