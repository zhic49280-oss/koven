/**
 * 设置面板行为测试（W-002）。
 *
 * 覆盖：关闭时不渲染、打开后能选语言、切语言后文案跟着变，
 * 以及设置壳的左导航分组 / 选中态 / 不再内嵌「存储位置」块。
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

/** 只取左导航，避免把内容区的同名字样误当成导航断言。 */
function navOf(html: string): string {
  return html.match(/<nav class="ds-settings__tabs"[\s\S]*?<\/nav>/)?.[0] ?? ''
}

function tabButtonOf(nav: string, id: string): string {
  return nav.match(new RegExp(`<button[^>]*id="settings-tab-${id}"[^>]*>`))?.[0] ?? ''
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

  it('普通模式左导航五组渲染，团队组不出现', () => {
    settingsStore.open('general')
    const nav = navOf(render('zh-CN'))
    expect(nav).not.toBe('')

    const labels = [...nav.matchAll(/class="ds-settings__nav-label">([^<]+)</g)].map(
      (match) => match[1]
    )
    expect(labels).toEqual(['基础', '模型与账号', '代理', '能力', '关于'])
    expect(nav).toContain('data-nav-group="general"')
    expect(nav).toContain('data-nav-group="modelAccount"')
    expect(nav).toContain('data-nav-group="agent"')
    expect(nav).toContain('data-nav-group="capability"')
    // 团队（角色 / 团队预设 / 权限矩阵）只在开发模式出现。
    expect(nav).not.toContain('data-nav-group="team"')
    expect(nav).toContain('data-nav-group="about"')
    expect(nav).not.toContain('data-nav-group="basic"')

    // 键盘顺序与视觉顺序一致：账号页跟在模型/提供方之后，能力组在团队组之前。
    const ids = [...nav.matchAll(/id="settings-tab-([a-z]+)"/g)].map((match) => match[1])
    expect(ids).toEqual([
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
      'about',
    ])
  })

  it('账号页归入模型与账号组，并改名「登录与订阅」', () => {
    settingsStore.open('account')
    const html = render('zh-CN')
    const nav = navOf(html)

    const group =
      nav.match(
        /<div class="ds-settings__nav-group" data-nav-group="modelAccount">[\s\S]*?<\/div>/
      )?.[0] ?? ''
    expect(group).toContain('id="settings-tab-account"')
    expect(group).not.toContain('id="settings-tab-roles"')

    // 导航、页内标题都改新名，旧名不再出现在设置界面里。
    expect(nav).toContain('登录与订阅')
    expect(html).toContain('data-pane="account"')
    expect(html).toContain('登录与订阅')
    expect(html).not.toContain('账号与登录')
  })

  it('英文导航同样按五组渲染并改名', () => {
    settingsStore.open('account')
    const nav = navOf(render('en-US'))
    expect(nav).toContain('General')
    expect(nav).toContain('Models &amp; accounts')
    expect(nav).toContain('Sign-in &amp; subscription')
    expect(nav).not.toContain('Accounts')
  })

  it('当前页签带 aria-current 与 data-active，其它页签不带', () => {
    settingsStore.open('models')
    const nav = navOf(render('zh-CN'))

    const active = tabButtonOf(nav, 'models')
    expect(active).toContain('aria-selected="true"')
    expect(active).toContain('aria-current="page"')
    expect(active).toContain('data-active="true"')

    const inactive = tabButtonOf(nav, 'general')
    expect(inactive).toContain('aria-selected="false"')
    expect(inactive).not.toContain('aria-current')
    expect(inactive).not.toContain('data-active')
  })

  it('侧栏不再包含「存储位置」大块', () => {
    settingsStore.open('general')
    const nav = navOf(render('zh-CN'))
    expect(nav).not.toContain('存储位置')
    expect(nav).not.toContain('%LOCALAPPDATA%')
    expect(nav).not.toContain('ds-settings__nav-foot')
  })
})
