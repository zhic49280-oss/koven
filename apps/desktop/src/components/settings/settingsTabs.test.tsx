/** 设置中心新增页签（od-09 / od-10）的壳测试：SSR，不依赖 jsdom。 */

import { afterEach, describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { settingsStore } from '@/stores/settingsStore'
import SettingsDialog from './SettingsDialog'

function render(tab: 'tools' | 'account'): string {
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
    expect(html).toContain('账号与登录')
  })
})
