/**
 * 账号与登录页（od-10）重排后的行为测试（SSR，不依赖 jsdom）。
 *
 * 覆盖两组卡片、行网格、flow 枚举翻译（不出现 device_code / loopback_pkce）、
 * 真图标与 monogram 兜底，以及登录 / 导入按钮的可用性。
 */

import { describe, expect, it } from 'vitest'
import type { JSX } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import type { CliSourceRecord, OAuthProviderRecord, OAuthStartRecord } from './settingsApi'
import {
  CliRow,
  OAuthRow,
  accountFlowLabelKey,
  cliLogoId,
  isSignedState,
  oauthLogoId,
  oauthStateLabelKey,
} from './AccountTab'

function oauthProvider(overrides: Partial<OAuthProviderRecord> = {}): OAuthProviderRecord {
  return {
    provider: 'nous',
    label: 'Nous Portal',
    flow: 'device_code',
    supported: true,
    reason: '',
    risk_note: '复用订阅账号可能违反 Nous Research 服务条款，风险由你自行承担。',
    ...overrides,
  }
}

function oauthState(overrides: Partial<OAuthStartRecord> = {}): OAuthStartRecord {
  return {
    provider: 'nous',
    label: 'Nous Portal',
    flow: 'device_code',
    state: 'unsigned',
    supported: true,
    provider_ready: true,
    ...overrides,
  }
}

function cliSource(overrides: Partial<CliSourceRecord> = {}): CliSourceRecord {
  return {
    source: 'codex',
    detected: true,
    status: 'ok',
    entries: [{ name: 'access_token', kind: 'oauth', expires_at: '2026-12-20T10:00:00Z' }],
    risk_note: '复用 Codex/ChatGPT 订阅登录态可能违反 OpenAI 服务条款。',
    ...overrides,
  }
}

