/**
 * Settings shell tests (settings-v2, design DOM from docs/ui-redesign/koven-settings.html).
 *
 * SSR only: the shell and every page must render without effects, so a broken page
 * (missing provider, bad key, null deref) fails here before it reaches the app.
 */

import { afterEach, describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { settingsStore } from '@/stores/settingsStore'
import type { SettingsTab } from '@/stores/settingsStore'
import SettingsScreen from './SettingsScreen'
import { filterNav, NAV_IDS } from './navModel'

const TABS: readonly SettingsTab[] = [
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
]

afterEach(() => {
  settingsStore.close()
})

function render(locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(
    <I18nProvider initialLocale={locale}>
      <SettingsScreen />
    </I18nProvider>
  )
}

describe('settings shell', () => {
  it('renders nothing while closed', () => {
    expect(render()).toBe('')
  })

  it('keeps the design chrome: title bar, 138px window-controls gap, nav, content', () => {
    settingsStore.open('general')
    const html = render()
    expect(html).toContain('class="kv-settings-root"')
    expect(html).toContain('data-settings-screen="v2"')
    expect(html).toContain('class="app"')
    expect(html).toContain('class="titlebar"')
    expect(html).toContain('padding-right:138px')
    expect(html).toContain('class="back"')
    expect(html).toContain('data-testid="settings-close"')
    expect(html).toContain('class="tb-search"')
    expect(html).toContain('class="save-state"')
    expect(html).toContain('class="conn-btn"')
    expect(html).not.toContain('class="avatar-btn"')
    expect(html).toContain('class="nav"')
    expect(html).toContain('class="nav-scroll"')
    expect(html).toContain('class="nav-foot"')
    expect(html).toContain('class="content"')
    expect(html).toContain('class="content-inner"')
  })

  it('lists 7 groups and 14 nav entries in design order', () => {
    settingsStore.open('general')
    const html = render()
    expect(html.match(/class="nav-group"/g)?.length).toBe(7)
    expect(html.match(/class="nav-item"/g)?.length).toBe(14)
    for (const id of NAV_IDS) {
      expect(html).toContain(`data-tab="${id}"`)
      expect(html).toContain(`id="settings-tab-${id}"`)
    }
    expect(NAV_IDS.length).toBe(14)
  })

  it('renders the page head of every one of the 14 entries', () => {
    for (const tab of TABS) {
      settingsStore.open(tab)
      const html = render()
      expect(html).toContain('class="page-head"')
      expect(html).toMatch(/<h1>[^<]+<\/h1>/)
      expect(html).toContain(`data-current-page="${tab === 'providers' ? 'models' : tab}"`)
    }
  })

  it('keeps `providers` as the models screen’s second view', () => {
    settingsStore.open('providers')
    const html = render()
    expect(html).toContain('data-current-page="models"')
    expect(html).toContain('aria-pressed="true" data-pane="providers"')
    expect(html).toContain('class="table"')
  })

  it('marks every control the backend cannot serve as data-wired="false"', () => {
    settingsStore.open('general')
    const html = render()
    expect(html).toContain('data-wired="false"')
  })

  it('switches copy with the locale', () => {
    settingsStore.open('general')
    const zh = render('zh-CN')
    const en = render('en-US')
    expect(en).toContain('Settings')
    expect(en).toContain('General &amp; appearance')
    expect(zh).toContain('设置')
    expect(zh).toContain('通用与外观')
  })
})

describe('nav search', () => {
  const label = (key: string): string =>
    ({
      'settings.v2.group.workspace': '工作台',
      'settings.v2.group.sources': '能力来源',
      'settings.v2.group.agent': '智能体',
      'settings.v2.group.team': '团队',
      'settings.v2.group.runtime': '运行环境',
      'settings.v2.group.tools': '工具与扩展',
      'settings.v2.group.about': '关于',
      'settings.v2.nav.general': '通用与外观',
      'settings.v2.nav.gateway': '网关与连接',
      'settings.v2.nav.models': '模型与路由',
      'settings.v2.nav.account': '连接与授权',
      'settings.v2.nav.chat': '对话与上下文',
      'settings.v2.nav.permissions': '权限与工作区',
      'settings.v2.nav.memory': '记忆',
      'settings.v2.nav.roles': '角色与预设',
      'settings.v2.nav.runtime': '终端与浏览器',
      'settings.v2.nav.delegate': '子代理',
      'settings.v2.nav.search': '搜索',
      'settings.v2.nav.tools': '工具与密钥',
      'settings.v2.nav.extensions': '扩展',
      'settings.v2.nav.about': '关于与更新',
    })[key] ?? key

  it('returns every entry for an empty query', () => {
    const result = filterNav('', label)
    expect(result.shown).toBe(14)
    expect(result.groups.length).toBe(7)
  })

  it('filters by entry label and drops empty groups', () => {
    const result = filterNav('记忆', label)
    expect(result.shown).toBe(1)
    expect(result.groups.length).toBe(1)
    expect(result.groups[0]?.items[0]?.id).toBe('memory')
  })

  it('shows nothing for a query that matches no entry', () => {
    const result = filterNav('zzz', label)
    expect(result.shown).toBe(0)
    expect(result.groups.length).toBe(0)
  })
})
