/** 配置中心 · 账号与登录（od-10）。 */

import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import { fetchCliSources, fetchOauthProviders, fetchOauthStatus, importCliSource, startOauth } from './settingsApi'
import type { CliSourceRecord, OAuthProviderRecord, OAuthStatusRecord } from './settingsApi'
import { ErrorBanner, SectionHead, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'

export function AccountTab(): JSX.Element {
  const t = useT()
  const [providers, setProviders] = useState<OAuthProviderRecord[]>([])
  const [states, setStates] = useState<Record<string, OAuthStatusRecord>>({})
  const [sources, setSources] = useState<CliSourceRecord[]>([])
  const [busy, setBusy] = useState('')
  const [error, setError] = useState<UiError | null>(null)

  const load = useCallback(async () => {
    try {
      const [list, cli] = await Promise.all([fetchOauthProviders(), fetchCliSources()])
      setProviders(list.filter((item) => item.supported))
      setSources(cli)
      const pairs = await Promise.all(
        list.filter((item) => item.supported).map(async (item) => [item.provider, await fetchOauthStatus(item.provider)] as const)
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

  async function onLogin(provider: string): Promise<void> {
    setBusy(provider)
    try {
      const started = await startOauth(provider)
      setStates((prev) => ({ ...prev, [provider]: started }))
    } catch (exc) {
      setError(toUiError(exc))
    } finally {
      setBusy('')
    }
  }

  async function onImport(source: string): Promise<void> {
    setBusy(source)
    try {
      await importCliSource(source)
      await load()
    } catch (exc) {
      setError(toUiError(exc))
    } finally {
      setBusy('')
    }
  }

  const CLI_LABEL: Record<string, string> = {
    codex: 'Codex CLI',
    qwen: 'Qwen CLI',
    hermes: 'Hermes',
    claude: 'Claude Code',
    gemini: 'Gemini CLI',
    gh: 'GitHub CLI',
    cursor: 'Cursor',
    windsurf: 'Windsurf',
  }

  function cliLabel(source: string): string {
    return CLI_LABEL[source] ?? source
  }

  function cliStatusLabel(status: string): string {
    if (status === 'ok') return t('settings.account.cli.ok')
    if (status === 'unreadable') return t('settings.account.cli.unreadable')
    if (status === 'partial') return t('settings.account.cli.partial')
    return t('settings.account.cli.missing')
  }

  function stateLabel(state: string): string {
    if (state === 'signed') return t('settings.account.state.signed')
    if (state === 'expiring') return t('settings.account.state.expiring')
    if (state === 'failed') return t('settings.account.state.failed')
    return t('settings.account.state.unsigned')
  }

  return (
    <div className="ds-cfg-pane" data-pane="account">
      <SectionHead eyebrow={t('settings.center')} title={t('settings.account.title')} hint={t('settings.account.hint')} />
      {error ? <ErrorBanner error={error} /> : null}

      <section className="ds-cfg-block" data-ds="account-group" data-group="oauth">
        <h3 className="ds-cfg-block__title">{t('settings.account.group.oauth')}</h3>
        <div className="ds-cfg-table" role="table">
          {providers.map((item) => {
            const state = states[item.provider]
            const signed = state?.state === 'signed'
            return (
              <article className="ds-cfg-table__row" role="row" key={item.provider} data-account-row data-account-state={state?.state ?? 'unsigned'}>
                <div className="ds-cfg-table__id" role="cell">
                  <span className="ds-cfg-table__name">{item.label}</span>
                  <span className="ds-cfg-chip">{item.flow}</span>
                </div>
                <span className="ds-cfg-table__url" role="cell">{state?.provider_ready ? t('settings.account.ready') : '—'}</span>
                <div className="ds-cfg-table__status" role="cell">
                  <span className="ds-cfg-dot" data-state={signed ? 'ok' : 'idle'} />
                  <span>{stateLabel(state?.state ?? 'unsigned')}</span>
                </div>
                <div className="ds-cfg-table__acts" role="cell">
                  <button type="button" className="ds-btn" data-account-login disabled={busy === item.provider} onClick={() => void onLogin(item.provider)}>{signed ? t('settings.account.refresh') : t('settings.account.login')}</button>
                </div>
              </article>
            )
          })}
        </div>
      </section>

      <section className="ds-cfg-block" data-ds="account-group" data-group="cli">
        <h3 className="ds-cfg-block__title">{t('settings.account.group.cli')}</h3>
        <div className="ds-cfg-table" role="table">
          {sources.map((item) => (
            <article className="ds-cfg-table__row" role="row" key={item.source} data-account-row data-account-state={item.detected ? 'signed' : 'unsigned'}>
              <div className="ds-cfg-table__id" role="cell">
                <span className="ds-cfg-table__name">{cliLabel(item.source)}</span>
                <span className="ds-cfg-chip">{cliStatusLabel(item.status)}</span>
              </div>
              <span className="ds-cfg-table__url" role="cell">
                {item.entries.length > 0 ? t('settings.account.entries').replace('{count}', String(item.entries.length)) : '—'}
              </span>
              <div className="ds-cfg-table__status" role="cell">
                <span className="ds-cfg-dot" data-state={item.detected ? 'ok' : 'idle'} />
                <span>{item.detected ? t('settings.account.state.signed') : t('settings.account.state.unsigned')}</span>
              </div>
              <div className="ds-cfg-table__acts" role="cell">
                <button type="button" className="ds-btn" disabled={item.status !== 'ok' || busy === item.source} data-account-import onClick={() => void onImport(item.source)}>
                  {t('settings.account.import')}
                </button>
              </div>
            </article>
          ))}
        </div>
      </section>
    </div>
  )
}
