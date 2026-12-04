/**
 * 账号与登录页（od-10）重排后的行为测试（SSR，不依赖 jsdom）。
 *
 * 覆盖三组卡片、行网格、flow 枚举翻译（不出现 device_code / loopback_pkce）、
 * 真图标与 monogram 兜底、风险说明只出现在顶部而不再逐行重复，以及
 * OpenRouter 在「订阅登录」与「API Key」两处的同一保险库条目。
 */

import { describe, expect, it } from 'vitest'
import type { JSX } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import type {
  CliSourceRecord,
  OAuthProviderRecord,
  OAuthStartRecord,
  SecretCatalogItem,
  SecretStatusItem,
} from './settingsApi'
import {
  AccountTab,
  ApiKeyRow,
  CliRow,
  OPENROUTER_VAULT_REF,
  OAuthRow,
  accountFlowLabelKey,
  cliLogoId,
  isSignedState,
  oauthLogoId,
  oauthRiskAckRequired,
  oauthRiskLabelKey,
  oauthStateLabelKey,
  vaultRefForSecret,
} from './AccountTab'
import { providerLogoSrc } from './providerIcons'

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
    label: 'Codex CLI',
    detected: true,
    status: 'ok',
    entries: [{ name: 'access_token', kind: 'oauth', expires_at: '2026-12-20T10:00:00Z' }],
    risk_note: '复用 Codex/ChatGPT 订阅登录态可能违反 OpenAI 服务条款。',
    how_to: '先在终端运行 codex login（已登录可跳过）',
    group: 'official_cli',
    group_label: '官方 CLI 登录',
    action_label: '读取',
    action_label_logged_in: '已登录',
    supported: true,
    unsupported_reason: '',
    ...overrides,
  }
}

function openrouterSecret(overrides: Partial<SecretCatalogItem> = {}): SecretCatalogItem {
  return {
    id: 'openrouter',
    name: 'OpenRouter',
    category: 'model',
    docs_url: 'https://openrouter.ai/keys',
    optional: true,
    ref: OPENROUTER_VAULT_REF,
    test_kind: 'http_bearer',
    supported: true,
    capabilities: [],
    note: '',
    via: 'api_key',
    provider_hint: '',
    ...overrides,
  }
}

function secretStatus(overrides: Partial<SecretStatusItem> = {}): SecretStatusItem {
  return { id: 'openrouter', configured: false, masked: '', ...overrides }
}