function render(node: JSX.Element, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

function buttonTag(html: string, marker: string): string {
  const index = html.indexOf(marker)
  if (index < 0) return ''
  return html.slice(html.lastIndexOf('<button', index), html.indexOf('>', index) + 1)
}

describe('OAuthRow', () => {
  it('renders logo, name, translated flow badge and status', () => {
    const html = render(
      <OAuthRow provider={oauthProvider({ provider: 'xai', label: 'xAI Grok' })} state={oauthState({ provider: 'xai', label: 'xAI Grok' })} busy={false} riskAccepted onRiskAccepted={() => undefined} onLogin={() => undefined} />
    )
    expect(html).toContain('<img')
    expect(html).toContain('xAI Grok')
    expect(html).toContain('设备码')
    expect(html).toContain('已就绪')
    expect(html).toContain('未登录')
    expect(html).toContain('登录')
  })

  it('never prints the raw flow enum as visible text', () => {
    for (const flow of ['device_code', 'loopback_pkce']) {
      const html = render(
        <OAuthRow
          provider={oauthProvider({ flow })}
          state={oauthState({ flow })}
          busy={false}
          riskAccepted onRiskAccepted={() => undefined} onLogin={() => undefined}
        />
      )
      expect(html).not.toContain(`>${flow}<`)
    }
    expect(render(<OAuthRow provider={oauthProvider({ flow: 'loopback_pkce' })} busy={false} riskAccepted onRiskAccepted={() => undefined} onLogin={() => undefined} />)).toContain('本地回环')
  })

  it('shows the device code and verification uri once the flow starts', () => {
    const html = render(
      <OAuthRow
        provider={oauthProvider()}
        state={oauthState({ user_code: 'ABCD-1234', verification_uri: 'https://portal.nousresearch.com/device' })}
        busy={false}
        riskAccepted onRiskAccepted={() => undefined} onLogin={() => undefined}
      />
    )
    expect(html).toContain('ABCD-1234')
    expect(html).toContain('https://portal.nousresearch.com/device')
  })

  it('switches the action to refresh when signed in', () => {
    const html = render(
      <OAuthRow
        provider={oauthProvider()}
        state={oauthState({ state: 'signed' })}
        busy={false}
        riskAccepted onRiskAccepted={() => undefined} onLogin={() => undefined}
      />
    )
    expect(html).toContain('已登录')
    expect(html).toContain('续期')
    expect(buttonTag(html, 'data-account-login')).not.toContain('disabled')
  })

  it('disables the action while a login is in flight', () => {
    const html = render(<OAuthRow provider={oauthProvider()} busy riskAccepted onRiskAccepted={() => undefined} onLogin={() => undefined} />)
    expect(buttonTag(html, 'data-account-login')).toContain('disabled')
  })

  it('shows risk_note and keeps login disabled until the user acknowledges it', () => {
    const html = render(
      <OAuthRow
        provider={oauthProvider()}
        busy={false}
        riskAccepted={false}
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(html).toContain('复用订阅账号可能违反 Nous Research 服务条款')
    expect(html).toContain('data-account-risk="nous"')
    expect(html).toContain('data-risk-accepted="false"')
    expect(html).toContain('type="checkbox"')
    expect(html).not.toContain('checked=""')
    expect(html).toContain('我已阅读并理解上述风险')
    expect(buttonTag(html, 'data-account-login')).toContain('disabled')
  })

  it('unlocks login only after acknowledgement', () => {
    const html = render(
      <OAuthRow
        provider={oauthProvider()}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(html).toContain('data-risk-accepted="true"')
    expect(buttonTag(html, 'data-account-login')).not.toContain('disabled')
  })

  it('falls back to the monogram block for providers without a bundled logo', () => {
    expect(render(<OAuthRow provider={oauthProvider()} busy={false} riskAccepted onRiskAccepted={() => undefined} onLogin={() => undefined} />)).toContain(
      'ds-cfg-logo--mono'
    )
    expect(oauthLogoId('minimax')).toBe('minimax-cn')
  })
})

describe('CliRow', () => {
  it('renders logo, label, status badge and entry count', () => {
    const html = render(<CliRow source={cliSource()} busy={false} riskAccepted onRiskAccepted={() => undefined} onImport={() => undefined} />)
    expect(html).toContain('<img')
    expect(html).toContain('Codex CLI')
    expect(html).toContain('可用')
    expect(html).toContain('1 项')
    expect(html).toContain('2026-12-20T10:00:00Z')
    expect(html).toContain('已登录')
    expect(buttonTag(html, 'data-account-import')).not.toContain('disabled')
  })

  it('disables import unless the source is detected and readable', () => {
    const missing = render(
      <CliRow
        source={cliSource({ detected: false, status: 'missing', entries: [] })}
        busy={false}
        riskAccepted onRiskAccepted={() => undefined} onImport={() => undefined}
      />
    )
    expect(missing).toContain('未安装')
    expect(missing).toContain('未登录')
    expect(buttonTag(missing, 'data-account-import')).toContain('disabled')
  })

  it('keeps unknown sources readable via the monogram fallback', () => {
    const html = render(
      <CliRow source={cliSource({ source: 'gh', status: 'partial' })} busy={false} riskAccepted onRiskAccepted={() => undefined} onImport={() => undefined} />
    )
    expect(html).toContain('GitHub CLI')
    expect(html).toContain('部分可用')
    expect(html).toContain('ds-cfg-logo--mono')
    expect(cliLogoId('codex')).toBe('openai')
  })

  it('renders English labels when the locale is en-US', () => {
    const html = render(<CliRow source={cliSource()} busy={false} riskAccepted onRiskAccepted={() => undefined} onImport={() => undefined} />, 'en-US')
    expect(html).toContain('Ready')
    expect(html).toContain('1 items')
  })

  it('shows the source risk_note and blocks import until acknowledged', () => {
    const html = render(
      <CliRow
        source={cliSource()}
        busy={false}
        riskAccepted={false}
        onRiskAccepted={() => undefined}
        onImport={() => undefined}
      />
    )
    expect(html).toContain('复用 Codex/ChatGPT 订阅登录态可能违反 OpenAI 服务条款')
    expect(html).toContain('data-risk-accepted="false"')
    expect(html).not.toContain('checked=""')
    expect(buttonTag(html, 'data-account-import')).toContain('disabled')
  })
})

describe('account flow labels', () => {
  it('maps every flow to a translated key', () => {
    expect(accountFlowLabelKey('device_code')).toBe('settings.account.flow.device_code')
    expect(accountFlowLabelKey('loopback_pkce')).toBe('settings.account.flow.loopback_pkce')
    expect(accountFlowLabelKey('unsupported')).toBe('settings.account.flow.unsupported')
    expect(accountFlowLabelKey('whatever')).toBe('settings.account.flow.unsupported')
  })

  it('treats backend authorized as signed in', () => {
    expect(oauthStateLabelKey('authorized')).toBe('settings.account.state.signed')
    expect(oauthStateLabelKey('denied')).toBe('settings.account.state.failed')
    expect(isSignedState('authorized')).toBe(true)
    expect(isSignedState('pending')).toBe(false)
  })
})
