/**
 * Settings shell tests (UI 重写 W1).
 *
 * 覆盖：关闭时不渲染、标题栏（返回 / 搜索 / 当前页）、页头（分组 + 标题 + 说明）、
 * 左导航 7 组 14 入口、团队组按工作模式过滤、以及「模型与路由」一屏两视图
 * （`providers` 不再占导航，但仍能落到第二视图）。用 SSR 渲染，不依赖 jsdom。
 */

import { afterEach, describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { settingsStore } from '@/stores/settingsStore'
import { WINDOW_CONTROLS_RESERVED_PX } from '../../../shared/titlebar'
import SettingsDialog from './SettingsDialog'

afterEach(() => {
  settingsStore.close()
})

function render(locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(
    <I18nProvider initialLocale={locale}>
      <SettingsDialog />
    </I18nProvider>
  )
}

function navOf(html: string): string {
  return html.match(/<nav class="kv-nav__scroll"[\s\S]*?<\/nav>/)?.[0] ?? ''
}

function tabButtonOf(nav: string, id: string): string {
  return nav.match(new RegExp(`<button[^>]*id="settings-tab-${id}"[^>]*>`))?.[0] ?? ''
}

/** The `<div class="kv-pane" ...>` open tag of one models view. */
function paneTag(html: string, view: 'assign' | 'providers'): string {
  return html.match(new RegExp(`<div class="kv-pane"[^>]*data-model-view="${view}"[^>]*>`))?.[0] ?? ''
}

describe('settings shell', () => {
  it('关闭时什么都不渲染', () => {
    expect(render()).toBe('')
  })

  it('渲染自带标题栏：返回、标题、搜索、当前页', () => {
    settingsStore.open('general')
    const html = render()
    expect(html).toContain('class="kv-titlebar"')
    expect(html).toContain('data-testid="settings-close"')
    expect(html).toContain('kv-titlebar__search')
    expect(html).toContain('data-current-page="general"')
    expect(html).toContain('kv-nav')
    expect(html).toContain('kv-content__inner')
  })

  it('页头给出分组小标题、页面标题与说明', () => {
    settingsStore.open('general')
    const html = render()
    expect(html).toContain('kv-page-head__eyebrow')
    expect(html).toContain('工作台')
    expect(html).toMatch(/<h1>通用与外观<\/h1>/)
    expect(html).toContain('数据目录')
  })

  it('打开后显示通用页内容（语言选项仍在）', () => {
    settingsStore.open('general')
    const html = render()
    expect(html).toContain('界面语言')
    expect(html).toContain('中文')
    expect(html).toContain('English')
  })

  it('英文界面用英文文案', () => {
    settingsStore.open('general')
    const html = render('en-US')
    expect(html).toContain('Settings')
    expect(html).toContain('Language')
    expect(html).toContain('General &amp; appearance')
  })

  it('普通模式左导航六组，团队组不出现', () => {
    settingsStore.open('general')
    const nav = navOf(render())
    expect(nav).not.toBe('')
    const groups = [...nav.matchAll(/data-nav-group="([a-z]+)"/g)].map((match) => match[1])
    expect(groups).toEqual(['workbench', 'sources', 'agent', 'runtime', 'tools', 'about'])
    expect(nav).not.toContain('settings-tab-roles')
  })

  it('当前页签带 aria-current 与 data-active，其它页签不带', () => {
    settingsStore.open('models')
    const nav = navOf(render())
    const active = tabButtonOf(nav, 'models')
    expect(active).toContain('aria-selected="true"')
    expect(active).toContain('aria-current="page"')
    expect(active).toContain('data-active="true"')

    const inactive = tabButtonOf(nav, 'gateway')
    expect(inactive).toContain('aria-selected="false"')
    expect(inactive).not.toContain('aria-current')
    expect(inactive).not.toContain('data-active')
  })

  it('日常模式下 roles 落到通用页，不会渲染团队配置', () => {
    settingsStore.open('roles')
    const html = render()
    expect(html).toContain('data-settings-tab="general"')
    expect(html).not.toContain('角色与预设')
  })

  it('标题栏右侧给原生窗口按钮留白，拖动带也不压按钮', () => {
    settingsStore.open('general')
    const html = render()
    // The reserve comes from shared/titlebar, not a magic number here.
    expect(html).toContain(`padding-right:${WINDOW_CONTROLS_RESERVED_PX}px`)
    expect(html).toMatch(
      new RegExp(`class="kv-settings__drag"[^>]*right:${WINDOW_CONTROLS_RESERVED_PX}px`)
    )
  })
})

describe('「模型与路由」一屏两视图', () => {
  it('models 页有切换器，默认停在「模型分配」', () => {
    settingsStore.open('models')
    const html = render()
    expect(html).toContain('data-settings-tab="models"')
    expect(html).toMatch(/<h1>模型与路由<\/h1>/)
    expect(html).toContain('data-model-pane="assign"')
    expect(html).toContain('data-model-pane="providers"')
    // 默认停在「模型分配」：assign 按下、providers 未按下。
    expect(html).toMatch(/<button[^>]*aria-pressed="true"[^>]*data-model-pane="assign">/)
    expect(html).toMatch(/<button[^>]*aria-pressed="false"[^>]*data-model-pane="providers">/)
    expect(paneTag(html, 'providers')).toContain('hidden')
    expect(paneTag(html, 'assign')).not.toContain('hidden')
  })

  it('providers 页签不占导航，但落到第二视图并高亮 models', () => {
    settingsStore.open('providers')
    const html = render()
    const nav = navOf(html)
    expect(nav).not.toContain('settings-tab-providers')
    expect(tabButtonOf(nav, 'models')).toContain('aria-current="page"')
    expect(html).toContain('data-model-view="providers"')
    expect(paneTag(html, 'providers')).not.toContain('hidden')
    expect(html).toContain('data-pane="providers"')
  })

  it('两个视图不会同时发请求：第二视图首次访问才挂载', () => {
    settingsStore.open('models')
    const html = render()
    // 默认只挂载「模型分配」，来源视图在首次切换前不渲染内容。
    expect(html).toContain('data-pane="models"')
    expect(html).not.toContain('data-pane="providers"')
  })
})
