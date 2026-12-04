/**
 * 配置中心 · 账号与登录（od-10）。
 *
 * 三组卡片，语义与 Hermes 设置页一致：订阅登录（官方 OAuth）→ 官方 CLI 登录
 * （先在本机终端登录，再让 Koven 调用）→ API Key（官网直接粘贴）。
 * 风险说明只在页面顶部出现一次，行内只保留「官方授权 / 需确认」chip 与紧凑确认；
 * flow 枚举只以「设备码 / 本地回环」出现，不暴露原始值。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import {
  fetchCliSources,
  fetchOauthProviders,
  fetchOauthStatus,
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
  SecretCatalogItem,
  SecretStatusItem,
} from './settingsApi'
import { ProviderLogo } from './ProviderLogo'
import { ErrorBanner, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'

/** OAuth 流程的展示文案：界面不出现 device_code / loopback_pkce 原始值。 */
export function accountFlowLabelKey(flow: string): string {
  switch (flow) {
    case 'device_code':
      return 'settings.account.flow.device_code'
    case 'loopback_pkce':
      return 'settings.account.flow.loopback_pkce'
    case 'unsupported':
    default:
      return 'settings.account.flow.unsupported'
  }
}

/**
 * 复用 assets/providers 里已有的真图标；其余交给 ProviderLogo 的两字缩写兜底。
 * hermes.png 是本机 Hermes 官方头像（160×160），构建期随其它品牌图一起打包。
 */
const OAUTH_LOGO_ID: Record<string, string> = {
  minimax: 'minimax-cn',
  hermes: 'hermes',
}

export function oauthLogoId(provider: string): string {
  return OAUTH_LOGO_ID[provider] ?? provider
}

/** 来源 id → 已打包的品牌图 id；没有映射的走两字缩写兜底。 */
const CLI_LOGO_ID: Record<string, string> = {
  codex: 'openai',
  qwen: 'dashscope-qwen',
  anthropic: 'anthropic',
  claude: 'anthropic',
  gemini: 'gemini',
}

/** 名称以接口下发的 `label` 为准；缺字段时退回来源 id，不臆造产品名。 */
export function cliLabel(source: CliSourceRecord): string {
  return source.label !== '' ? source.label : source.source
}

