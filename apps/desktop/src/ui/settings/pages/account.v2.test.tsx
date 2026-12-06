// @vitest-environment jsdom
/**
 * 设置 › 连接与授权 — settings v2 layout contract (handoff §9/§10).
 *
 * Proves the new blocks are real, not decoration:
 * - `.meters` has the four `.meter` rows and their values/widths come from the
 *   live catalog + secrets + providers (no padded zeros, no coded totals);
 * - the three `.grp` sections carry real `n/total` counts and per-row `data-state`;
 * - `.riskbox` starts folded (`隐藏`) and the `.btn-link` toggle really opens it.
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import type {
  CliSourceRecord,
  OAuthProviderRecord,
  ProviderCatalogEntry,
  ProviderRecord,
  SecretStatusItem,
} from '@/api/settings'
import AccountPage from './account'

const catalog: ProviderCatalogEntry[] = [
  {
    id: 'nous',
    label: 'Nous Portal',
    logo_id: 'nous',
    auth_kind: 'oauth',
    surface: 'subscription_login',
    oauth_provider: 'nous',
    cli_source: '',
    preset_id: '',
    supported: true,
    how_to: '在浏览器里登录',
  },
  {
    id: 'codex',
    label: 'Codex CLI',
    logo_id: 'openai',
    auth_kind: 'cli',
    surface: 'official_cli',
    oauth_provider: '',
    cli_source: 'codex',
    preset_id: '',
    supported: true,
    how_to: 'codex login',
  },
  {
    id: 'anthropic',
    label: 'Anthropic',
    logo_id: 'anthropic',
    auth_kind: 'api_key',
    surface: 'api_key',
    oauth_provider: '',
    cli_source: '',
    preset_id: 'anthropic',
    supported: true,
    how_to: '官网生成 Key',
  },
  {
    id: 'gemini',
    label: 'Gemini CLI',
    logo_id: 'google',
    auth_kind: 'cli',
    surface: 'official_cli',
    oauth_provider: '',
    cli_source: 'gemini',
    preset_id: '',
    supported: false,
    how_to: '不支持',
  },
]

const providers: ProviderRecord[] = [
  {
    id: 'anthropic',
    name: 'Anthropic',
    type: 'anthropic',
    base_url: 'https://api.anthropic.com',
    default_model: 'claude',
    models: ['claude-a', 'claude-b'],
    enabled: true,
    has_key: true,
    timeout_s: 30,
  },
]

const secrets: SecretStatusItem[] = [
  { id: 'tavily', configured: true, masked: 'tv-••1a', capabilities: ['search', 'extract'] },
  { id: 'brave', configured: false, masked: '', capabilities: [] },
  { id: 'exa', configured: false, masked: '', capabilities: [] },
  { id: 'firecrawl', configured: false, masked: '', capabilities: [] },
  { id: 'fal', configured: false, masked: '', capabilities: [] },
  { id: 'replicate', configured: false, masked: '', capabilities: [] },
  { id: 'stability', configured: false, masked: '', capabilities: [] },
  { id: 'siliconflow', configured: false, masked: '', capabilities: [] },
]

const cliSource: CliSourceRecord = {
  source: 'codex',
  label: 'Codex CLI',
  detected: true,
  status: 'ok',
  entries: [],
  risk_note: '',
  how_to: 'codex login',
  group: 'cli',
  group_label: '官方 CLI',
  action_label: '读取',
  action_label_logged_in: '续期',
  supported: true,
  unsupported_reason: '',
}

const oauth: OAuthProviderRecord = {
  provider: 'nous',
  label: 'Nous Portal',
  flow: 'device',
  supported: true,
  reason: '',
  risk_note: '',
}

vi.mock('@/api/settings', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/settings')>()
  return {
    ...actual,
    fetchProviderCatalog: vi.fn(async () => catalog),
    fetchSecrets: vi.fn(async () => secrets),
    fetchProviders: vi.fn(async () => providers),
    fetchCliSources: vi.fn(async () => ({
      sources: [cliSource],
      riskNote: '',
      group: 'cli',
      groupLabel: '官方 CLI',
      actionLabel: '读取',
      actionLabelLoggedIn: '续期',
    })),
    fetchOauthProviders: vi.fn(async () => [oauth]),
    fetchOauthStatus: vi.fn(async () => ({ state: 'authorized' })),
  }
})

let root: Root | null = null
let container: HTMLDivElement | null = null

async function settle(): Promise<void> {
  await Promise.resolve()
  await Promise.resolve()
  await new Promise((resolve) => setTimeout(resolve, 0))
}

async function mount(): Promise<void> {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <AccountPage />
      </I18nProvider>
    )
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

describe('settings · account v2 layout', () => {
  it('连接概况：四条 meter 的值与进度来自真实数据', async () => {
    await mount()

    const meters = document.querySelectorAll('.meters .meter')
    expect(meters).toHaveLength(4)

    // 3 operable sources connected (sub + cli + key), 2 models from the key provider.
    expect(document.querySelector('[data-mval="models"]')?.textContent).toBe('3 源 · 2 个')
    expect(document.querySelector('[data-mbar="models"] i')?.getAttribute('style')).toContain(
      'width: 100%'
    )
    // 1 of 4 search keys configured; 0 of 4 image keys — never padded.
    expect(document.querySelector('[data-mval="search"]')?.textContent).toBe('1 / 4 已配置')
    expect(document.querySelector('[data-mbar="search"] i')?.getAttribute('style')).toContain(
      'width: 25%'
    )
    expect(document.querySelector('[data-mval="image"]')?.textContent).toBe('0 / 4 已配置')
    expect(document.querySelector('[data-mbar="image"] i')?.getAttribute('style')).toContain(
      'width: 0%'
    )
    // Code execution is always on and carries no action button.
    expect(document.querySelector('[data-mval="exec"]')?.textContent).toBe('常开 · 本机 shell')
    expect(document.querySelector('.meter[data-meter="exec"] .btn-link')).toBeNull()
  })

  it('三个分组按来源面铺开行，计数与状态词都是真实值', async () => {
    await mount()

    const groups = document.querySelectorAll('.grp')
    expect(groups).toHaveLength(3)
    expect(Array.from(document.querySelectorAll('.grp-n')).map((node) => node.textContent)).toEqual([
      '1/1',
      '1/1',
      '1/1',
    ])
    // Hints are the design's six-character facts, not a second paragraph.
    expect(Array.from(document.querySelectorAll('.grp-hint')).map((node) => node.textContent)).toEqual([
      '设备码授权，凭据只在本机',
      '只读本机凭据，不改源文件',
      '官网生成，粘贴即用',
    ])

    const row = (id: string): Element | null => document.querySelector(`[data-conn="${id}"]`)
    expect(row('nous')?.getAttribute('data-state')).toBe('ok')
    expect(row('nous')?.querySelector('.conn-st')?.textContent).toBe('已连接')
    expect(row('codex')?.getAttribute('data-state')).toBe('ok')
    expect(row('codex')?.querySelector('.conn-st')?.textContent).toBe('已读取')
    expect(row('anthropic')?.getAttribute('data-state')).toBe('ok')
    expect(row('anthropic')?.querySelector('.conn-st')?.textContent).toBe('已配置')
    // Unsupported sources never reach the list.
    expect(row('gemini')).toBeNull()

    // Rows expose the four-column shell: logo / id / status / actions.
    expect(row('anthropic')?.querySelector('.conn-id')).not.toBeNull()
    expect(row('anthropic')?.querySelector('.conn-acts')).not.toBeNull()
    expect(row('anthropic')?.firstElementChild?.classList.contains('src-logo')).toBe(true)

    // 品牌图是真资产，不是字母方块；能力标签来自目录本身（模型来源）。
    const logo = row('anthropic')?.querySelector('img.src-logo')
    expect(logo).not.toBeNull()
    expect(logo?.getAttribute('src')).toBeTruthy()
    expect(row('anthropic')?.querySelector('.conn-name .cap-tag')?.textContent).toBe('模型')
    expect(row('nous')?.querySelector('.conn-name .cap-tag')?.textContent).toBe('模型')
  })

  it('条款与风险默认折叠，btn-link 能展开 riskbox', async () => {
    await mount()

    const box = document.querySelector('#riskBox')
    const toggle = document.querySelector('#riskToggle')
    expect(box).not.toBeNull()
    expect(toggle).not.toBeNull()
    expect((box as HTMLElement).hidden).toBe(true)
    expect(toggle?.getAttribute('aria-expanded')).toBe('false')

    await act(async () => {
      ;(toggle as HTMLElement).click()
      await settle()
    })

    expect((box as HTMLElement).hidden).toBe(false)
    expect(toggle?.getAttribute('aria-expanded')).toBe('true')
    expect(box?.querySelectorAll('p')).toHaveLength(3)
    expect(document.querySelector('.sec-foot .btn-link')).not.toBeNull()
    expect(document.querySelector('p.footnote')).not.toBeNull()
  })
})
