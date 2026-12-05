/**
 * 设置各页签在新壳里的落点（UI 重写 W1）：页头由 SettingsDialog 统一渲染，
 * 每个页签只负责自己的面板与取数。SSR，不依赖 jsdom。
 */

import { afterEach, describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { settingsStore } from '@/stores/settingsStore'
import type { SettingsTab } from '@/stores/settingsStore'
import SettingsDialog from './SettingsDialog'

function render(tab: SettingsTab): string {
  settingsStore.open(tab)
  return renderToStaticMarkup(
    <I18nProvider initialLocale="zh-CN">
      <SettingsDialog />
    </I18nProvider>
  )
}

function navOf(html: string): string {
  return html.match(/<nav class="kv-nav__scroll"[\s\S]*?<\/nav>/)?.[0] ?? ''
}

afterEach(() => {
  settingsStore.close()
})

describe('settings tabs render inside the new shell', () => {
  it('每个入口都渲染自己的 pane 与页头标题', () => {
    const cases: { tab: SettingsTab; pane: string; title: string }[] = [
      { tab: 'general', pane: 'data-settings-paths', title: '通用与外观' },
      { tab: 'gateway', pane: 'data-pane="gateway"', title: '网关与连接' },
      { tab: 'models', pane: 'data-pane="models"', title: '模型与路由' },
      { tab: 'account', pane: 'data-pane="account"', title: '连接与授权' },
      { tab: 'chat', pane: 'data-pane="chat"', title: '对话与上下文' },
      { tab: 'permissions', pane: 'data-pane="permissions"', title: '权限与工作区' },
      { tab: 'memory', pane: 'data-pane="memory"', title: '记忆' },
      { tab: 'runtime', pane: 'data-pane="runtime"', title: '终端与浏览器' },
      { tab: 'delegate', pane: 'data-pane="delegate"', title: '子代理' },
      { tab: 'search', pane: 'data-pane="search"', title: '搜索' },
      { tab: 'tools', pane: 'data-pane="tools"', title: '工具与密钥' },
      { tab: 'extensions', pane: 'data-pane="extensions"', title: '扩展' },
      { tab: 'about', pane: 'data-pane="about"', title: '关于与更新' },
    ]
    for (const item of cases) {
      const html = render(item.tab)
      expect(html, `${item.tab} pane`).toContain(item.pane)
      expect(html, `${item.tab} title`).toContain(`<h1>${item.title}</h1>`)
      // 页头只出现一次：各 Tab 不再自己再画一层大标题。
      expect(html.match(/<h1>/g)?.length, `${item.tab} single h1`).toBe(1)
    }
  })

  it('页头标题不重复造词：导航与页头同名', () => {
    const html = render('search')
    const nav = navOf(html)
    expect(nav).toMatch(/id="settings-tab-search"[^>]*>[\s\S]*?<span class="kv-nav__text">搜索<\/span>/)
    expect(html).toMatch(/<h1>搜索<\/h1>/)
  })

  it('页签顺序与键盘顺序一致', () => {
    const html = render('chat')
    const ids = [...navOf(html).matchAll(/id="settings-tab-([a-z]+)"/g)].map((match) => match[1])
    expect(ids.indexOf('chat')).toBeLessThan(ids.indexOf('permissions'))
    expect(ids.indexOf('permissions')).toBeLessThan(ids.indexOf('memory'))
    expect(ids.indexOf('models')).toBeLessThan(ids.indexOf('account'))
    expect(ids.indexOf('account')).toBeLessThan(ids.indexOf('chat'))
    expect(ids.indexOf('memory')).toBeLessThan(ids.indexOf('runtime'))
  })
})
