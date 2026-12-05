/**
 * 设置中心静态预览 + 结构断言（UI 重写 W1）。
 *
 * 把「壳 + 各页」渲染成一份 HTML（tokens / scale / settings / extensions 内联），
 * 输出到仓库根 `.tmp/settings-preview.html`（.gitignore 内，不进版本库、不碰
 * docs/design 快照），用来人工对比设计与排查排版；同时断言新壳的关键结构，
 * 避免只靠描述争论样式。
 */

import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import type { Locale } from '@/i18n/types'
import { settingsStore } from '@/stores/settingsStore'
import type { SettingsTab } from '@/stores/settingsStore'
import SettingsDialog from './SettingsDialog'

function readCss(relative: string): string {
  return readFileSync(fileURLToPath(new URL(relative, import.meta.url)), 'utf8')
}

function render(tab: SettingsTab, locale: Locale = 'zh-CN'): string {
  settingsStore.open(tab)
  const html = renderToStaticMarkup(
    <I18nProvider initialLocale={locale}>
      <SettingsDialog />
    </I18nProvider>
  )
  settingsStore.close()
  return html
}

function frame(label: string, html: string): string {
  return `<div class="p4-item"><div class="p4-label">${label}</div><div class="p4-frame"><div class="p4-panel-wrap">${html}</div></div></div>`
}

const TABS: { tab: SettingsTab; label: string }[] = [
  { tab: 'general', label: '工作台 › 通用与外观' },
  { tab: 'gateway', label: '工作台 › 网关与连接' },
  { tab: 'models', label: '能力来源 › 模型与路由（模型分配）' },
  { tab: 'providers', label: '能力来源 › 模型与路由（来源与模型）' },
  { tab: 'account', label: '能力来源 › 连接与授权' },
  { tab: 'chat', label: '智能体 › 对话与上下文' },
  { tab: 'permissions', label: '智能体 › 权限与工作区' },
  { tab: 'memory', label: '智能体 › 记忆' },
  { tab: 'runtime', label: '运行环境 › 终端与浏览器' },
  { tab: 'delegate', label: '运行环境 › 子代理' },
  { tab: 'search', label: '运行环境 › 搜索' },
  { tab: 'tools', label: '工具与扩展 › 工具与密钥' },
  { tab: 'extensions', label: '工具与扩展 › 扩展' },
  { tab: 'about', label: '关于 › 关于与更新' },
]

describe('设置中心静态预览', () => {
  it('渲染新壳并写出 .tmp/settings-preview.html', () => {
    const screens = TABS.map((item) => ({ ...item, html: render(item.tab) }))
    const frames = screens.map((item) => frame(item.label, item.html)).join('\n')
    const dark = render('general', 'zh-CN')

    const html = `<!doctype html>
<html lang="zh-CN" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>设置中心 预览</title>
<style>
${readCss('../../theme/tokens.css')}
${readCss('../../theme/scale.css')}
${readCss('./settings.css')}
${readCss('./extensions.css')}
body { margin: 0; background: var(--ds-bg-canvas); color: var(--ds-text); }
.p4-gallery { display: flex; flex-direction: column; gap: 20px; padding: 20px; }
.p4-label { font-family: var(--font-mono); color: var(--ds-text-muted); margin-bottom: 6px; }
.p4-frame { width: 1280px; height: 820px; overflow: hidden; border-radius: 10px; border: 1px solid var(--ds-border); background: var(--ds-bg-canvas); position: relative; }
.p4-panel-wrap { height: 820px; overflow: hidden; position: relative; }
.p4-panel-wrap > .kv-settings-scrim { position: absolute; }
</style>
</head>
<body>
<main class="p4-gallery">
${frames}
</main>
</body>
</html>
`

    const target = fileURLToPath(new URL('../../../../../.tmp/settings-preview.html', import.meta.url))
    mkdirSync(dirname(target), { recursive: true })
    writeFileSync(target, html, 'utf8')

    // 新壳结构：标题栏 + 导航 + 内容区 + 页头，每屏各一份。
    expect(dark).toContain('kv-titlebar')
    expect(dark).toContain('kv-nav__scroll')
    expect(dark).toContain('kv-content__inner')
    expect(dark).toContain('kv-page-head')
    expect(dark.match(/kv-settings-scrim/g)?.length).toBe(1)

    // 十四屏全部成功渲染，没有 [object Object] 之类的拼接错误。
    expect(screens).toHaveLength(14)
    expect(html).not.toContain('[object Object]')
    for (const screen of screens) {
      expect(screen.html, screen.tab).toContain('data-settings-tab=')
    }

    // 一屏两视图：来源视图只在 providers 落点里可见。
    const providers = screens.find((screen) => screen.tab === 'providers')?.html ?? ''
    const providersPane =
      providers.match(/<div class="kv-pane"[^>]*data-model-view="providers"[^>]*>/)?.[0] ?? ''
    expect(providersPane).toContain('data-model-view="providers"')
    expect(providersPane).not.toContain('hidden')
  })
})
