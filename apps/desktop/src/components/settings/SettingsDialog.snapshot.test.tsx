/**
 * 设置中心静态快照：把「导航 + 通用页」渲染成独立 HTML（tokens/scale/settings 内联），
 * 供设计对比与人工点测，避免每次都靠描述争论样式。
 *
 * Output: docs/design/od/screenshots/p4-06-settings-nav.html
 * Run: npm --prefix apps/desktop run test
 */

import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

import { renderMarkup } from '@/test/render'
import { settingsStore } from '@/stores/settingsStore'
import SettingsDialog from './SettingsDialog'

function readCss(path: string): string {
  return readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8')
}

function frame(label: string, html: string): string {
  return `<div class="p4-item"><div class="p4-label">${label}</div><div class="p4-frame"><div class="p4-titlebar"><span class="p4-brand"><i></i>Koven</span><span>设置</span><span class="p4-winctl">— □ ×</span></div><div class="p4-panel-wrap">${html}</div></div></div>`
}

describe('设置中心静态快照', () => {
  it('导出导航 + 通用页到 p4-06-settings-nav.html', () => {
    settingsStore.open('general')
    const general = renderMarkup(<SettingsDialog />)
    settingsStore.open('chat')
    const chat = renderMarkup(<SettingsDialog />)
    settingsStore.open('permissions')
    const permissions = renderMarkup(<SettingsDialog />)
    settingsStore.open('delegate')
    const delegate = renderMarkup(<SettingsDialog />)
    settingsStore.open('runtime')
    const runtime = renderMarkup(<SettingsDialog />)
    settingsStore.close()

    const html = `<!doctype html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>设置中心 静态快照</title>
<style>
${readCss('../../theme/tokens.css')}
${readCss('../../theme/scale.css')}
${readCss('./settings.css')}
body { margin: 0; background: #e8edf3; }
.p4-gallery { display: flex; flex-direction: column; gap: 20px; padding: 20px; }
.p4-label { font: 11px/1.5 ui-monospace, monospace; color: #475569; margin-bottom: 6px; }
.p4-frame { width: 1280px; height: 800px; overflow: hidden; border-radius: 10px; box-shadow: 0 8px 30px rgba(15,23,42,.18); background: #fff; }
.p4-titlebar { display: flex; align-items: center; gap: 10px; height: 36px; padding: 0 12px; background: #f7f9fc; border-bottom: 1px solid #e2e8f0; font: 12px/1 system-ui; color: #3f4c60; }
.p4-brand { display: inline-flex; align-items: center; gap: 6px; font-weight: 600; color: #0f172a; }
.p4-brand i { width: 12px; height: 12px; border-radius: 4px; background: #0f766e; }
.p4-winctl { margin-left: auto; letter-spacing: 6px; color: #94a3b8; }
.p4-panel-wrap { height: 764px; overflow: hidden; }
</style>
</head>
<body>
<main class="p4-gallery">
${frame('设置 · 导航（彩色图标块 + 搜索 + 折叠）+ 通用页', general)}
${frame('设置 · 代理 → 对话与上下文', chat)}
${frame('设置 · 代理 → 工具与权限（加载骨架）', permissions)}
${frame('设置 · 代理 → 子代理（加载骨架）', delegate)}
${frame('设置 · 代理 → 终端与浏览器（加载骨架）', runtime)}
</main>
</body>
</html>
`

    const target = fileURLToPath(
      new URL('../../../../../docs/design/od/screenshots/p4-06-settings-nav.html', import.meta.url)
    )
    mkdirSync(dirname(target), { recursive: true })
    writeFileSync(target, html, 'utf8')

    expect(html).toContain('ds-settings')
    expect(html).not.toContain('[object Object]')
  })
})
