// @vitest-environment jsdom
/**
 * 设计稿 §10.7 / §10.2 的接线守卫：
 * - 工具密钥行用真品牌图（`img.src-logo`）+ 后端下发的能力 `cap-tag`；
 * - 面板底部统一 `panel-foot`：有真实动作的启用，没有后端的 `data-wired="false"`。
 */

import { act } from 'react'
import type { ReactElement } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import type {
  CapabilitiesRecord,
  CapabilityMcpRecord,
  ProviderRecord,
  SecretStatusItem,
  SystemConfigRecord,
} from '@/api/settings'
import ToolsPage from './tools'
import ExtensionsPage from './extensions'
import ModelsPage from './models'

const secrets: SecretStatusItem[] = [
  { id: 'tavily', configured: true, masked: 'tvly-••9b2c', capabilities: ['search', 'extract'] },
  { id: 'firecrawl', configured: false, masked: '', capabilities: ['search', 'extract'] },
  { id: 'fal', configured: true, masked: 'fal-••42da', capabilities: ['image'] },
  { id: 'github', configured: false, masked: '', capabilities: [] },
]

const systemConfig: SystemConfigRecord = {
  config_file: 'config.yaml',
  exists: true,
  values: { 'tools.disabled': [] },
  writable_keys: ['tools.disabled'],
  limits: [],
}

const mcp: CapabilityMcpRecord = {
  id: 'figma',
  name: 'Figma',
  description: '设计稿与变量',
  command: 'npx',
  args: [],
  requires: 'node',
  risk_level: 'read',
  category: 'files',
  installed: true,
  enabled: true,
  requires_confirm: false,
  runtime_available: true,
  runtime: null,
  custom: true,
  cwd: '',
  source: 'local',
}

const capabilities: CapabilitiesRecord = { builtin: [], mcp: [mcp], skills: [], plugins: [] }

const provider: ProviderRecord = {
  id: 'anthropic',
  name: 'Anthropic',
  type: 'anthropic',
  base_url: 'https://api.anthropic.com',
  default_model: 'claude',
  models: ['claude-a'],
  enabled: true,
  has_key: true,
  timeout_s: 30,
}

vi.mock('@/api/settings', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/settings')>()
  return {
    ...actual,
    fetchSecrets: vi.fn(async () => secrets),
    saveSecret: vi.fn(async () => undefined),
    testSecret: vi.fn(async () => ({ ok: true, supported: true })),
    fetchSystemConfig: vi.fn(async () => systemConfig),
    putSystemConfig: vi.fn(async () => ({ ok: true })),
    fetchCapabilities: vi.fn(async () => capabilities),
    setMcpServerEnabled: vi.fn(async () => undefined),
    fetchProviders: vi.fn(async () => [provider]),
    fetchRoles: vi.fn(async () => []),
    testProvider: vi.fn(async () => ({ ok: true, latency_ms: 1, status_code: 200 })),
    updateRole: vi.fn(async () => undefined),
  }
})

let root: Root | null = null
let container: HTMLDivElement | null = null

async function settle(): Promise<void> {
  await Promise.resolve()
  await Promise.resolve()
  await new Promise((resolve) => setTimeout(resolve, 0))
}

async function mount(node: ReactElement): Promise<void> {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root?.render(<I18nProvider initialLocale="zh-CN">{node}</I18nProvider>)
    await settle()
  })
}

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  root = null
  container?.remove()
  container = null
  document.body.innerHTML = ''
})

describe('settings · panel-foot and capability tags', () => {
  it('工具密钥行：真品牌图 + 后端能力标签', async () => {
    await mount(<ToolsPage />)

    const tavily = document.querySelector('[data-conn="tavily"]')
    expect(tavily?.querySelector('img.src-logo')?.getAttribute('src')).toBeTruthy()
    expect(
      Array.from(tavily?.querySelectorAll('.conn-name .cap-tag') ?? []).map((node) => node.textContent)
    ).toEqual(['搜索', '抓取'])
    // 后端没有声明的能力不补：GitHub 没有 cap-tag。
    expect(document.querySelector('[data-conn="github"] .cap-tag')).toBeNull()
    expect(document.querySelector('[data-conn="fal"] .cap-tag')?.textContent).toBe('图像')
  })

  it('工具页 panel-foot：跳转连接页的按钮是真实动作', async () => {
    await mount(<ToolsPage />)

    const foot = document.querySelector('.panel-foot')
    expect(foot).not.toBeNull()
    const button = foot?.querySelector('button')
    expect(button?.textContent).toBe('模型凭据 → 连接与授权')
    expect(button?.hasAttribute('data-wired')).toBe(false)
    expect(button?.hasAttribute('disabled')).toBe(false)
  })

  it('扩展页 panel-foot：没有后端的按钮标 data-wired="false" 且禁用', async () => {
    await mount(<ExtensionsPage />)

    const buttons = Array.from(document.querySelectorAll('.panel-foot button'))
    expect(buttons).toHaveLength(2)
    for (const button of buttons) {
      expect(button.getAttribute('data-wired')).toBe('false')
      expect(button.hasAttribute('disabled')).toBe(true)
    }
  })

  it('模型来源表 panel-foot：添加来源跳到连接页，真图在 .name 里', async () => {
    await mount(<ModelsPage initialView="providers" />)

    expect(document.querySelector('.table .name img.src-logo')?.getAttribute('src')).toBeTruthy()
    const foot = document.querySelector('.panel-foot')
    const button = foot?.querySelector('button')
    expect(button?.textContent).toBe('去「连接与授权」添加来源')
    expect(button?.hasAttribute('data-wired')).toBe(false)
  })
})
