/** 设置中心新增页签（od-09 / od-10）的壳测试：SSR，不依赖 jsdom。 */

import { afterEach, describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { settingsStore } from '@/stores/settingsStore'
import SettingsDialog from './SettingsDialog'

function render(tab: 'tools' | 'account' | 'providers' | 'search' | 'chat' | 'permissions'): string {
  settingsStore.open(tab)
  return renderToStaticMarkup(
    <I18nProvider initialLocale="zh-CN">
      <SettingsDialog />
    </I18nProvider>
  )
}

afterEach(() => {
  settingsStore.close()
})

describe('settings tabs (od-09 / od-10)', () => {
  it('exposes tools and account tabs', () => {
    const html = render('tools')
    expect(html).toContain('id="settings-tab-tools"')
    expect(html).toContain('id="settings-tab-account"')
    expect(html).toContain('data-settings-tab="tools"')
  })

  it('renders the tools pane shell', () => {
    const html = render('tools')
    expect(html).toContain('data-pane="tools"')
    expect(html).toContain('工具与密钥')
  })

  it('renders the account pane shell', () => {
    const html = render('account')
    expect(html).toContain('data-pane="account"')
    expect(html).toContain('登录与订阅')
  })

  it('exposes providers and search as their own panes', () => {
    const providers = render('providers')
    expect(providers).toContain('id="settings-tab-providers"')
    expect(providers).toContain('data-pane="providers"')
    expect(providers).toContain('提供方')

    const search = render('search')
    expect(search).toContain('id="settings-tab-search"')
    expect(search).toContain('data-pane="search"')
    expect(search).toContain('搜索来源')
  })

  it('renders the chat pane under the agent group, before memory', () => {
    const html = render('chat')
    expect(html).toContain('id="settings-tab-chat"')
    expect(html).toContain('data-pane="chat"')
    expect(html).toContain('对话与上下文')

    const nav = html.match(/<nav class="ds-settings__tabs"[\s\S]*?<\/nav>/)?.[0] ?? ''
    const ids = [...nav.matchAll(/id="settings-tab-([a-z]+)"/g)].map((match) => match[1])
    expect(ids.indexOf('chat')).toBeGreaterThan(-1)
    expect(ids.indexOf('chat')).toBeLessThan(ids.indexOf('memory'))
  })

  it('orders the agent group chat → permissions → delegate → runtime → memory', () => {
    const html = render('permissions')
    const nav = html.match(/<nav class="ds-settings__tabs"[\s\S]*?<\/nav>/)?.[0] ?? ''
    const ids = [...nav.matchAll(/id="settings-tab-([a-z]+)"/g)].map((match) => match[1])
    const agent = ids.filter((id) =>
      ['chat', 'permissions', 'delegate', 'runtime', 'memory'].includes(id)
    )
    expect(agent).toEqual(['chat', 'permissions', 'delegate', 'runtime', 'memory'])
    expect(ids.indexOf('account')).toBeLessThan(ids.indexOf('chat'))
    expect(ids.indexOf('memory')).toBeLessThan(ids.indexOf('tools'))

    expect(html).toContain('data-pane="permissions"')
    expect(html).toContain('工具与权限')
  })
})
