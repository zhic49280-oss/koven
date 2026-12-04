/** Provider key-source chip: vault vs .env, plus the allowlist hint. */

import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'

import { I18nProvider } from '@/i18n'
import { ProviderTable } from './ModelsTab'
import { toProviders } from './settingsApi'
import type { ProviderRecord } from './settingsApi'

function provider(overrides: Partial<ProviderRecord> = {}): ProviderRecord {
  return {
    id: 'deepseek',
    name: 'DeepSeek',
    type: 'openai',
    base_url: 'https://api.deepseek.com/v1',
    default_model: 'deepseek-chat',
    models: ['deepseek-chat'],
    enabled: true,
    has_key: true,
    timeout_s: 120,
    ...overrides,
  }
}

function renderTable(record: ProviderRecord, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(
    <I18nProvider initialLocale={locale}>
      <ProviderTable
        providers={[record]}
        testingId={null}
        togglingId={null}
        onTest={() => undefined}
        onToggle={() => undefined}
      />
    </I18nProvider>
  )
}

describe('provider key source chip', () => {
  it('shows the vault chip when the key comes from the secret vault', () => {
    const html = renderTable(provider({ key_source: 'vault' }))
    expect(html).toContain('data-key-source="vault"')
    expect(html).toContain('保险库')
    expect(html).not.toContain('已加密')
  })

  it('shows the .env chip when the key comes from the environment', () => {
    const html = renderTable(provider({ key_source: 'env' }))
    expect(html).toContain('data-key-source="env"')
    expect(html).toContain('从 .env 读取')
    expect(html).not.toContain('已加密')
  })

  it('keeps the legacy encrypted chip when an old backend omits key_source', () => {
    const html = renderTable(provider())
    expect(html).toContain('已加密')
    expect(html).not.toContain('data-key-source=')
  })

  it('explains the allowlist/restart requirement when .env has a non-allowlisted name', () => {
    const html = renderTable(
      provider({ has_key: false, key_source: '', key_pending_allowlist: true })
    )
    expect(html).toContain('未配置')
    expect(html).toContain('data-key-pending="1"')
    expect(html).toContain('允许名单')
    expect(html).toContain('重启')
  })

  it('renders English chips without Chinese text', () => {
    const vault = renderTable(provider({ key_source: 'vault' }), 'en-US')
    const env = renderTable(provider({ key_source: 'env' }), 'en-US')
    expect(vault).toContain('Vault')
    expect(env).toContain('From .env')
    expect(vault).not.toContain('保险库')
    expect(env).not.toContain('从 .env 读取')
  })
})

describe('toProviders key-source mapping', () => {
  it('keeps vault/env and the allowlist flag, and never forwards secret fields', () => {
    const [vault] = toProviders([
      { id: 'a', has_key: true, key_source: 'vault', key_pending_allowlist: false },
    ])
    const [env] = toProviders([
      { id: 'b', has_key: true, key_source: 'env', key_pending_allowlist: false },
    ])
    const [pending] = toProviders([
      { id: 'c', has_key: false, key_source: '', key_pending_allowlist: true },
    ])
    const [unknown] = toProviders([{ id: 'd', has_key: true, key_source: 'bogus' }])

    expect(vault?.key_source).toBe('vault')
    expect(env?.key_source).toBe('env')
    expect(pending?.key_pending_allowlist).toBe(true)
    expect(unknown?.key_source).toBe('')

    const raw = toProviders([
      { id: 'e', has_key: true, key_source: 'vault', api_key: 'sk-should-not-leak' },
    ])
    expect(JSON.stringify(raw)).not.toContain('sk-should-not-leak')
  })
})
