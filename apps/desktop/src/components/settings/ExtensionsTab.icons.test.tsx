/**
 * Extension icon rules (batch 3, B1/B4).
 *
 * The extension page must never fall back to a first-letter / CJK block:
 * - a shipped brand image wins (`assets/tools` → `assets/providers`);
 * - built-in capabilities use a functional line glyph;
 * - skills / plugins use a source glyph (built-in / market / local / team).
 */

import { describe, expect, it } from 'vitest'
import type { JSX } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { enUS } from '@/i18n/locales/en-US'
import { zhCN } from '@/i18n/locales/zh-CN'
import type { BuiltinCapabilityRecord, CapabilityMcpRecord } from './settingsApi'
import { BuiltinCard, McpCard, splitByState } from './ExtensionsTab'
import {
  builtinCategoryRank,
  builtinIsActive,
  mcpCategoryRank,
  mcpIsActive,
  sortByRank,
} from './ExtensionsTab'
import { builtinIcon, brandLogoSrc, iconSvg, mcpIcon, pluginIcon, skillIcon } from './toolIcons'

function render(node: JSX.Element): string {
  return renderToStaticMarkup(<I18nProvider initialLocale="zh-CN">{node}</I18nProvider>)
}

function builtin(overrides: Partial<BuiltinCapabilityRecord> = {}): BuiltinCapabilityRecord {
  return {
    id: 'browser',
    name: '浏览器',
    tools: ['web_extract'],
    enabled: true,
    disableable: true,
    risk: '',
    available: true,
    degraded: false,
    reason: '',
    code: '',
    codes: [],
    degraded_reason: '',
    ...overrides,
  }
}

function mcp(overrides: Partial<CapabilityMcpRecord> = {}): CapabilityMcpRecord {
  return {
    id: 'github',
    name: 'GitHub',
    description: '仓库与 Issue',
    command: 'npx',
    args: [],
    requires: 'npx',
    risk_level: 'medium',
    category: 'vcs',
    installed: false,
    enabled: false,
    requires_confirm: false,
    runtime_available: true,
    runtime: { requires: 'npx', available: true, path: '', hint: '' },
    custom: false,
    cwd: '',
    source: 'catalog',
    ...overrides,
  }
}

describe('icon resolution', () => {
  it('maps every built-in capability id to a non-empty line glyph', () => {
    for (const id of ['files', 'terminal', 'search', 'web_extract', 'browser', 'computer_use']) {
      const icon = builtinIcon(id)
      expect(icon.kind).toBe('svg')
      if (icon.kind === 'svg') {
        expect(icon.name).toBe(id)
        expect(iconSvg(icon.name)).toContain('<svg')
      }
    }
  })

  it('falls back to the generic extension glyph for unknown capability ids', () => {
    expect(builtinIcon('something-new')).toEqual({ kind: 'svg', name: 'extension' })
    expect(iconSvg('extension')).toContain('<svg')
  })

  it('prefers a shipped brand image for MCP entries, then the category glyph', () => {
    const github = mcpIcon('github', 'vcs')
    expect(github.kind).toBe('logo')
    if (github.kind === 'logo') {
      expect(github.src).toContain('assets/tools/github.png')
    }

    expect(mcpIcon('playwright', 'browser')).toEqual({ kind: 'svg', name: 'browser' })
    expect(mcpIcon('sqlite-readonly', 'database')).toEqual({ kind: 'svg', name: 'files' })
    expect(mcpIcon('mystery', 'unknown-category')).toEqual({ kind: 'svg', name: 'extension' })
  })

  it('uses the four source glyphs for skills and the local glyph for plugins', () => {
    expect(skillIcon('builtin', 'builtin/reviewer')).toEqual({ kind: 'svg', name: 'source-builtin' })
    expect(skillIcon('plugin', 'plugin/my-skill')).toEqual({ kind: 'svg', name: 'source-market' })
    expect(skillIcon('user', 'my-skill')).toEqual({ kind: 'svg', name: 'source-local' })
    expect(skillIcon('team', 'team/shared')).toEqual({ kind: 'svg', name: 'source-team' })
    expect(pluginIcon()).toEqual({ kind: 'svg', name: 'source-local' })

    for (const name of ['source-builtin', 'source-market', 'source-local', 'source-team'] as const) {
      expect(iconSvg(name)).toContain('<svg')
    }
  })

  it('keeps the provider fallback in the shared brand chain', () => {
    expect(brandLogoSrc('openai-image')).toContain('assets/providers/openai.ico')
    expect(brandLogoSrc('definitely-missing-brand')).toBeUndefined()
  })
})

describe('row markup', () => {
  it('renders an inline glyph instead of the first character of the name', () => {
    const html = render(<BuiltinCard capability={builtin()} onToggle={() => undefined} />)

    expect(html).toContain('ds-extx-row__glyph')
    expect(html).toContain('<svg')
    // Nothing may be rendered as direct text inside the icon tile.
    expect(html).not.toMatch(/class="ds-extx-row__icon[^"]*"[^>]*>[^<]/)
  })

  it('renders the brand image for a catalog entry that ships one', () => {
    const html = render(
      <McpCard
        entry={mcp()}
        busy={null}
        confirming={false}
        error={null}
        onInstall={() => undefined}
        onToggle={() => undefined}
        onUninstall={() => undefined}
      />
    )

    expect(html).toContain('ds-extx-row__logo')
    expect(html).toContain('assets/tools/github.png')
    expect(html).not.toMatch(/class="ds-extx-row__icon[^"]*"[^>]*>[^<]/)
  })
})

describe('two-bucket grouping', () => {
  it('uses the combined page title and the closed group label in both locales', () => {
    expect(zhCN['settings.ext2.titleCount']).toBe('扩展中心 · {count} 项')
    expect(enUS['settings.ext2.titleCount']).toBe('Extension center · {count} items')
    expect(zhCN['settings.ext2.group.closed']).toBe('已关闭')
    expect(enUS['settings.ext2.group.closed']).toBe('Off')
  })

  it('splits rows into available and closed without dropping any', () => {
    const buckets = splitByState([1, 2, 3, 4], (item) => item % 2 === 0)
    expect(buckets.available).toEqual([2, 4])
    expect(buckets.closed).toEqual([1, 3])
  })

  it('treats disabled or degraded rows as closed', () => {
    expect(builtinIsActive(builtin())).toBe(true)
    expect(builtinIsActive(builtin({ enabled: false }))).toBe(false)
    expect(builtinIsActive(builtin({ degraded: true }))).toBe(false)
    expect(mcpIsActive(mcp({ installed: true, enabled: false }))).toBe(false)
    expect(mcpIsActive(mcp({ runtime_available: false }))).toBe(false)
    expect(mcpIsActive(mcp({ runtime_available: true }))).toBe(true)
  })

  it('sorts rows files → network → execution → other inside each group', () => {
    const rows = [{ id: 'terminal' }, { id: 'browser' }, { id: 'files' }, { id: 'other' }]
    expect(sortByRank(rows, (item) => builtinCategoryRank(item.id)).map((item) => item.id)).toEqual([
      'files',
      'browser',
      'terminal',
      'other',
    ])
    expect(['vcs', 'browser', 'filesystem', 'misc'].sort((a, b) => mcpCategoryRank(a) - mcpCategoryRank(b))).toEqual([
      'filesystem',
      'browser',
      'vcs',
      'misc',
    ])
  })
})
