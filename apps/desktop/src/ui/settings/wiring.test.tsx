// @vitest-environment jsdom
/**
 * 设置页的两个独立选择（真实 PUT）：
 *
 * - 检索通道：条目来自 `GET /search/backends`，可用才可点；点一下发一次
 *   `PUT /search/backends`；未登录的订阅通道禁用并显示原因。
 * - 生图来源：来自 `GET /image/config`；未登录时来源与模型都禁用并写原因；
 *   登录后改模型发一次 `PUT /image/config`。
 *
 * 全部走 mock 的 `@/api/settings`：断言的是页面发出的真实请求，不是假成功。
 */

import { act } from 'react'
import type { JSX } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import type { ImageConfigState, SearchBackendsState } from '@/api/settings'

const fetchSearchBackends = vi.fn()
const putSearchBackends = vi.fn()
const fetchImageConfig = vi.fn()
const putImageConfig = vi.fn()

vi.mock('@/api/settings', () => ({
  fetchSearchBackends: () => fetchSearchBackends(),
  putSearchBackends: (patch: unknown) => putSearchBackends(patch),
  fetchSearchSources: async () => ({ providers: [], selected: '', chain: [] }),
  probeSearchSource: async () => ({ ok: true, latency_ms: 12 }),
  fetchImageConfig: () => fetchImageConfig(),
  fetchImageModels: () => fetchImageConfig(),
  putImageConfig: (patch: unknown) => putImageConfig(patch),
  fetchSecrets: async () => [],
  saveSecret: async () => undefined,
  testSecret: async () => ({ ok: true }),
  fetchSystemConfig: async () => ({
    config_file: '',
    exists: true,
    values: {},
    writable_keys: [],
    limits: [],
  }),
  putSystemConfig: async () => ({ ok: true }),
}))

const SEARCH: SearchBackendsState = {
  search: {
    selected: 'firecrawl',
    options: [
      {
        id: 'firecrawl',
        label: 'Firecrawl',
        configured: true,
        available: true,
        channel: 'direct',
        reason: '',
        hint: '',
        requires_key: true,
        secret_ref: 'firecrawl:api_key',
      },
      {
        id: 'exa',
        label: 'Exa',
        configured: true,
        available: true,
        channel: 'direct',
        reason: '',
        hint: '',
        requires_key: true,
        secret_ref: 'exa:api_key',
      },
      {
        id: 'tavily',
        label: 'Tavily',
        configured: false,
        available: false,
        channel: 'unavailable',
        reason: 'MISSING_KEY',
        hint: '填写该服务的 API Key。',
        requires_key: true,
        secret_ref: 'tavily:api_key',
      },
      {
        id: 'nous',
        label: 'Nous 订阅',
        configured: false,
        available: false,
        channel: 'unavailable',
        reason: 'NO_TOKEN',
        hint: '',
        requires_key: false,
        secret_ref: 'nous:access_token',
      },
    ],
    chain: ['firecrawl', 'exa'],
  },
  extract: {
    selected: 'local',
    options: [
      {
        id: 'local',
        label: '本地抓取',
        configured: true,
        available: true,
        channel: 'direct',
        reason: '',
        hint: '',
        requires_key: false,
        secret_ref: '',
      },
    ],
    chain: [],
  },
  managed: {
    provider: 'nous',
    token_present: false,
    search: {
      vendor: 'perplexity',
      gateway: 'https://search.example',
      ready: false,
      requires: 'nous_access_token',
    },
    extract: {
      vendor: 'firecrawl',
      gateway: 'https://extract.example',
      ready: false,
      requires: 'nous_access_token',
    },
    image: { token_present: false, ready: false, default_model: '', backends: {} },
    entitlement: { checked: false, verdict_source: 'gateway_response', note: '' },
    reason: 'NO_TOKEN',
  },
}

const IMAGE_LOCKED: ImageConfigState = {
  provider: 'nous',
  provider_selected: '',
  model: 'fal-ai/flux-2-pro',
  default_model: 'fal-ai/flux-2/klein/9b',
  models: [
    { id: 'fal-ai/flux-2/klein/9b', label: 'FLUX 2 Klein 9B', backend: 'fal' },
    { id: 'fal-ai/flux-2-pro', label: 'FLUX 2 Pro', backend: 'fal' },
  ],
  ready: false,
  token_present: false,
  reason: 'NO_TOKEN',
  hint: '先登录 Nous Portal',
  backends: {},
}

