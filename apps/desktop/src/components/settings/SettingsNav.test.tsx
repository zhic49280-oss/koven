/**
 * Settings nav (7 groups / 14 entries) behavior tests.
 *
 * Rendered with SSR (no jsdom in this repo). `SettingsNavView` is the same
 * component the dialog uses; the dialog only owns the query state.
 */

import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import type { SettingsTab } from '@/stores/settingsStore'
import { SettingsNavView } from './SettingsNav'
import { NAV_GROUPS, TEAM_ONLY_TABS, TAB_HUE, navGroupsForMode } from './navModel'
import type { NavGroup } from './navModel'

const NOOP = (): void => {}

interface RenderOptions {
  tab?: SettingsTab
  query?: string
  locale?: 'zh-CN' | 'en-US'
  groups?: readonly NavGroup[]
  onClearSearch?: () => void
}

function renderNav(options: RenderOptions = {}): string {
  const { tab = 'general', query = '', locale = 'zh-CN', groups = NAV_GROUPS } = options
  return renderToStaticMarkup(
    <I18nProvider initialLocale={locale}>
      <SettingsNavView
        tab={tab}
        groups={groups}
        query={query}
        storagePath="~/.koven/config.toml"
        onClearSearch={options.onClearSearch ?? NOOP}
        onSelect={NOOP}
      />
    </I18nProvider>
  )
}

/** Nav entries in keyboard order (the order the buttons render in). */
function navTabs(html: string): string[] {
  return [...html.matchAll(/id="settings-tab-([a-z]+)"/g)].map((match) => match[1])
}

describe('settings information architecture', () => {
  it('groups are the seven from settings-ia.md, in keyboard order', () => {
    const html = renderNav()
    const groups = [...html.matchAll(/data-nav-group="([a-z]+)"/g)].map((match) => match[1])
    expect(groups).toEqual([
      'workbench',
      'sources',
      'agent',
      'team',
      'runtime',
      'tools',
      'about',
    ])
  })

  it('exposes fourteen entries with the tab ids unchanged', () => {
    expect(navTabs(renderNav())).toEqual([
      'general',
      'gateway',
      'models',
      'account',
      'chat',
      'permissions',
      'memory',
      'roles',
      'runtime',
      'delegate',
      'search',
      'tools',
      'extensions',
      'about',
    ])
  })

  it('folds providers into the models screen instead of giving it a nav entry', () => {
    const html = renderNav()
    expect(html).not.toContain('id="settings-tab-providers"')
    // The id still has a hue so stored tabs and links keep resolving.
    expect(TAB_HUE.providers).toBe('sources')
  })

  it('keeps every nav entry pointing at a group, and roles is the only team-only entry', () => {
    expect(TEAM_ONLY_TABS).toEqual(['roles'])
    expect(TAB_HUE.roles).toBe('team')
    expect(TAB_HUE.general).toBe('workbench')
    expect(TAB_HUE.account).toBe('sources')
    expect(TAB_HUE.extensions).toBe('tools')
  })
})

describe('work mode gating', () => {
  it('工作室模式出现团队组与「仅工作室」标记', () => {
    const html = renderNav({ groups: navGroupsForMode(NAV_GROUPS, 'dev') })
    expect(html).toContain('data-nav-group="team"')
    expect(html).toContain('id="settings-tab-roles"')
    expect(html).toContain('仅工作室')
    expect(navTabs(html)).toHaveLength(14)
  })

  it('日常模式不出现团队组，入口为 13 个', () => {
    const html = renderNav({ groups: navGroupsForMode(NAV_GROUPS, 'normal') })
    expect(html).not.toContain('data-nav-group="team"')
    expect(html).not.toContain('id="settings-tab-roles"')
    expect(html).not.toContain('仅工作室')
    expect(navTabs(html)).toHaveLength(13)
    // 其余六组顺序不变（团队组被摘掉，不重排）。
    const groups = [...html.matchAll(/data-nav-group="([a-z]+)"/g)].map((match) => match[1])
    expect(groups).toEqual(['workbench', 'sources', 'agent', 'runtime', 'tools', 'about'])
  })
})

describe('SettingsNav icons and selection', () => {
  it('renders a 15px lucide icon and a group hue for every entry', () => {
    const html = renderNav()
    for (const id of navTabs(html)) {
      expect(html).toMatch(
        new RegExp(`id="settings-tab-${id}"[^>]*data-nav-hue="${TAB_HUE[id as SettingsTab]}"`)
      )
    }
    // One icon per entry (lucide also emits its own classes on the same node).
    expect(html.match(/kv-nav__icon/g)?.length).toBe(14)
    expect(html).toContain('width="15"')
    expect(html).toContain('height="15"')
    expect(html).toContain('stroke-width="1.5"')
  })

  it('marks only the current entry with aria-current / data-active', () => {
    const html = renderNav({ tab: 'models' })
    expect(html).toMatch(/id="settings-tab-models"[^>]*data-active="true"/)
    expect(html).toMatch(/id="settings-tab-models"[^>]*aria-current="page"/)
    expect(html).not.toMatch(/id="settings-tab-general"[^>]*data-active/)
    expect(html).toMatch(/id="settings-tab-general"[^>]*aria-selected="false"/)
  })
})

describe('SettingsNav search', () => {
  it('filters by entry label', () => {
    const html = renderNav({ query: '模型' })
    expect(html).toContain('id="settings-tab-models"')
    expect(html).not.toContain('id="settings-tab-general"')
    // 整组无命中时，分组标题也一起收起。
    expect(html).not.toContain('data-nav-group="team"')
    expect(html).toContain('data-nav-group="sources"')
  })

  it('filters by group label too', () => {
    const html = renderNav({ query: '运行' })
    expect(navTabs(html)).toEqual(['runtime', 'delegate', 'search'])
  })

  it('matches case-insensitively against English labels', () => {
    const html = renderNav({ query: 'MEMORY', locale: 'en-US' })
    expect(html).toContain('id="settings-tab-memory"')
    expect(html).not.toContain('id="settings-tab-roles"')
  })

  it('shows the localized empty state with a clear action', () => {
    const html = renderNav({ query: 'zzz-not-a-tab' })
    expect(html).toContain('data-nav-empty="true"')
    expect(html).toContain('没有匹配的设置项')
    expect(html).toContain('kv-nav__clear')
    expect(navTabs(html)).toEqual([])
  })

  it('empty state is localized', () => {
    const html = renderNav({ query: 'nope', locale: 'en-US' })
    expect(html).toContain('No matching setting')
    expect(html).toContain('Clear search')
  })
})

describe('SettingsNav footer', () => {
  it('shows the storage path and the app version, without a dead help link', () => {
    const html = renderNav()
    expect(html).toContain('kv-nav__path')
    expect(html).toContain('~/.koven/config.toml')
    expect(html).toContain(`v${__APP_VERSION__}`)
    expect(html).not.toContain('帮助')
  })
})
