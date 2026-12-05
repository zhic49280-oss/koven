/**
 * Account & sign-in page (od-10) behaviour tests (SSR, no jsdom).
 *
 * The page renders only what `GET /providers/catalog` returns, grouped by
 * `surface`. Three regressions this file pins down:
 *
 *   1. OpenRouter (OAuth→key exchange) never appears under subscription sign-in;
 *   2. one provider may legitimately appear in two columns — the backend keys
 *      entries by `(id, auth_kind)`, so nothing is merged by id;
 *   3. `supported=false` and hand-written fallback cards never render.
 */

import { describe, expect, it } from 'vitest'
import type { JSX } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import type {
  CliSourceRecord,
  OAuthStartRecord,
  ProviderCatalogEntry,
  SecretCatalogItem,
  SecretStatusItem,
} from './settingsApi'
import {
  AccountTab,
  ApiKeyRow,
  CliRow,
  OAuthRow,
  accountFlowLabelKey,
  apiKeyEntries,
  buildAccountView,
  groupProviderCatalog,
  isSignedState,
  oauthLoginEntries,
  oauthStateLabelKey,
  surfaceRequiresAck,
} from './AccountTab'
import { providerLogoSrc } from './providerIcons'

function entry(overrides: Partial<ProviderCatalogEntry> = {}): ProviderCatalogEntry {
  const base: ProviderCatalogEntry = {
    id: 'nous',
    label: 'Nous Portal',
    logo_id: 'nous',
    auth_kind: 'oauth',
    surface: 'subscription_login',
    oauth_provider: 'nous',
    cli_source: '',
    preset_id: '',
    supported: true,
    how_to: '',
    ...overrides,
  }
  // OAuth entries point at their own id unless the test overrides it explicitly.
  if (!('oauth_provider' in overrides) && base.auth_kind === 'oauth') {
    return { ...base, oauth_provider: base.id }
  }
  return base
}

