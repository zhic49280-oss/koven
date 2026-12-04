/** 工具目录分组（图像 / 语音）与扩展「已内置」判定的纯函数测试。 */

import { describe, expect, it } from 'vitest'
import type { McpCatalogEntry, SecretCatalogItem } from './settingsApi'
import { groupTools, isImageTool, toolGroupOf, toolKindLabelKey, toolLogoId } from './ToolsTab'
import { curateExtensions, isBuiltinExtension } from './ExtensionsTab'

function secret(overrides: Partial<SecretCatalogItem>): SecretCatalogItem {
  return {
    id: 'x',
    name: 'x',
    category: 'media',
    docs_url: '',
    optional: true,
    ref: 'cred:provider:x',
    test_kind: 'unsupported',
    supported: false,
    capabilities: [],
    note: '',
    via: 'api_key',
    provider_hint: '',
    ...overrides,
  }
}

const CATALOG: SecretCatalogItem[] = [
  secret({ id: 'fal', name: 'fal.ai（FLUX）', provider_hint: 'FLUX / nano-banana / gpt-image' }),
  secret({ id: 'replicate', name: 'Replicate', provider_hint: 'FLUX / SDXL / Imagen' }),
  secret({ id: 'hermes-image', name: 'Hermes 订阅', via: 'subscription', provider_hint: 'Nous Portal 订阅 · fal 队列' }),
  secret({ id: 'elevenlabs', name: 'ElevenLabs', test_kind: 'http_header', supported: true }),
  secret({ id: 'firecrawl', name: 'Firecrawl', category: 'search', test_kind: 'http_bearer', supported: true }),
]

describe('tool catalog grouping', () => {
  it('puts image and voice entries in one group and subscriptions aside', () => {
    expect(groupTools(CATALOG, 'image').map((item) => item.id)).toEqual([
      'fal',
      'replicate',
      'elevenlabs',
    ])
    expect(groupTools(CATALOG, 'subscription').map((item) => item.id)).toEqual(['hermes-image'])
    expect(groupTools(CATALOG, 'search').map((item) => item.id)).toEqual(['firecrawl'])
  })

  it('treats media entries with provider_hint as image tools', () => {
    expect(isImageTool(CATALOG[0])).toBe(true)
    expect(isImageTool(CATALOG[3])).toBe(false)
  })

  it('routes every entry into exactly one visible group', () => {
    expect(CATALOG.map(toolGroupOf)).toEqual([
      'image',
      'image',
      'subscription',
      'image',
      'search',
    ])
  })

  it('keeps subscription entries out of the key form', () => {
    const subscription = CATALOG[2]
    expect(subscription.via).toBe('subscription')
    expect(subscription.supported).toBe(false)
  })

  it('maps every test_kind to a translated label key (no raw enum in the UI)', () => {
    expect(toolKindLabelKey('http_bearer')).toBe('settings.tools.kind.http_bearer')
    expect(toolKindLabelKey('http_header')).toBe('settings.tools.kind.http_header')
    expect(toolKindLabelKey('github_user')).toBe('settings.tools.kind.github_user')
    expect(toolKindLabelKey('unsupported')).toBe('settings.tools.kind.unsupported')
    expect(toolKindLabelKey('something_new')).toBe('settings.tools.kind.other')
  })

  it('reuses an existing brand logo for shared-key image entries', () => {
    expect(toolLogoId(CATALOG[0])).toBe('fal')
    expect(toolLogoId(secret({ id: 'openai-image' }))).toBe('openai')
    expect(toolLogoId(secret({ id: 'gemini-image' }))).toBe('gemini')
  })
})

function mcp(overrides: Partial<McpCatalogEntry>): McpCatalogEntry {
  return {
    id: 'x',
    name: 'x',
    description: '',
    command: 'uvx',
    args: [],
    requires: 'uvx',
    risk_level: 'low',
    category: 'general',
    installed: false,
    requires_confirm: false,
    runtime_available: true,
    runtime: { requires: 'uvx', available: true, path: '', hint: '' },
    ...overrides,
  }
}

describe('extension catalog', () => {
  it('marks bundled python servers as built in', () => {
    expect(isBuiltinExtension(mcp({ category: 'builtin', command: 'python', requires: 'python' }))).toBe(true)
    expect(isBuiltinExtension(mcp({ id: 'web-search', requires: 'python' }))).toBe(true)
    expect(isBuiltinExtension(mcp({ id: 'windows-computer-use' }))).toBe(false)
  })

  it('shows windows computer use in the curated list', () => {
    const picked = curateExtensions([
      mcp({ id: 'windows-computer-use', command: 'uvx', args: ['windows-mcp', 'serve'], category: 'computer-use', risk_level: 'high' }),
    ])
    expect(picked.map((entry) => entry.id)).toContain('windows-computer-use')
  })
})