export function cliLogoId(source: string): string {
  return CLI_LOGO_ID[source] ?? source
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

/** OpenRouter 的登录只是官网授权换回普通 API Key，不属于「复用订阅」风险。 */
export const OPENROUTER_PROVIDER = 'openrouter'

/**
 * OpenRouter 登录与「API Key」粘贴共用这一条保险库记录：OAuth 落地时后端同时写
 * `openrouter:api_key` 与 `cred:provider:openrouter`，粘贴入口写后者。
 */
export const OPENROUTER_VAULT_REF = 'cred:provider:openrouter'

export function oauthRiskAckRequired(provider: string): boolean {
  return provider !== OPENROUTER_PROVIDER
}

export function oauthRiskLabelKey(provider: string): string {
  return oauthRiskAckRequired(provider)
    ? 'settings.account.risk.confirm'
    : 'settings.account.risk.official'
}

/** 订阅/API Key 两个入口共用同一保险库条目，界面据此显示同一个 ref。 */
export function vaultRefForSecret(secretId: string): string {
  return secretId === OPENROUTER_PROVIDER
    ? OPENROUTER_VAULT_REF
    : `cred:provider:${secretId}`
}

export interface OAuthRowProps {
  provider: OAuthProviderRecord
  state?: OAuthStartRecord
  busy: boolean
  /** 默认 false：需确认的来源在勾选前登录按钮保持禁用（B-D7）。 */
  riskAccepted: boolean
  onRiskAccepted: (accepted: boolean) => void
  onLogin: (provider: string) => void
}

/** 一行订阅登录：图标 / 名称 / 流程徽章 / 设备码或就绪提示 / 状态 / 登录。 */
export function OAuthRow({
  provider,
  state,
  busy,
  riskAccepted,
  onRiskAccepted,
  onLogin,
}: OAuthRowProps): JSX.Element {
  const t = useT()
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
  const riskNote = provider.risk_note || t('settings.account.risk.unknown')
  const ackRequired = oauthRiskAckRequired(provider.provider)

  return (
    <article
      className="ds-cfg-table__row"
      role="row"
      data-account-row
      data-account-kind="oauth"
      data-account-id={provider.provider}
      data-account-state={current}
      data-vault-ref={provider.provider === OPENROUTER_PROVIDER ? OPENROUTER_VAULT_REF : undefined}
    >
      <div className="ds-cfg-table__id" role="cell">
        <ProviderLogo id={oauthLogoId(provider.provider)} size={18} />
        <span className="ds-cfg-table__name" title={provider.label}>
          {provider.label}
        </span>
        <span className="ds-cfg-chip">{t(accountFlowLabelKey(provider.flow) as never)}</span>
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
          title={ackRequired ? riskNote : t('settings.account.risk.official')}
        >
          {t(oauthRiskLabelKey(provider.provider) as never)}
        </span>
      </div>

      <div className="ds-cfg-table__acts" role="cell">
        {ackRequired ? (
          <label
            className="ds-cfg-chip"
            data-account-ack={provider.provider}
            data-risk-accepted={riskAccepted ? 'true' : 'false'}
            style={{ cursor: 'pointer', gap: 4 }}
            title={t('settings.account.risk.ackShort')}
          >
            <input
              type="checkbox"
              data-account-consent={provider.provider}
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
          onClick={() => onLogin(provider.provider)}
        >
          {signed ? t('settings.account.refresh') : t('settings.account.login')}
        </button>
      </div>
    </article>
  )
}

export interface CliRowProps {
  source: CliSourceRecord
  busy: boolean
  /** 默认 false：未勾选确认前读取按钮保持禁用（B-D7）。 */
  riskAccepted: boolean
  onRiskAccepted: (accepted: boolean) => void
  onImport: (source: string) => void
  /** 接口下发的行动作名（`读取` / `已登录`）；缺字段时按 `已登录` 语义兜底。 */
  actionLabel?: string
  actionLabelLoggedIn?: string
}

/** 一行官方 CLI：图标 / 名称 / 事实型登录提示 / 状态 / 读取。 */
export function CliRow({
  source,
  busy,
  riskAccepted,
  onRiskAccepted,
  onImport,
  actionLabel = '',
  actionLabelLoggedIn = '',
}: CliRowProps): JSX.Element {
  const t = useT()
  const first = source.entries[0]
  const supported = source.supported !== false
  const entriesMeta =
    source.entries.length > 0
      ? [
          t('settings.account.entries', { count: source.entries.length }),
          first !== undefined ? first.expires_at : '',
        ]
          .filter((part) => part !== '')
          .join(' · ')
      : ''
  // `how_to` 是后端给的事实说明（先在终端跑哪条命令）；不支持的来源只显示原因。
  const lead = supported
    ? source.how_to
    : source.unsupported_reason || t('settings.account.cli.unsupported')
  const meta =
    [lead, supported ? entriesMeta : ''].filter((part) => part !== '').join(' · ') || '—'
  const riskNote = source.risk_note || t('settings.account.risk.unknown')
  const buttonLabel = source.detected
    ? actionLabelLoggedIn || source.action_label_logged_in || t('settings.account.state.signed')
    : actionLabel || source.action_label || t('settings.account.import')

  return (
    <article
      className="ds-cfg-table__row"
      role="row"
      data-account-row
      data-account-kind="cli"
      data-account-id={source.source}
      data-account-state={source.detected ? 'signed' : 'unsigned'}
      data-account-supported={supported ? 'true' : 'false'}
    >
      <div className="ds-cfg-table__id" role="cell">
        <ProviderLogo id={cliLogoId(source.source)} size={18} />
        <span className="ds-cfg-table__name" title={cliLabel(source)}>
          {cliLabel(source)}
        </span>
        <span className="ds-cfg-chip">{t(cliStatusLabelKey(source.status) as never)}</span>
      </div>

      <span
        className="ds-cfg-table__url"
        role="cell"
        title={meta}
        data-account-cli-hint={supported && source.how_to !== '' ? source.how_to : undefined}
      >
        {meta}
      </span>

      <div className="ds-cfg-table__status" role="cell">
        <span className={`ds-cfg-status ds-cfg-status--${source.detected ? 'ok' : 'idle'}`}>
          {source.detected ? t('settings.account.state.signed') : t('settings.account.state.unsigned')}
        </span>
      </div>

      <div className="ds-cfg-table__acts" role="cell">
        {supported ? (
          <label
            className="ds-cfg-chip"
            data-account-ack={source.source}
            data-risk-accepted={riskAccepted ? 'true' : 'false'}
            style={{ cursor: 'pointer', gap: 4 }}
            title={riskNote}
          >
            <input
              type="checkbox"
              data-account-consent={source.source}
              checked={riskAccepted}
              onChange={(event) => onRiskAccepted(event.target.checked)}
              style={{ margin: 0 }}
            />
            <span>{t('settings.account.risk.ackShort')}</span>
          </label>
        ) : null}
        {supported ? (
          <button
            type="button"
            className="ds-cfg-btn"
            data-account-import
            disabled={source.status !== 'ok' || busy || !riskAccepted}
            title={!riskAccepted ? t('settings.account.risk.locked') : undefined}
            onClick={() => onImport(source.source)}
          >
            {buttonLabel}
          </button>
        ) : null}
      </div>
    </article>
  )
}

export interface ApiKeyRowProps {
  item: SecretCatalogItem
  status?: SecretStatusItem
  draft: string
  busy: boolean
  onDraft: (id: string, value: string) => void
  onSave: (id: string) => void
}

/** 一行 API Key：官网直接获取的 Key 粘贴入口，与订阅登录共用同一保险库条目。 */
export function ApiKeyRow({
  item,
  status,
  draft,
  busy,
  onDraft,
  onSave,
}: ApiKeyRowProps): JSX.Element {
  const t = useT()
  const configured = status?.configured === true
  const vaultRef = vaultRefForSecret(item.id)

  return (
    <article
      className="ds-cfg-table__row"
      role="row"
      data-account-row
      data-account-kind="apikey"
      data-account-id={item.id}
      data-vault-ref={vaultRef}
    >
      <div className="ds-cfg-table__id" role="cell">
        <ProviderLogo id={oauthLogoId(item.id)} size={18} />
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
          aria-label={t('settings.account.apikey.inputLabel')}
          placeholder={t('settings.account.apikey.placeholder')}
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

export function AccountTab(): JSX.Element {
  const t = useT()
  const [providers, setProviders] = useState<OAuthProviderRecord[]>([])
  const [states, setStates] = useState<Record<string, OAuthStartRecord>>({})
  const [sources, setSources] = useState<CliSourceRecord[]>([])
  /** 组标题与行动作名都由接口下发；缺字段时退回 i18n 文案。 */
  const [cliGroup, setCliGroup] = useState<{
    label: string
    actionLabel: string
    actionLabelLoggedIn: string
  }>({ label: '', actionLabel: '', actionLabelLoggedIn: '' })
  const [apiKeyItems, setApiKeyItems] = useState<SecretCatalogItem[]>([])
  const [secretStatus, setSecretStatus] = useState<Record<string, SecretStatusItem>>({})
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
      const [list, cli, catalog, secrets] = await Promise.all([
        fetchOauthProviders(),
        fetchCliSources(),
        fetchSecretCatalog(),
        fetchSecrets(),
      ])
      const supported = list.filter((item) => item.supported)
      setProviders(supported)
      setSources(cli.sources)
      setCliGroup({
        label: cli.groupLabel,
        actionLabel: cli.actionLabel,
        actionLabelLoggedIn: cli.actionLabelLoggedIn,
      })
      // Only OpenRouter has a real key-paste entry on this page; other model keys
      // stay in Tools so the two pages do not become duplicate key managers.
      setApiKeyItems(
        catalog.filter((item) => item.id === OPENROUTER_PROVIDER && item.via === 'api_key')
      )
      setSecretStatus(Object.fromEntries(secrets.map((item) => [item.id, item])))
      const pairs = await Promise.all(
        supported.map(
          async (item) => [item.provider, await fetchOauthStatus(item.provider)] as const
        )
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
    const ackRequired = oauthRiskAckRequired(provider)
    if (ackRequired && consent[`oauth:${provider}`] !== true) {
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
      // OpenRouter 是官网授权换 Key，无需额外的订阅风险确认；其余来源已逐项确认。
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

  // 组二的行由接口给（`group === 'official_cli'`）；不在三组语义里的来源后端不会再下发。
  const cliSources = sources

  return (
    <div className="ds-cfg-page ds-cfg-page--account" data-pane="account">
      <div className="ds-cfg-toolrow">
        <div className="ds-cfg-toolrow__title">
          <h2>{t('settings.account.title')}</h2>
          <span className="ds-cfg-count">{providers.length + cliSources.length + apiKeyItems.length}</span>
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
            <span className="ds-cfg-count">{providers.length}</span>
          </div>
          <p className="ds-cfg-hint">{t('settings.account.group.oauth.hint')}</p>
        </header>
        <div
          className="ds-cfg-table ds-cfg-table--account"
          role="table"
          aria-label={t('settings.account.group.oauth')}
        >
          <AccountTableHead />
          {providers.length === 0 ? (
            <p className="ds-cfg-empty">{t('settings.account.empty')}</p>
          ) : (
            providers.map((item) => (
              <OAuthRow
                key={item.provider}
                provider={item}
                state={states[item.provider]}
                busy={busy === item.provider}
                riskAccepted={consent[`oauth:${item.provider}`] === true}
                onRiskAccepted={(accepted) => setAccepted(`oauth:${item.provider}`, accepted)}
                onLogin={(provider) => void onLogin(provider)}
              />
            ))
          )}
        </div>
      </section>

      <section className="ds-cfg-sec ds-cfg-sec--account" data-ds="account-group" data-group="cli">
        <header className="ds-cfg-head">
          <div className="ds-cfg-head__titles">
            <h2>{cliGroup.label !== '' ? cliGroup.label : t('settings.account.group.cli')}</h2>
            <span className="ds-cfg-count">{sources.length}</span>
            <span className="ds-cfg-chip">{t('settings.account.risk.confirm')}</span>
          </div>
          <p className="ds-cfg-hint">{t('settings.account.group.cli.hint')}</p>
        </header>
        <div
          className="ds-cfg-table ds-cfg-table--account"
          role="table"
          aria-label={cliGroup.label !== '' ? cliGroup.label : t('settings.account.group.cli')}
        >
          <AccountTableHead />
          {sources.length === 0 ? (
            <p className="ds-cfg-empty">{t('settings.account.empty')}</p>
          ) : (
            sources.map((item) => (
              <CliRow
                key={item.source}
                source={item}
                busy={busy === item.source}
                riskAccepted={consent[`cli:${item.source}`] === true}
                onRiskAccepted={(accepted) => setAccepted(`cli:${item.source}`, accepted)}
                onImport={(source) => void onImport(source)}
                actionLabel={cliGroup.actionLabel}
                actionLabelLoggedIn={cliGroup.actionLabelLoggedIn}
              />
            ))
          )}
        </div>
      </section>

      <section className="ds-cfg-sec ds-cfg-sec--account" data-ds="account-group" data-group="apikey">
        <header className="ds-cfg-head">
          <div className="ds-cfg-head__titles">
            <h2>{t('settings.account.group.apikey')}</h2>
            <span className="ds-cfg-count">{apiKeyItems.length}</span>
          </div>
          <p className="ds-cfg-hint">{t('settings.account.group.apikey.hint')}</p>
        </header>
        <div
          className="ds-cfg-table ds-cfg-table--account"
          role="table"
          aria-label={t('settings.account.group.apikey')}
        >
          <AccountTableHead />
          {apiKeyItems.length === 0 ? (
            <p className="ds-cfg-empty">{t('settings.account.empty')}</p>
          ) : (
            apiKeyItems.map((item) => (
              <ApiKeyRow
                key={item.id}
                item={item}
                status={secretStatus[item.id]}
                draft={drafts[item.id] ?? ''}
                busy={busy === `secret:${item.id}`}
                onDraft={(id, value) => setDrafts((prev) => ({ ...prev, [id]: value }))}
                onSave={(id) => void onSaveKey(id)}
              />
            ))
          )}
        </div>
      </section>
    </div>
  )
}