function cliEntry(overrides: Partial<ProviderCatalogEntry> = {}): ProviderCatalogEntry {
  return entry({
    id: 'codex',
    label: 'Codex CLI',
    logo_id: 'openai',
    auth_kind: 'cli',
    surface: 'official_cli',
    oauth_provider: '',
    cli_source: 'codex',
    how_to: '先在终端运行 codex login',
    ...overrides,
  })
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
    ref: 'cred:provider:openrouter',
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

/** Keep visible text only, so a title attribute does not read as an inline sentence. */
function visibleText(html: string): string {
  return html.replace(/<[^>]*>/g, ' ')
}

const OPENROUTER = entry({
  id: 'openrouter',
  label: 'OpenRouter',
  logo_id: 'openrouter',
  auth_kind: 'oauth',
  surface: 'api_key',
  oauth_provider: 'openrouter',
})

describe('groupProviderCatalog', () => {
  it('sorts entries by surface and never by auth_kind', () => {
    const groups = groupProviderCatalog([
      entry({ id: 'nous', label: 'Nous Portal' }),
      OPENROUTER,
      cliEntry(),
    ])
    expect(groups.subscription.map((item) => item.id)).toEqual(['nous'])
    expect(groups.officialCli.map((item) => item.id)).toEqual(['codex'])
    expect(groups.apiKey.map((item) => item.id)).toEqual(['openrouter'])
  })

  it('keeps the same provider in two columns when the backend lists two entries', () => {
    const groups = groupProviderCatalog([
      entry({ id: 'xai', label: 'xAI Grok', logo_id: 'xai' }),
      entry({
        id: 'xai',
        label: 'xAI Grok',
        logo_id: 'xai',
        auth_kind: 'api_key',
        surface: 'api_key',
        oauth_provider: '',
        preset_id: 'xai',
      }),
    ])
    expect(groups.subscription).toHaveLength(1)
    expect(groups.apiKey).toHaveLength(1)
    expect(groups.subscription[0].auth_kind).toBe('oauth')
    expect(groups.apiKey[0].auth_kind).toBe('api_key')
  })

  it('drops unsupported and local entries instead of rendering dead rows', () => {
    const groups = groupProviderCatalog([
      entry({ id: 'gemini-cli', surface: 'official_cli', supported: false }),
      entry({ id: 'ollama', surface: 'local', auth_kind: 'local', oauth_provider: '' }),
      entry({ id: 'nous' }),
    ])
    expect(groups.subscription.map((item) => item.id)).toEqual(['nous'])
    expect(groups.officialCli).toEqual([])
    expect(groups.apiKey).toEqual([])
  })
})

describe('login and key entry helpers', () => {
  it('offers a login button for subscription grants and OAuth→key exchange only', () => {
    const groups = groupProviderCatalog([
      entry({ id: 'xai', label: 'xAI Grok' }),
      OPENROUTER,
      entry({ id: 'anthropic', auth_kind: 'api_key', surface: 'api_key', oauth_provider: '' }),
      cliEntry(),
    ])
    expect(oauthLoginEntries(groups).map((item) => item.id)).toEqual(['xai', 'openrouter'])
  })

  it('only lists API key entries the vault can actually write', () => {
    const groups = groupProviderCatalog([
      OPENROUTER,
      entry({
        id: 'groq',
        label: 'Groq',
        auth_kind: 'api_key',
        surface: 'api_key',
        oauth_provider: '',
      }),
    ])
    const rows = apiKeyEntries(groups.apiKey, [openrouterSecret()])
    expect(rows.map((row) => row.item.id)).toEqual(['openrouter'])
  })

  it('renders one API key row for an OAuth→key provider with a preset twin', () => {
    const groups = groupProviderCatalog([
      entry({
        id: 'openrouter',
        label: 'OpenRouter',
        auth_kind: 'api_key',
        surface: 'api_key',
        oauth_provider: '',
        preset_id: 'openrouter',
      }),
      OPENROUTER,
    ])
    const rows = apiKeyEntries(groups.apiKey, [openrouterSecret()])
    expect(rows).toHaveLength(1)
    // The OAuth entry wins: it is the only one that can start the login.
    expect(rows[0].entry.auth_kind).toBe('oauth')
    expect(rows[0].entry.oauth_provider).toBe('openrouter')
  })

  it('skips subscription-provided secret entries in the API key column', () => {
    const groups = groupProviderCatalog([OPENROUTER])
    const rows = apiKeyEntries(groups.apiKey, [openrouterSecret({ via: 'subscription' })])
    expect(rows).toEqual([])
  })

  it('requires an acknowledgement for subscriptions and CLI sources, not for keys', () => {
    expect(surfaceRequiresAck('subscription_login')).toBe(true)
    expect(surfaceRequiresAck('official_cli')).toBe(true)
    expect(surfaceRequiresAck('api_key')).toBe(false)
    expect(surfaceRequiresAck('local')).toBe(false)
  })
})

describe('buildAccountView', () => {
  it('groups a catalog shaped like the backend: duplicates across columns, one row per key', () => {
    const catalog = [
      entry({ id: 'nous', label: 'Nous Portal' }),
      entry({ id: 'xai', label: 'xAI Grok', logo_id: 'xai' }),
      entry({ id: 'minimax', label: 'MiniMax', logo_id: 'minimax-cn' }),
      cliEntry(),
      cliEntry({ id: 'qwen', label: 'Qwen Code', cli_source: 'qwen', logo_id: 'dashscope-qwen' }),
      cliEntry({ id: 'anthropic', label: 'Claude Code', cli_source: 'anthropic' }),
      entry({
        id: 'anthropic',
        label: 'Anthropic Claude',
        auth_kind: 'api_key',
        surface: 'api_key',
        oauth_provider: '',
        preset_id: 'anthropic',
      }),
      entry({
        id: 'xai',
        label: 'xAI Grok',
        logo_id: 'xai',
        auth_kind: 'api_key',
        surface: 'api_key',
        oauth_provider: '',
        preset_id: 'xai',
      }),
      entry({
        id: 'openrouter',
        label: 'OpenRouter',
        auth_kind: 'api_key',
        surface: 'api_key',
        oauth_provider: '',
        preset_id: 'openrouter',
      }),
      OPENROUTER,
      entry({
        id: 'deepseek',
        label: 'DeepSeek',
        auth_kind: 'api_key',
        surface: 'api_key',
        oauth_provider: '',
        preset_id: 'deepseek',
      }),
    ]
    const view = buildAccountView(catalog, [
      openrouterSecret(),
      openrouterSecret({ id: 'anthropic', name: 'Anthropic Claude', ref: 'cred:provider:anthropic' }),
      openrouterSecret({ id: 'deepseek', name: 'DeepSeek', ref: 'cred:provider:deepseek' }),
    ])

    expect(view.subscription.map((item) => item.id)).toEqual(['nous', 'xai', 'minimax'])
    expect(view.officialCli.map((item) => item.id)).toEqual(['codex', 'qwen', 'anthropic'])
    // anthropic is in both the CLI and the API key column (correct); openrouter
    // appears once even though the backend ships an api_key twin.
    expect(view.apiKeys.map((row) => row.item.id)).toEqual(['anthropic', 'openrouter', 'deepseek'])
    expect(view.apiKeys.find((row) => row.item.id === 'openrouter')?.entry.auth_kind).toBe('oauth')
    expect(view.loginIds).toEqual(['nous', 'xai', 'minimax', 'openrouter'])
    // Distinct api_key providers = xai, anthropic, openrouter, deepseek.
    expect(view.hiddenApiKeyCount).toBe(1)
  })
})

describe('OAuthRow', () => {
  it('renders the catalog label, logo id and translated flow badge', () => {
    const html = render(
      <OAuthRow
        entry={entry({ id: 'xai', label: 'xAI Grok', logo_id: 'xai' })}
        flow="device_code"
        riskNote="可能违反服务条款"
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

  it('renders no flow badge until the backend reports a flow', () => {
    const html = render(
      <OAuthRow
        entry={entry()}
        flow=""
        riskNote=""
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(html).not.toContain('不支持')
  })

  it('never prints the raw flow enum as visible text', () => {
    for (const flow of ['device_code', 'loopback_pkce']) {
      const html = render(
        <OAuthRow
          entry={entry()}
          flow={flow}
          riskNote=""
          busy={false}
          riskAccepted
          onRiskAccepted={() => undefined}
          onLogin={() => undefined}
        />
      )
      expect(html).not.toContain(`>${flow}<`)
    }
  })

  it('shows the device code and verification uri once the flow starts', () => {
    const html = render(
      <OAuthRow
        entry={entry()}
        flow="device_code"
        riskNote=""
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
    expect(html).toContain('ABCD-1234')
    expect(html).toContain('href="https://portal.nousresearch.com/device?code=ABCD-1234"')
  })

  it('switches the action to refresh when signed in', () => {
    const html = render(
      <OAuthRow
        entry={entry()}
        flow="device_code"
        riskNote=""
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

  it('keeps login disabled until the compact confirmation is checked', () => {
    const html = render(
      <OAuthRow
        entry={entry()}
        flow="device_code"
        riskNote="复用订阅账号可能违反服务条款"
        busy={false}
        riskAccepted={false}
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(visibleText(html)).toContain('需确认')
    expect(html).toContain('data-account-ack="nous"')
    expect(html).toContain('data-risk-accepted="false"')
    expect(html).not.toContain('checked=""')
    expect(buttonTag(html, 'data-account-login')).toContain('disabled')
  })

  it('unlocks login only after acknowledgement', () => {
    const html = render(
      <OAuthRow
        entry={entry()}
        flow="device_code"
        riskNote=""
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(html).toContain('data-risk-accepted="true"')
    expect(buttonTag(html, 'data-account-login')).not.toContain('disabled')
  })

  it('presents an api_key surface (OpenRouter) as official authorization without a checkbox', () => {
    const html = render(
      <OAuthRow
        entry={OPENROUTER}
        flow="loopback_pkce"
        riskNote=""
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
    expect(buttonTag(html, 'data-account-login')).not.toContain('disabled')
  })

  it('falls back to the monogram block for an id without a bundled logo', () => {
    const html = render(
      <OAuthRow
        entry={entry({ id: 'unknown-portal', label: 'Unknown Portal', logo_id: 'unknown-portal' })}
        flow="device_code"
        riskNote=""
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(html).toContain('ds-cfg-logo--mono')
  })

  it('renders the real logo the catalog points at', () => {
    const html = render(
      <OAuthRow
        entry={entry({ logo_id: 'nous' })}
        flow="device_code"
        riskNote=""
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onLogin={() => undefined}
      />
    )
    expect(providerLogoSrc('nous')).toBeTruthy()
    expect(html).toContain('<img')
    expect(html).not.toContain('ds-cfg-logo--mono')
  })
})

describe('CliRow', () => {
  it('renders catalog label, logo and the backend detection state', () => {
    const html = render(
      <CliRow
        entry={cliEntry()}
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
        entry={cliEntry()}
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

  it('still renders the catalog entry when the scan returned no source at all', () => {
    const html = render(
      <CliRow
        entry={cliEntry()}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onImport={() => undefined}
      />
    )
    expect(html).toContain('Codex CLI')
    expect(html).toContain('先在终端运行 codex login')
    expect(html).toContain('data-account-cli-hint="先在终端运行 codex login"')
    expect(buttonTag(html, 'data-account-import')).toContain('disabled')
  })

  it('prefers the backend how_to line over the catalog copy', () => {
    const html = render(
      <CliRow
        entry={cliEntry({ id: 'anthropic', label: 'Claude Code', cli_source: 'anthropic' })}
        source={cliSource({
          source: 'anthropic',
          label: 'Claude Code',
          how_to: '先在终端运行 claude setup-token',
        })}
        busy={false}
        riskAccepted
        onRiskAccepted={() => undefined}
        onImport={() => undefined}
      />
    )
    expect(html).toContain('先在终端运行 claude setup-token')
    expect(html).toContain('data-account-cli-hint="先在终端运行 claude setup-token"')
  })

  it('keeps the row to a status chip plus compact confirmation and import', () => {
    const html = render(
      <CliRow
        entry={cliEntry()}
        source={cliSource()}
        busy={false}
        riskAccepted={false}
        onRiskAccepted={() => undefined}
        onImport={() => undefined}
      />
    )
    expect(visibleText(html)).toContain('确认')
    expect(visibleText(html)).not.toContain('复用 Codex/ChatGPT 订阅登录态可能违反 OpenAI 服务条款')
    expect(html).toContain('data-account-ack="codex"')
    expect(html).not.toContain('checked=""')
    expect(buttonTag(html, 'data-account-import')).toContain('disabled')
  })

  it('renders English labels when the locale is en-US', () => {
    const html = render(
      <CliRow
        entry={cliEntry()}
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
})

describe('ApiKeyRow', () => {
  it('offers a paste field whose copy names the catalog item', () => {
    const html = render(
      <ApiKeyRow
        entry={OPENROUTER}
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
    expect(html).toContain('data-vault-ref="cred:provider:openrouter"')
    expect(buttonTag(html, 'data-account-apikey-save')).toContain('disabled')
  })

  it('adds the login button only when the entry is an OAuth key exchange', () => {
    const withLogin = render(
      <ApiKeyRow
        entry={OPENROUTER}
        item={openrouterSecret()}
        status={secretStatus()}
        draft=""
        busy={false}
        onDraft={() => undefined}
        onSave={() => undefined}
        login={{
          flow: 'loopback_pkce',
          state: oauthState({ provider: 'openrouter', flow: 'loopback_pkce' }),
          busy: false,
          onLogin: () => undefined,
        }}
      />
    )
    expect(buttonTag(withLogin, 'data-account-login')).not.toBe('')
    expect(withLogin).toContain('登录')

    const plain = render(
      <ApiKeyRow
        entry={entry({
          id: 'groq',
          label: 'Groq',
          auth_kind: 'api_key',
          surface: 'api_key',
          oauth_provider: '',
        })}
        item={openrouterSecret({ id: 'groq', name: 'Groq', ref: 'cred:provider:groq' })}
        status={secretStatus({ id: 'groq' })}
        draft=""
        busy={false}
        onDraft={() => undefined}
        onSave={() => undefined}
      />
    )
    expect(buttonTag(plain, 'data-account-login')).toBe('')
  })

  it('shows configured state and mask without exposing the key', () => {
    const html = render(
      <ApiKeyRow
        entry={OPENROUTER}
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
  })

  it('enables save as soon as a draft exists', () => {
    const html = render(
      <ApiKeyRow
        entry={OPENROUTER}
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

  it('fabricates no rows when the catalog has not loaded', () => {
    const html = render(<AccountTab />)
    for (const ghost of ['Hermes', 'Cursor', 'Windsurf', 'Gemini CLI', 'Copilot']) {
      expect(html).not.toContain(ghost)
    }
    expect(html).toContain('data-account-unsupported-note')
  })

  it('只有三行计量口径，且不出现百分比或金额', () => {
    const html = render(<AccountTab />)
    const block = html.match(/data-account-metering[\s\S]*?<\/section>/)?.[0] ?? ''
    expect(block).not.toBe('')

    const rows = [...block.matchAll(/data-meter-row="([a-z]+)"/g)].map((match) => match[1])
    expect(rows).toEqual(['subscription', 'search', 'image'])

    expect(block).toContain('未接入读数')
    expect(block).toContain('按 Key 计量')
    expect(block).toContain('按账号计量')
    // 后端没有账单/配额接口：这里不给百分比、金额或剩余量。
    expect(block).not.toMatch(/\d+\s*%/)
    expect(block).not.toMatch(/[$¥€]\s*\d/)
    expect(block).not.toMatch(/\d+\s*(USD|元|次)/)
  })

  it('prints the risk explanation once at page level, not inside rows', () => {
    const html = render(<AccountTab />)
    expect(html).toContain('data-account-risk-summary')
    expect(html).toContain('每项确认后才可启用')
    expect(html).not.toContain('data-risk-note')
    expect(html).not.toContain('ds-cfg-risk__text')
  })
})

describe('account flow and state labels', () => {
  it('maps every flow to a translated key', () => {
    expect(accountFlowLabelKey('device_code')).toBe('settings.account.flow.device_code')
    expect(accountFlowLabelKey('loopback_pkce')).toBe('settings.account.flow.loopback_pkce')
    expect(accountFlowLabelKey('unsupported')).toBe('settings.account.flow.unsupported')
    expect(accountFlowLabelKey('whatever')).toBe('settings.account.flow.unsupported')
    // No flow reported yet: no badge, not a bogus "unsupported".
    expect(accountFlowLabelKey('')).toBe('')
  })

  it('treats backend authorized as signed in', () => {
    expect(oauthStateLabelKey('authorized')).toBe('settings.account.state.signed')
    expect(oauthStateLabelKey('denied')).toBe('settings.account.state.failed')
    expect(isSignedState('authorized')).toBe(true)
    expect(isSignedState('pending')).toBe(false)
  })
})
