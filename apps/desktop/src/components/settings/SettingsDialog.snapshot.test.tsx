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
import type { JSX } from 'react'

import { renderMarkup } from '@/test/render'
import { zhCN } from '@/i18n/locales/zh-CN'
import { settingsStore } from '@/stores/settingsStore'
import type { ProviderRecord } from './settingsApi'
import { ProviderTable, ProviderToolRow } from './ModelsTab'
import SettingsDialog from './SettingsDialog'

/** od-11 gallery fixture：不经过网络，只演示四列在真实组件里的排版。 */
function providerTableFixture(): JSX.Element {
  const now = Date.now()
  const providers: ProviderRecord[] = [
    {
      id: 'openai',
      name: 'OpenAI',
      type: 'openai',
      base_url: 'https://api.openai.com/v1',
      default_model: 'gpt-4.1',
      models: ['gpt-4.1', 'gpt-4.1-mini'],
      enabled: true,
      has_key: true,
      key_source: 'vault',
      timeout_s: 120,
      capabilities: ['search', 'extract'],
      last_test: {
        at: new Date(now - 3 * 60_000 - 20_000).toISOString(),
        latency_ms: 412,
        ok: true,
        code: '',
        model: 'gpt-4.1',
      },
    },
    {
      id: 'anthropic',
      name: 'Anthropic',
      type: 'anthropic',
      base_url: 'https://api.anthropic.com',
      default_model: 'claude-sonnet-4',
      models: ['claude-sonnet-4'],
      enabled: true,
      has_key: true,
      key_source: 'env',
      timeout_s: 120,
      capabilities: ['search', 'extract'],
      last_test: {
        at: new Date(now - 5 * 60_000).toISOString(),
        latency_ms: 688,
        ok: true,
        code: '',
        model: 'claude-sonnet-4',
      },
    },
    {
      id: 'gemini',
      name: 'Google Gemini',
      type: 'gemini',
      base_url: 'https://generativelanguage.googleapis.com',
      default_model: 'gemini-2.5-pro',
      models: ['gemini-2.5-pro'],
      enabled: true,
      has_key: true,
      key_source: 'vault',
      timeout_s: 120,
      capabilities: ['search', 'extract'],
      last_test: {
        at: new Date(now - 2 * 60 * 60_000).toISOString(),
        latency_ms: 0,
        ok: false,
        code: 'AUTH_FAILED',
        model: 'gemini-2.5-pro',
      },
    },
    {
      id: 'deepseek',
      name: 'DeepSeek',
      type: 'openai_compatible',
      base_url: 'https://api.deepseek.com/v1',
      default_model: 'deepseek-chat',
      models: ['deepseek-chat', 'deepseek-reasoner'],
      enabled: true,
      has_key: true,
      key_source: 'vault',
      timeout_s: 120,
      last_test: {
        at: new Date(now - 3 * 60_000).toISOString(),
        latency_ms: 356,
        ok: true,
        code: '',
        model: 'deepseek-chat',
      },
    },
    {
      id: 'ollama',
      name: '本地 Ollama',
      type: 'openai_compatible',
      base_url: 'http://127.0.0.1:11434/v1',
      default_model: 'qwen3:8b',
      models: ['qwen3:8b'],
      enabled: true,
      has_key: false,
      key_source: '',
      timeout_s: 120,
    },
  ]
  return (
    <div className="ds-cfg-page ds-cfg-page--models" data-pane="providers">
      <ProviderToolRow
        count={providers.length}
        presetOpen={false}
        importOpen={false}
        onTogglePresets={() => undefined}
        onToggleImport={() => undefined}
        onRefresh={() => undefined}
      />
      <section
        className="ds-cfg-sec ds-cfg-sec--grow ds-cfg-sec--providers"
        aria-label={zhCN['settings.provider.title']}
      >
        <ProviderTable
          providers={providers}
          testingId={null}
          togglingId={null}
          onTest={() => undefined}
          onToggle={() => undefined}
          onSaveKey={() => undefined}
          onDelete={() => undefined}
          onClearKey={() => undefined}
          onLoadModels={() => undefined}
          onAdd={() => undefined}
        />
      </section>
    </div>
  )
}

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
    settingsStore.open('gateway')
    const gateway = renderMarkup(<SettingsDialog />)
    settingsStore.close()

    const providers = renderMarkup(providerTableFixture())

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
${frame('设置 · 基础 → 网关（加载骨架）', gateway)}
${frame('设置 · 提供方（od-11：服务 / 能力 / 密钥 / 状态 + 操作）', providers)}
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
    expect(html).toContain('data-provider-id="openai"')
    expect(html).toContain('data-provider-caps="search,extract"')
    expect(html).toContain('成功 · 412ms · 3 分钟前')
    expect(html).toContain('失败 · AUTH_FAILED · 2 小时前')
    expect(html).not.toContain('[object Object]')
  })
})
