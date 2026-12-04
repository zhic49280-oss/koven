/**
 * Settings nav (od-14 variant C) behavior tests: icon blocks, search filtering,
 * group collapse and the pinned version footer.
 *
 * Rendered with SSR (no jsdom in this repo). `SettingsNavView` is the same
 * component the dialog uses; the wrapper only owns the query/collapse state.
 */

import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import type { SettingsTab } from '@/stores/settingsStore'
import { SettingsNavView } from './SettingsNav'
import { NAV_GROUPS, TAB_HUE, navGroupsForMode } from './navModel'
import type { NavGroup, NavHue } from './navModel'

const NOOP = (): void => {}

interface RenderOptions {
  tab?: SettingsTab
  query?: string
  collapsed?: NavHue[]
  locale?: 'zh-CN' | 'en-US'
  groups?: readonly NavGroup[]
}

function renderNav(options: RenderOptions = {}): string {
  const {
    tab = 'general',
    query = '',
    collapsed = [],
    locale = 'zh-CN',
    groups = NAV_GROUPS,
  } = options
  return renderToStaticMarkup(
    <I18nProvider initialLocale={locale}>
      <SettingsNavView
        tab={tab}
        groups={groups}
        query={query}
        collapsed={new Set<NavHue>(collapsed)}
        onQueryChange={NOOP}
        onToggleGroup={NOOP}
        onSelect={NOOP}
      />
    </I18nProvider>
  )
}

const ALL_TABS: SettingsTab[] = [
  'general',
  'gateway',
  'models',
  'providers',
  'account',
  'chat',
  'permissions',
  'delegate',
  'runtime',
  'memory',
  'tools',
  'search',
  'extensions',
  'roles',
  'about',
]

describe('SettingsNav icon blocks', () => {
  it('renders a 20x20 icon block for every tab, tinted by its group token', () => {
    const html = renderNav()
    for (const id of ALL_TABS) {
      const block = html.match(
        new RegExp(`<span class="ds-settings__tab-icon" data-nav-icon="${id}"[^>]*>([\\s\\S]*?)</span>`)
      )?.[1]
      expect(block, `missing icon block for ${id}`).toBeTruthy()
      // lucide renders 24-unit paths; the block sizes them to 14 with 1.5 stroke.
      expect(block).toContain('width="16"')
      expect(block).toContain('height="16"')
      expect(block).toContain('stroke-width="1.5"')
      expect(block).toContain('<svg')
    }
  })

  it('puts the group hue on the tab so CSS can map it to an existing token', () => {
    const html = renderNav()
    for (const id of ALL_TABS) {
      expect(html).toMatch(
        new RegExp(`id="settings-tab-${id}"[^>]*data-nav-hue="${TAB_HUE[id]}"`)
      )
    }
    expect(html.match(/data-nav-hue="modelAccount"/g)?.length).toBe(3)
    expect(html.match(/data-nav-hue="capability"/g)?.length).toBe(3)
    expect(html.match(/data-nav-hue="agent"/g)?.length).toBe(5)
    expect(html.match(/data-nav-hue="team"/g)?.length).toBe(1)
    expect(html.match(/data-nav-hue="about"/g)?.length).toBe(1)
    expect(html.match(/data-nav-hue="general"/g)?.length).toBe(2)
  })

  it('keeps tab ids, order and selected state unchanged', () => {
    const html = renderNav({ tab: 'models' })
    const ids = [...html.matchAll(/id="settings-tab-([a-z]+)"/g)].map((match) => match[1])
    expect(ids).toEqual(ALL_TABS)
    expect(html).toMatch(/id="settings-tab-models"[^>]*data-active="true"/)
    expect(html).toMatch(/id="settings-tab-general"[^>]*aria-selected="false"/)
  })
})

describe('SettingsNav search', () => {
  it('filters tabs by the current-language label', () => {
    const html = renderNav({ query: '模型' })
    expect(html).toContain('id="settings-tab-models"')
    expect(html).not.toContain('id="settings-tab-general"')
    expect(html).not.toContain('id="settings-tab-tools"')
    // Group headings of non-matching groups are dropped with their children.
    expect(html).not.toContain('data-nav-group="team"')
    expect(html).toContain('data-nav-group="modelAccount"')
  })

  it('matches case-insensitively against English labels', () => {
    const html = renderNav({ query: 'MODEL', locale: 'en-US' })
    expect(html).toContain('id="settings-tab-models"')
    // "Models &amp; accounts" heading stays; unrelated tabs disappear.
    expect(html).not.toContain('id="settings-tab-roles"')
  })

  it('renders one muted empty row when nothing matches', () => {
    const html = renderNav({ query: 'zzz-not-a-tab' })
    expect(html).toContain('ds-settings__nav-empty')
    expect(html).toContain('没有匹配的设置')
    expect(html).not.toContain('id="settings-tab-')
  })

  it('empty row is localized', () => {
    expect(renderNav({ query: 'nope', locale: 'en-US' })).toContain('No matching settings')
  })
})

describe('SettingsNav collapse', () => {
  it('hides the children of a collapsed group but keeps its heading', () => {
    const html = renderNav({ collapsed: ['capability'] })
    expect(html).toContain('data-nav-group="capability"')
    expect(html).toContain('aria-expanded="false"')
    expect(html).not.toContain('id="settings-tab-tools"')
    expect(html).not.toContain('id="settings-tab-search"')
    expect(html).not.toContain('id="settings-tab-extensions"')
    // Other groups stay open.
    expect(html).toContain('id="settings-tab-general"')
    expect(html).toContain('id="settings-tab-roles"')
  })

  it('an active search reopens collapsed groups so matches are visible', () => {
    const html = renderNav({ query: '工具', collapsed: ['capability'] })
    expect(html).toContain('id="settings-tab-tools"')
  })
})

describe('SettingsNav footer', () => {
  it('pins the app version at the bottom, without a dead help link', () => {
    const html = renderNav()
    expect(html).toContain('ds-settings__navfoot')
    expect(html).toContain(`v${__APP_VERSION__}`)
    expect(html).not.toContain('帮助')
  })
})


describe('work mode gating', () => {
  it('普通模式不出现团队分组与角色页', () => {
    const html = renderNav({ groups: navGroupsForMode(NAV_GROUPS, 'normal') })
    expect(html).not.toContain('settings-tab-roles')
    expect(html).not.toContain('data-nav-group="team"')
  })

  it('开发模式保留团队分组', () => {
    const html = renderNav({ groups: navGroupsForMode(NAV_GROUPS, 'dev') })
    expect(html).toContain('settings-tab-roles')
    expect(html).toContain('data-nav-group="team"')
  })
})
