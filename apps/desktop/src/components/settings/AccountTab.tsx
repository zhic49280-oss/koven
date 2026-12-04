/**
 * 配置中心 · 账号与登录（od-10）。
 *
 * 两组卡片：订阅登录（OAuth）与本机登录态（CLI 导入）。行网格与模型页同一套
 * ds-cfg-* 间距；flow 枚举只以「设备码 / 本地回环」出现，不暴露原始值。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import { fetchCliSources, fetchOauthProviders, fetchOauthStatus, importCliSource, startOauth } from './settingsApi'
import type { CliSourceRecord, OAuthProviderRecord, OAuthStartRecord } from './settingsApi'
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

/** 复用 assets/providers 里已有的真图标；其余交给 ProviderLogo 的两字缩写兜底。 */
const OAUTH_LOGO_ID: Record<string, string> = {
  minimax: 'minimax-cn',
}

export function oauthLogoId(provider: string): string {
  return OAUTH_LOGO_ID[provider] ?? provider
}

const CLI_LABEL: Record<string, string> = {
  codex: 'Codex CLI',
  qwen: 'Qwen Code',
  hermes: 'Hermes Agent',
  claude: 'Claude Code',
  gemini: 'Gemini CLI',
  gh: 'GitHub CLI',
  cursor: 'Cursor',
  windsurf: 'Windsurf',
}

const CLI_LOGO_ID: Record<string, string> = {
  codex: 'openai',
  qwen: 'dashscope-qwen',
  claude: 'anthropic',
  gemini: 'gemini',
}

export function cliLabel(source: string): string {
  return CLI_LABEL[source] ?? source
}

export function cliLogoId(source: string): string {
  return CLI_LOGO_ID[source] ?? source
}

