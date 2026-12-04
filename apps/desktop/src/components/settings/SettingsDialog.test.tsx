/**
 * 设置面板行为测试（W-002）。
 *
 * 只测三件事：关闭时不渲染、打开后能选语言、切语言后文案跟着变。
 * 用 SSR 渲染，不依赖 jsdom。
 */

import { afterEach, describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { settingsStore } from '@/stores/settingsStore'
import SettingsDialog from './SettingsDialog'

afterEach(() => {
  settingsStore.close()
})

function render(locale: 'zh-CN' | 'en-US'): string {
  return renderToStaticMarkup(
    <I18nProvider initialLocale={locale}>
      <SettingsDialog />
    </I18nProvider>
  )
}

describe('SettingsDialog', () => {
  it('关闭时什么都不渲染', () => {
    expect(render('zh-CN')).toBe('')
  })

  it('打开后显示设置与语言选项', () => {
    settingsStore.open('general')
    expect(settingsStore.getSnapshot().open).toBe(true)
    const html = render('zh-CN')
    expect(html).toContain('设置')
    expect(html).toContain('界面语言')
    expect(html).toContain('中文')
    expect(html).toContain('English')
  })

  it('英文界面用英文文案', () => {
    settingsStore.open('general')
    const html = render('en-US')
    expect(html).toContain('Settings')
    expect(html).toContain('Language')
  })

  it('页签可切换：打开模型页后导航与内容同步', () => {
    settingsStore.open('general')
    expect(render('zh-CN')).toContain('data-settings-tab="general"')
    settingsStore.setTab('models')
    const html = render('zh-CN')
    expect(html).toContain('data-settings-tab="models"')
    expect(html).toContain('团队默认模型')
    expect(html).toContain('aria-selected="true"')
    expect(html).not.toContain('还在开发中')
  })

  it('提供方与搜索是独立页签，不挤在模型页里', () => {
    settingsStore.open('providers')
    const providers = render('zh-CN')
    expect(providers).toContain('data-pane="providers"')
    expect(providers).toContain('提供方')

    settingsStore.setTab('search')
    const search = render('zh-CN')
    expect(search).toContain('data-pane="search"')
    expect(search).toContain('搜索来源')
  })
})
