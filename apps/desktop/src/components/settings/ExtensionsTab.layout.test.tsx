/**
 * Extensions page compact-row layout tests (SSR, no jsdom).
 *
 * Locks the visual contract from UI language v1:
 * - every extension renders as one row (icon / name / short description / chips / action);
 * - unavailable entries show a status chip + reason tooltip and no action button;
 * - rows are grouped under state headings (Installed / Available / Unavailable);
 * - the stylesheet keeps the 56px row height and collapses to one column below 720px.
 */

import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import type { JSX } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { zhCN } from '@/i18n/locales/zh-CN'
import type { BuiltinCapabilityRecord, CapabilityMcpRecord } from './settingsApi'
import {
  BuiltinCard,
  ExtensionGroup,
  McpCard,
  groupBuiltinCapabilities,
  groupMcpEntries,
  shortDescription,
} from './ExtensionsTab'

function render(node: JSX.Element, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

function builtin(overrides: Partial<BuiltinCapabilityRecord> = {}): BuiltinCapabilityRecord {
  return {
    id: 'browser',
    name: 'Browser',
    tools: ['web_extract', 'web_search'],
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
    id: 'playwright',
    name: 'Playwright',
    description: '浏览器自动化',
    command: 'npx',
    args: ['playwright'],
    requires: 'node',
    risk_level: 'medium',
    category: 'browser',
    installed: false,
    enabled: false,
    requires_confirm: false,
    runtime_available: true,
    runtime: { requires: 'node', available: true, path: '', hint: '' },
    custom: false,
    cwd: '',
    source: 'catalog',
    ...overrides,
  }
}

function mcpHandlers(): {
  busy: string | null
  confirming: boolean
  error: null
  onInstall: () => void
  onToggle: () => void
  onUninstall: () => void
} {
  return { busy: null, confirming: false, error: null, onInstall: () => undefined, onToggle: () => undefined, onUninstall: () => undefined }
}

const CSS = readFileSync(new URL('./extensions.css', import.meta.url), 'utf8')

describe('ExtensionRow structure', () => {
  it('renders icon, name, short description, chips, switch and action in one row', () => {
    const html = render(<BuiltinCard capability={builtin()} onToggle={() => undefined} />)

    expect(html).toContain('data-ext-row="true"')
    expect(html).toContain('ds-extx-row__icon')
    expect(html).toContain('ds-extx-row__name')
    expect(html).toContain('ds-extx-row__desc')
    expect(html).toContain('ds-extx-chip')
    expect(html).toContain('role="switch"')
    expect(html).toContain('data-ext-status="ok"')
  })

  it('keeps the description short and exposes the full text as a tooltip', () => {
    const long = '这是一个非常长的扩展说明用来验证截断行为不会把一整段话铺进一行里'
    const html = render(<BuiltinCard capability={builtin({ tools: [long] })} onToggle={() => undefined} />)

    expect(html).toContain(`title="${long}"`)
    expect(html).toContain('…')
  })
})

describe('unavailable entries', () => {
  it('renders only a status chip + reason tooltip, no installer button', () => {
    const entry = mcp({
      installed: false,
      runtime_available: false,
      runtime: { requires: 'node', available: false, path: '', hint: '未安装 node' },
      requires: 'node',
    })
    const html = render(<McpCard entry={entry} {...mcpHandlers()} />)

    expect(html).toContain(zhCN['settings.ext2.group.unavailable'])
    expect(html).toContain('title="缺少运行时：node"')
    expect(html).toContain('data-ext-status="blocked"')
    expect(html).not.toContain('<button')
    expect(html).not.toContain('role="switch"')
  })

  it('installed entries still get switch and uninstall action', () => {
    const html = render(<McpCard entry={mcp({ installed: true, enabled: true })} {...mcpHandlers()} />)

    expect(html).toContain('role="switch"')
    expect(html).toContain('<button')
    expect(html).toContain('data-ext-status="ok"')
  })
})

describe('ExtensionGroup headings', () => {
  it('renders a small state heading with its count above the rows', () => {
    const html = render(
      <ExtensionGroup id="installed" title={zhCN['settings.ext2.group.installed']} count={2}>
        <div>row</div>
      </ExtensionGroup>
    )

    expect(html).toContain('data-ext-group="installed"')
    expect(html).toContain('ds-extx-group__title')
    expect(html).toContain(zhCN['settings.ext2.group.installed'])
    expect(html).toContain('ds-extx-group__count')
    expect(html).toContain('>2<')
  })
})

describe('grouping', () => {
  it('splits MCP entries into installed / available / unavailable', () => {
    const groups = groupMcpEntries([
      mcp({ id: 'a', installed: true }),
      mcp({ id: 'b', installed: false, runtime_available: true }),
      mcp({ id: 'c', installed: false, runtime_available: false }),
    ])

    expect(groups.installed.map((item) => item.id)).toEqual(['a'])
    expect(groups.available.map((item) => item.id)).toEqual(['b'])
    expect(groups.unavailable.map((item) => item.id)).toEqual(['c'])
  })

  it('treats degraded builtins as unavailable', () => {
    const groups = groupBuiltinCapabilities([
      builtin({ id: 'ok' }),
      builtin({ id: 'bad', available: false, degraded: true }),
    ])

    expect(groups.available.map((item) => item.id)).toEqual(['ok'])
    expect(groups.unavailable.map((item) => item.id)).toEqual(['bad'])
  })
})

describe('shortDescription', () => {
  it('caps CJK descriptions at about 20 characters and appends an ellipsis', () => {
    const result = shortDescription('一二三四五六七八九十一二三四五六七八九十多出来的字')

    expect(Array.from(result).filter((char) => char !== '…')).toHaveLength(20)
    expect(result.endsWith('…')).toBe(true)
  })

  it('leaves short text untouched', () => {
    expect(shortDescription('浏览器自动化')).toBe('浏览器自动化')
  })
})

describe('extensions.css layout contract', () => {
  it('keeps a 56px row height on desktop', () => {
    expect(CSS).toMatch(/\.ds-extx-row\s*\{[^}]*height:\s*56px/)
  })

  it('reserves a 28px icon column and a 24px line glyph inside it', () => {
    expect(CSS).toMatch(/\.ds-extx-row\s*\{[^}]*grid-template-columns:\s*28px/)
    expect(CSS).toMatch(/\.ds-extx-row__icon\s*\{[^}]*width:\s*28px[^}]*height:\s*28px/)
    expect(CSS).toMatch(/\.ds-extx-row__glyph[^{]*\{[^}]*width:\s*24px[^}]*height:\s*24px/)
  })

  it('uses the meta font size for the second line and 8px after the name', () => {
    expect(CSS).toMatch(/\.ds-extx-row__desc\s*\{[^}]*font-size:\s*var\(--fs-meta\)/)
    expect(CSS).toMatch(/\.ds-extx-row__line\s*\{[^}]*gap:\s*var\(--sp-3\)/)
  })

  it('collapses to one column below 720px', () => {
    expect(CSS).toContain('@media (max-width: 720px)')
    expect(CSS).toMatch(/@media \(max-width: 720px\)[\s\S]*\.ds-extx-row\s*\{[^}]*grid-template-areas/)
  })

  it('uses tokens only, no bare hex colours', () => {
    expect(CSS).not.toMatch(/#[0-9a-fA-F]{3,8}\b/)
  })
})