export function cliStatusLabelKey(status: string): string {
  if (status === 'ok') return 'settings.account.cli.ok'
  if (status === 'unreadable') return 'settings.account.cli.unreadable'
  if (status === 'partial') return 'settings.account.cli.partial'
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

export interface OAuthRowProps {
  provider: OAuthProviderRecord
  state?: OAuthStartRecord
  busy: boolean
  /** 默认 false：未勾选风险确认前登录按钮保持禁用（B-D7）。 */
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

  return (
    <>
      <article
        className="ds-cfg-table__row"
        role="row"
        data-account-row
        data-account-kind="oauth"
        data-account-id={provider.provider}
        data-account-state={current}
      >
        <div className="ds-cfg-table__id" role="cell">
          <ProviderLogo id={oauthLogoId(provider.provider)} size={18} />
          <span className="ds-cfg-table__name" title={provider.label}>
            {provider.label}
          </span>
          <span className="ds-cfg-chip">{t(accountFlowLabelKey(provider.flow) as never)}</span>
          {state?.provider_ready && !signed ? (
            <span className="ds-cfg-tag">{t('settings.account.ready')}</span>
          ) : null}
        </div>

        <span className="ds-cfg-table__url" role="cell" title={meta}>
          {meta}
        </span>

        <div className="ds-cfg-table__status" role="cell">
          <span className={`ds-cfg-status ds-cfg-status--${oauthStateTone(current)}`}>
            {t(oauthStateLabelKey(current) as never)}
          </span>
        </div>

        <div className="ds-cfg-table__acts" role="cell">
          <button
            type="button"
            className={`ds-cfg-btn${signed ? '' : ' ds-cfg-btn--primary'}`}
            data-account-login
            disabled={busy || !riskAccepted}
            title={riskAccepted ? undefined : t('settings.account.risk.locked')}
            onClick={() => onLogin(provider.provider)}
          >
            {signed ? t('settings.account.refresh') : t('settings.account.login')}
          </button>
        </div>
      </article>

      <div
        className="ds-cfg-risk"
        role="note"
        data-account-risk={provider.provider}
        data-risk-accepted={riskAccepted ? 'true' : 'false'}
      >
        <span className="ds-cfg-risk__label">{t('settings.account.risk.title')}</span>
        <p className="ds-cfg-risk__text" data-risk-note>
          {riskNote}
        </p>
        <label className="ds-cfg-risk__ack">
          <input
            type="checkbox"
            data-account-consent={provider.provider}
            checked={riskAccepted}
            onChange={(event) => onRiskAccepted(event.target.checked)}
          />
          <span>{t('settings.account.risk.ack')}</span>
        </label>
      </div>
    </>
  )
}

export interface CliRowProps {
  source: CliSourceRecord
  busy: boolean
  /** 默认 false：未勾选风险确认前导入按钮保持禁用（B-D7）。 */
  riskAccepted: boolean
  onRiskAccepted: (accepted: boolean) => void
  onImport: (source: string) => void
}

/** 一行本机登录态：图标 / 名称 / 可用性徽章 / 条目与到期时间 / 状态 / 导入。 */
export function CliRow({
  source,
  busy,
  riskAccepted,
  onRiskAccepted,
  onImport,
}: CliRowProps): JSX.Element {
  const t = useT()
  const first = source.entries[0]
  const meta =
    source.entries.length > 0
      ? [
          t('settings.account.entries', { count: source.entries.length }),
          first !== undefined ? first.expires_at : '',
        ]
          .filter((part) => part !== '')
          .join(' · ')
      : '—'
  const riskNote = source.risk_note || t('settings.account.risk.unknown')

  return (
    <>
      <article
        className="ds-cfg-table__row"
        role="row"
        data-account-row
        data-account-kind="cli"
        data-account-id={source.source}
        data-account-state={source.detected ? 'signed' : 'unsigned'}
      >
        <div className="ds-cfg-table__id" role="cell">
          <ProviderLogo id={cliLogoId(source.source)} size={18} />
          <span className="ds-cfg-table__name" title={cliLabel(source.source)}>
            {cliLabel(source.source)}
          </span>
          <span className="ds-cfg-chip">{t(cliStatusLabelKey(source.status) as never)}</span>
        </div>

        <span className="ds-cfg-table__url" role="cell" title={meta}>
          {meta}
        </span>

        <div className="ds-cfg-table__status" role="cell">
          <span className={`ds-cfg-status ds-cfg-status--${source.detected ? 'ok' : 'idle'}`}>
            {source.detected ? t('settings.account.state.signed') : t('settings.account.state.unsigned')}
          </span>
        </div>

        <div className="ds-cfg-table__acts" role="cell">
          <button
            type="button"
            className="ds-cfg-btn"
            data-account-import
            disabled={source.status !== 'ok' || busy || !riskAccepted}
            title={riskAccepted ? undefined : t('settings.account.risk.locked')}
            onClick={() => onImport(source.source)}
          >
            {t('settings.account.import')}
          </button>
        </div>
      </article>

      <div
        className="ds-cfg-risk"
        role="note"
        data-account-risk={source.source}
        data-risk-accepted={riskAccepted ? 'true' : 'false'}
      >
        <span className="ds-cfg-risk__label">{t('settings.account.risk.title')}</span>
        <p className="ds-cfg-risk__text" data-risk-note>
          {riskNote}
        </p>
        <label className="ds-cfg-risk__ack">
          <input
            type="checkbox"
            data-account-consent={source.source}
            checked={riskAccepted}
            onChange={(event) => onRiskAccepted(event.target.checked)}
          />
          <span>{t('settings.account.risk.ack')}</span>
        </label>
      </div>
    </>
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
  const [cliRiskNote, setCliRiskNote] = useState('')
  // Per-entry acknowledgement; absent = false, so every entry starts disabled (B-D7).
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
      const [list, cli] = await Promise.all([fetchOauthProviders(), fetchCliSources()])
      const supported = list.filter((item) => item.supported)
      setProviders(supported)
      setSources(cli.sources)
      setCliRiskNote(cli.riskNote)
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
    if (consent[`oauth:${provider}`] !== true) {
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

  return (
    <div className="ds-cfg-page ds-cfg-page--account" data-pane="account">
      <div className="ds-cfg-toolrow">
        <div className="ds-cfg-toolrow__title">
          <h2>{t('settings.account.title')}</h2>
          <span className="ds-cfg-count">{providers.length + sources.length}</span>
          <span className="ds-cfg-hint">{t('settings.account.hint')}</span>
        </div>
      </div>

      <ErrorBanner error={error} />

      <section className="ds-cfg-sec ds-cfg-sec--account" data-ds="account-group" data-group="oauth">
        <header className="ds-cfg-head">
          <div className="ds-cfg-head__titles">
            <h2>{t('settings.account.group.oauth')}</h2>
            <span className="ds-cfg-count">{providers.length}</span>
          </div>
          <p className="ds-cfg-hint">{t('settings.account.group.oauth.hint')}</p>
        </header>
        <p className="ds-cfg-risk__lede" data-account-risk-lede>
          {t('settings.account.risk.lede')}
        </p>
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
            <h2>{t('settings.account.group.cli')}</h2>
            <span className="ds-cfg-count">{sources.length}</span>
          </div>
          <p className="ds-cfg-hint">{t('settings.account.group.cli.hint')}</p>
        </header>
        {cliRiskNote ? (
          <p className="ds-cfg-risk__lede" data-cli-risk-note>
            {cliRiskNote}
          </p>
        ) : null}
        <div
          className="ds-cfg-table ds-cfg-table--account"
          role="table"
          aria-label={t('settings.account.group.cli')}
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
              />
            ))
          )}
        </div>
      </section>
    </div>
  )
}