function render(node: JSX.Element, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

function buttonTag(html: string, marker: string): string {
  const index = html.indexOf(marker)
  if (index < 0) return ''
  return html.slice(html.lastIndexOf('<button', index), html.indexOf('>', index) + 1)
}

/** 只保留可见文本，避免把 title 里的风险原文当成“行内长句”。 */
function visibleText(html: string): string {
  return html.replace(/<[^>]*>/g, ' ')
}

describe('OAuthRow', () => {
  it('renders logo, name, translated flow badge and status', () => {
    const html = render(
      <OAuthRow
        provider={oauthProvider({ provider: 'xai', label: 'xAI Grok' })}
        state={oauthState({ provider: 'xai', label: 'xAI Grok' })}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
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
          riskAccepted
          onRiskAccepted={() => undefined}
          onLogin={() => undefined}
        />
      )
      expect(html).not.toContain(`>${flow}<`)
    }
    expect(
      render(
        <OAuthRow
          provider={oauthProvider({ flow: 'loopback_pkce' })}
          busy={false}
          riskAccepted
          onRiskAccepted={() => undefined}
          onLogin={() => undefined}
        />
      )
    ).toContain('本地回环')
  })

  it('shows the device code and verification uri once the flow starts', () => {
    const html = render(
      <OAuthRow
        provider={oauthProvider()}
        state={oauthState({ user_code: 'ABCD-1234', verification_uri: 'https://portal.nousresearch.com/device' })}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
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
        riskAccepted
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(html).toContain('已登录')
    expect(html).toContain('续期')
    expect(buttonTag(html, 'data-account-login')).not.toContain('disabled')
  })

  it('disables the action while a login is in flight', () => {
    const html = render(
      <OAuthRow
        provider={oauthProvider()}
        busy
        riskAccepted
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(buttonTag(html, 'data-account-login')).toContain('disabled')
  })

  it('uses a compact risk chip instead of repeating the long note per row', () => {
    const html = render(
      <OAuthRow
        provider={oauthProvider()}
        busy={false}
        riskAccepted={false}
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(visibleText(html)).toContain('需确认')
    expect(visibleText(html)).not.toContain('复用订阅账号可能违反 Nous Research 服务条款')
    expect(html).not.toContain('data-risk-note')
    expect(html).not.toContain('ds-cfg-risk__text')
    // 风险原文仍保留在 chip 的 title 里，鼠标悬停可读，不占行内版面。
    expect(html).toContain('复用订阅账号可能违反 Nous Research 服务条款')
    expect(html).toContain('data-account-risk-chip="confirm"')
  })

  it('keeps login disabled until the compact confirmation is checked', () => {
    const html = render(
      <OAuthRow
        provider={oauthProvider()}
        busy={false}
        riskAccepted={false}
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(html).toContain('data-account-ack="nous"')
    expect(html).toContain('data-risk-accepted="false"')
    expect(html).toContain('type="checkbox"')
    expect(html).not.toContain('checked=""')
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

  it('presents OpenRouter as official authorization without a risk checkbox', () => {
    const html = render(
      <OAuthRow
        provider={oauthProvider({ provider: 'openrouter', label: 'OpenRouter', flow: 'loopback_pkce' })}
        busy={false}
        riskAccepted={false}
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(html).toContain('官方授权')
    expect(html).toContain('data-account-risk-chip="official"')
    expect(html).not.toContain('data-account-consent')
    expect(html).not.toContain('data-account-ack=')
    expect(html).toContain(`data-vault-ref="${OPENROUTER_VAULT_REF}"`)
    expect(buttonTag(html, 'data-account-login')).not.toContain('disabled')
  })

  it('falls back to the monogram block for providers without a bundled logo', () => {
    expect(
      render(
        <OAuthRow
          provider={oauthProvider({ provider: 'unknown-portal', label: 'Unknown Portal' })}
          busy={false}
          riskAccepted
          onRiskAccepted={() => undefined}
          onLogin={() => undefined}
        />
      )
    ).toContain('ds-cfg-logo--mono')
    expect(oauthLogoId('minimax')).toBe('minimax-cn')
  })

  it('renders the real Nous Portal logo instead of a monogram', () => {
    const html = render(
      <OAuthRow
        provider={oauthProvider()}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(providerLogoSrc(oauthLogoId('nous'))).toBeTruthy()
    expect(html).toContain('<img')
    expect(html).not.toContain('ds-cfg-logo--mono')
  })

  it('links the device code to the verification page', () => {
    const html = render(
      <OAuthRow
        provider={oauthProvider()}
        state={oauthState({
          user_code: 'ABCD-1234',
          verification_uri: 'https://portal.nousresearch.com/device',
          verification_uri_complete: 'https://portal.nousresearch.com/device?code=ABCD-1234',
        })}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(html).toContain('data-account-user-code')
    expect(html).toContain('ABCD-1234')
    expect(html).toContain('href="https://portal.nousresearch.com/device?code=ABCD-1234"')
  })
})

describe('bundled provider logos', () => {
  it('shows a real logo for every subscription sign-in row', () => {
    const rows: Array<[string, string]> = [
      ['nous', 'Nous Portal'],
      ['xai', 'xAI Grok'],
      ['minimax', 'MiniMax'],
      ['openrouter', 'OpenRouter'],
    ]
    for (const [provider, label] of rows) {
      const html = render(
        <OAuthRow
          provider={oauthProvider({
            provider,
            label,
            flow: provider === 'openrouter' ? 'loopback_pkce' : 'device_code',
          })}
          busy={false}
          riskAccepted
          onRiskAccepted={() => undefined}
          onLogin={() => undefined}
        />
      )
      expect(html).toContain('<img')
      expect(html).not.toContain('ds-cfg-logo--mono')
    }
  })

  it('shows a real logo for every official CLI row', () => {
    const rows: Array<[string, string]> = [
      ['codex', 'Codex CLI'],
      ['qwen', 'Qwen Code'],
      ['anthropic', 'Claude Code'],
    ]
    for (const [source, label] of rows) {
      const html = render(
        <CliRow
          source={cliSource({ source, label, status: 'missing', detected: false, entries: [] })}
          busy={false}
          riskAccepted
          onRiskAccepted={() => undefined}
          onImport={() => undefined}
        />
      )
      expect(html).toContain('<img')
      expect(html).not.toContain('ds-cfg-logo--mono')
    }
  })

  it('ships real images for the vendors shown on the account page', () => {
    for (const id of ['minimax-cn', 'xai', 'openrouter', 'nous', 'openai', 'anthropic']) {
      expect(providerLogoSrc(id)).toBeTruthy()
    }
    expect(oauthLogoId('minimax')).toBe('minimax-cn')
    expect(cliLogoId('codex')).toBe('openai')
    expect(cliLogoId('anthropic')).toBe('anthropic')
  })

  it('renders the real image instead of a monogram in the CLI group', () => {
    const html = render(
      <CliRow
        source={cliSource()}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onImport={() => undefined}
      />
    )
    expect(html).toContain('<img')
    expect(html).toContain('Codex CLI')
    expect(html).not.toContain('ds-cfg-logo--mono')
  })
})

describe('CliRow', () => {
  it('renders logo, label, status badge and entry count', () => {
    const html = render(
      <CliRow
        source={cliSource()}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onImport={() => undefined}
      />
    )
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
        riskAccepted
        onRiskAccepted={() => undefined}
        onImport={() => undefined}
      />
    )
    expect(missing).toContain('未安装')
    expect(missing).toContain('未登录')
    expect(buttonTag(missing, 'data-account-import')).toContain('disabled')
  })

  it('shows the backend how_to line instead of a hand-written command map', () => {
    const html = render(
      <CliRow
        source={cliSource({ source: 'anthropic', label: 'Claude Code', how_to: '先在终端运行 claude setup-token' })}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onImport={() => undefined}
      />
    )
    expect(html).toContain('Claude Code')
    expect(html).toContain('先在终端运行 claude setup-token')
    expect(html).toContain('data-account-cli-hint="先在终端运行 claude setup-token"')
  })

  it('shows the reason and no action button for unsupported sources', () => {
    const html = render(
      <CliRow
        source={cliSource({
          source: 'gemini',
          label: 'Gemini CLI',
          detected: false,
          status: 'unsupported',
          entries: [],
          supported: false,
          unsupported_reason: '官方没有提供可复用的令牌导出路径',
        })}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onImport={() => undefined}
      />
    )
    expect(html).toContain('Gemini CLI')
    expect(html).toContain('不支持')
    expect(html).toContain('官方没有提供可复用的令牌导出路径')
    expect(html).toContain('data-account-supported="false"')
    expect(html).not.toContain('data-account-import')
    expect(html).not.toContain('data-account-consent')
  })

  it('falls back to a two-letter block for a source without a bundled logo', () => {
    const html = render(
      <CliRow
        source={cliSource({ source: 'mystery', label: '', status: 'missing', detected: false, entries: [] })}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onImport={() => undefined}
      />
    )
    expect(html).toContain('mystery')
    expect(html).toContain('ds-cfg-logo--mono')
  })

  it('renders English labels when the locale is en-US', () => {
    const html = render(
      <CliRow
        source={cliSource()}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onImport={() => undefined}
      />,
      'en-US'
    )
    expect(html).toContain('Ready')
    expect(html).toContain('1 items')
  })

  it('keeps the CLI row to a status chip plus compact confirmation and import', () => {
    const html = render(
      <CliRow
        source={cliSource()}
        busy={false}
        riskAccepted={false}
        onRiskAccepted={() => undefined}
        onImport={() => undefined}
      />
    )
    expect(visibleText(html)).toContain('确认')
    expect(visibleText(html)).not.toContain('复用 Codex/ChatGPT 订阅登录态可能违反 OpenAI 服务条款')
    expect(html).not.toContain('data-risk-note')
    expect(html).not.toContain('data-account-risk-chip')
    expect(html).toContain('data-account-ack="codex"')
    expect(html).toContain('data-risk-accepted="false"')
    expect(html).not.toContain('checked=""')
    expect(buttonTag(html, 'data-account-import')).toContain('disabled')
  })
})

describe('ApiKeyRow', () => {
  it('offers a paste field for OpenRouter keys', () => {
    const html = render(
      <ApiKeyRow
        item={openrouterSecret()}
        status={secretStatus()}
        draft=""
        busy={false}
        onDraft={() => undefined}
        onSave={() => undefined}
      />
    )
    expect(html).toContain('OpenRouter')
    expect(html).toContain('data-account-apikey-input="openrouter"')
    expect(html).toContain('placeholder="粘贴 OpenRouter API Key"')
    expect(html).toContain('未配置')
    expect(html).toContain('官方授权')
    expect(html).toContain(`data-vault-ref="${OPENROUTER_VAULT_REF}"`)
    expect(buttonTag(html, 'data-account-apikey-save')).toContain('disabled')
  })

  it('shows configured state and mask without exposing the key', () => {
    const html = render(
      <ApiKeyRow
        item={openrouterSecret()}
        status={secretStatus({ configured: true, masked: 'sk-or-v1-…cdef' })}
        draft=""
        busy={false}
        onDraft={() => undefined}
        onSave={() => undefined}
      />
    )
    expect(html).toContain('已配置')
    expect(html).toContain('sk-or-v1-…cdef')
    expect(html).not.toContain('sk-or-v1-secret')
  })

  it('enables save as soon as a draft exists', () => {
    const html = render(
      <ApiKeyRow
        item={openrouterSecret()}
        status={secretStatus()}
        draft="sk-or-v1-abc"
        busy={false}
        onDraft={() => undefined}
        onSave={() => undefined}
      />
    )
    expect(buttonTag(html, 'data-account-apikey-save')).not.toContain('disabled')
  })
})

describe('OpenRouter dual entry', () => {
  it('appears in both subscription sign-in and API Key with the same vault ref', () => {
    const login = render(
      <OAuthRow
        provider={oauthProvider({ provider: 'openrouter', label: 'OpenRouter', flow: 'loopback_pkce' })}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    const key = render(
      <ApiKeyRow
        item={openrouterSecret()}
        status={secretStatus()}
        draft=""
        busy={false}
        onDraft={() => undefined}
        onSave={() => undefined}
      />
    )
    for (const html of [login, key]) {
      expect(html).toContain('OpenRouter')
      expect(html).toContain(`data-vault-ref="${OPENROUTER_VAULT_REF}"`)
    }
    expect(vaultRefForSecret('openrouter')).toBe(OPENROUTER_VAULT_REF)
    expect(vaultRefForSecret('nous')).toBe('cred:provider:nous')
  })
})

describe('AccountTab layout', () => {
  it('orders the three groups as subscription → official CLI → API key', () => {
    const html = render(<AccountTab />)
    const oauth = html.indexOf('data-group="oauth"')
    const cli = html.indexOf('data-group="cli"')
    const apikey = html.indexOf('data-group="apikey"')
    expect(oauth).toBeGreaterThan(-1)
    expect(cli).toBeGreaterThan(oauth)
    expect(apikey).toBeGreaterThan(cli)
  })

  it('no longer lists Cursor or Windsurf as separate sign-in sources', () => {
    const html = render(<AccountTab />)
    expect(html).not.toContain('Cursor')
    expect(html).not.toContain('Windsurf')
  })

  it('prints the risk explanation once at page level, not inside rows', () => {
    const html = render(<AccountTab />)
    expect(html).toContain('data-account-risk-summary')
    expect(html).toContain('每项确认后才可启用')
    expect(html).toContain('需确认')
    expect(html).not.toContain('data-risk-note')
    expect(html).not.toContain('ds-cfg-risk__text')
    expect(html).not.toContain('data-account-risk-lede')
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

  it('treats only OpenRouter as official authorization without an extra ack', () => {
    expect(oauthRiskAckRequired('openrouter')).toBe(false)
    expect(oauthRiskAckRequired('xai')).toBe(true)
    expect(oauthRiskLabelKey('openrouter')).toBe('settings.account.risk.official')
    expect(oauthRiskLabelKey('xai')).toBe('settings.account.risk.confirm')
  })
})