const IMAGE_READY: ImageConfigState = {
  ...IMAGE_LOCKED,
  provider_selected: 'nous',
  ready: true,
  token_present: true,
  reason: '',
  hint: '',
}

let root: Root | null = null
let container: HTMLDivElement | null = null

async function renderPage(load: () => JSX.Element): Promise<void> {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  const Page = load
  await act(async () => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <Page />
      </I18nProvider>
    )
  })
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

function segButton(label: string): HTMLButtonElement | undefined {
  return Array.from(container?.querySelectorAll<HTMLButtonElement>('.seg button') ?? []).find(
    (button) => button.textContent === label
  )
}

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  root = null
  container?.remove()
  container = null
  document.body.innerHTML = ''
  vi.clearAllMocks()
})

describe('检索通道', () => {
  it('可用的来源点一下发一次 PUT /search/backends', async () => {
    fetchSearchBackends.mockResolvedValue(SEARCH)
    putSearchBackends.mockResolvedValue(SEARCH)
    const { default: SearchPage } = await import('./pages/search')
    await renderPage(() => <SearchPage />)

    act(() => {
      segButton('Exa')?.click()
    })
    await act(async () => {
      await Promise.resolve()
    })

    expect(putSearchBackends).toHaveBeenCalledTimes(1)
    expect(putSearchBackends).toHaveBeenCalledWith({ search: 'exa' })
  })

  it('没填 Key / 未登录的来源禁用，点不动也不发请求', async () => {
    fetchSearchBackends.mockResolvedValue(SEARCH)
    const { default: SearchPage } = await import('./pages/search')
    await renderPage(() => <SearchPage />)

    expect(segButton('Tavily')?.disabled).toBe(true)
    expect(segButton('Nous 订阅')?.disabled).toBe(true)
    expect(segButton('Firecrawl')?.disabled).toBe(false)

    act(() => {
      segButton('Tavily')?.click()
      segButton('Nous 订阅')?.click()
    })
    await act(async () => {
      await Promise.resolve()
    })

    expect(putSearchBackends).not.toHaveBeenCalled()
    // 原因写在行内，不是默默禁用。
    const blocked = container?.querySelector('[data-testid="settings-search-blocked"]')
    expect(blocked?.textContent).toContain('填写该服务的 API Key')
    expect(container?.textContent).toContain('未登录')
  })
})

describe('生图来源', () => {
  it('未登录时来源与模型禁用，并显示原因', async () => {
    fetchImageConfig.mockResolvedValue(IMAGE_LOCKED)
    const { default: ToolsPage } = await import('./pages/tools')
    await renderPage(() => <ToolsPage />)

    expect(segButton('Nous 订阅')?.disabled).toBe(true)
    const select = container?.querySelector<HTMLSelectElement>('select[aria-label="生图模型"]')
    expect(select?.disabled).toBe(true)
    const reason = container?.querySelector('[data-testid="settings-image-reason"]')
    expect(reason?.textContent).toContain('未登录')

    act(() => {
      segButton('Nous 订阅')?.click()
    })
    await act(async () => {
      await Promise.resolve()
    })
    expect(putImageConfig).not.toHaveBeenCalled()
  })

  it('登录后改模型发一次 PUT /image/config', async () => {
    fetchImageConfig.mockResolvedValue(IMAGE_READY)
    putImageConfig.mockResolvedValue(IMAGE_READY)
    const { default: ToolsPage } = await import('./pages/tools')
    await renderPage(() => <ToolsPage />)

    expect(segButton('Nous 订阅')?.disabled).toBe(false)
    const select = container?.querySelector<HTMLSelectElement>('select[aria-label="生图模型"]')
    expect(select?.disabled).toBe(false)

    const setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value')?.set
    act(() => {
      if (select !== null && select !== undefined) {
        setter?.call(select, 'fal-ai/flux-2/klein/9b')
        select.dispatchEvent(new Event('change', { bubbles: true }))
      }
    })
    await act(async () => {
      await Promise.resolve()
    })

    expect(putImageConfig).toHaveBeenCalledTimes(1)
    expect(putImageConfig).toHaveBeenCalledWith({ model: 'fal-ai/flux-2/klein/9b' })
  })
})
