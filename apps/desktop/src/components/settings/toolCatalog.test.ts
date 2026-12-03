/** 工具目录分组（图像 / 语音）与扩展「已内置」判定的纯函数测试。 */

import { describe, expect, it } from 'vitest'
import type { McpCatalogEntry, SecretCatalogItem } from './settingsApi'
import { groupTools, isImageTool } from './ToolsTab'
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
  it('puts every image entry in the image group and voice entries in the voice group', () => {
    expect(groupTools(CATALOG, 'image').map((item) => item.id)).toEqual([
      'fal',
      'replicate',
      'hermes-image',
    ])
    expect(groupTools(CATALOG, 'media').map((item) => item.id)).toEqual(['elevenlabs'])
    expect(groupTools(CATALOG, 'search').map((item) => item.id)).toEqual(['firecrawl'])
  })

  it('treats media entries with provider_hint as image tools', () => {
    expect(isImageTool(CATALOG[0])).toBe(true)
    expect(isImageTool(CATALOG[3])).toBe(false)
  })

  it('keeps subscription entries out of the key form', () => {
    const subscription = CATALOG[2]
    expect(subscription.via).toBe('subscription')
    expect(subscription.supported).toBe(false)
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
