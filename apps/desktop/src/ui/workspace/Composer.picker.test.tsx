// @vitest-environment jsdom
/**
 * S11 模型选择器：四态、键盘、选中同步两个区的 chip。
 *
 * 断言的是**接线**：`GET /providers` 的数据怎么进列表、`GET /models/meta` 的
 * null 怎么写「未知」、↑↓/⏎/Esc 的落点，以及选中会走 `PATCH /sessions/{id}`
 * （本文件给桩；真实请求与回退在 `Composer.modelWiring.test.tsx` 里测）。
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import type { ProviderSummary, SessionUsage } from '@/api/chat'
import { composerModelStore } from '@/stores/composerModelStore'
import Composer from './Composer'

const EMPTY_USAGE: SessionUsage = {
  context: {
    used_tokens: null,
    window: null,
    ratio: null,
    baseline: null,
    anchored_at_seq: null,
  },
  cache: { prompt_tokens: null, cached_tokens: null, hit_ratio: null },
  speed: { completion_tokens: null, latency_ms: null, tokens_per_second: null },
  model: { provider: '', model: '' },
  updated_at: null,
  sources: { window: 'unavailable', usage: 'llm_requests' },
}

function provider(overrides: Partial<ProviderSummary> = {}): ProviderSummary {
  return {
    id: 'nous',
    name: 'Nous Portal',
    default_model: 'Hermes-4-405B',
    models: ['Hermes-4-405B'],
    enabled: true,
    credential_kind: 'oauth_device',
    has_key: true,
    last_test: null,
    ...overrides,
  }
}

const PROVIDERS: ProviderSummary[] = [
  provider(),
  provider({
    id: 'claude',
    name: 'Claude Code',
    default_model: 'Opus 4.5',
    models: ['Opus 4.5', 'Sonnet 4.5'],
    credential_kind: 'oauth_cli_import',
  }),
  provider({
    id: 'deepseek',
    name: 'DeepSeek',
    default_model: 'deepseek-chat',
    models: ['deepseek-chat'],
    credential_kind: 'api_key',
    has_key: true,
    last_test: { ok: true, code: '200', model: 'deepseek-chat' },
  }),
  provider({
    id: 'off',
    name: 'Disabled Source',
    default_model: 'off-model',
    models: ['off-model'],
    enabled: false,
    credential_kind: 'api_key',
  }),
]

const WINDOWS: Record<string, number | null> = {
  'claude\u0000Opus 4.5': 200000,
  'claude\u0000Sonnet 4.5': 200000,
  'deepseek\u0000deepseek-chat': 64000,
  'nous\u0000Hermes-4-405B': null,
}

function deferred<T>(): {
  promise: Promise<T>
  resolve: (value: T) => void
  reject: (reason: unknown) => void
} {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((done, fail) => {
    resolve = done
    reject = fail
  })
  return { promise, resolve, reject }
}

let root: Root | null = null
let container: HTMLDivElement | null = null

interface MountOptions {
  loadProviders?: () => Promise<ProviderSummary[]>
  loadMeta?: (providerId: string, model: string) => Promise<{ context_window: number | null }>
  onManage?: () => void
  /** 只挂一个输入区（四态与键盘用；同步 chip 的用例需要两个）。 */
  single?: boolean
}

/** 选中会真发 `PATCH /sessions/{id}`；这里给一个成功的桩，避免走网络。 */
const PATCH_OK = async (_sessionId: string, providerId: string, model: string) => ({
  providerId,
  model,
})

function mount(options: MountOptions = {}): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  const loadProviders = options.loadProviders ?? (async () => PROVIDERS)
  const loadMeta =
    options.loadMeta ??
    (async (providerId: string, model: string) => ({
      context_window: WINDOWS[`${providerId}\u0000${model}`] ?? null,
    }))
  const render = (): void => {
    act(() => {
      root?.render(
        <I18nProvider initialLocale="zh-CN">
          <Composer
            projectId="p1"
            sessionId="s1"
            value=""
            onChange={() => undefined}
            placeholderKey="ws.composer.soloPlaceholder"
            onSent={() => undefined}
            onError={() => undefined}
            onManageModels={options.onManage}
            loadProviders={loadProviders}
            loadModelMeta={loadMeta}
            patchModel={PATCH_OK}
            loadConfig={async () => ({
              config_file: '',
              exists: true,
              values: {},
              writable_keys: [],
              limits: [],
            })}
            loadUsage={async () => EMPTY_USAGE}
          />
          {options.single === true ? null : (
            <Composer
              projectId="p1"
              sessionId="s2"
              value=""
              onChange={() => undefined}
              placeholderKey="ws.composer.studioPlaceholder"
              onSent={() => undefined}
              onError={() => undefined}
              onManageModels={options.onManage}
              loadProviders={loadProviders}
              loadModelMeta={loadMeta}
              patchModel={PATCH_OK}
              loadConfig={async () => ({
                config_file: '',
                exists: true,
                values: {},
                writable_keys: [],
                limits: [],
              })}
              loadUsage={async () => EMPTY_USAGE}
            />
          )}
        </I18nProvider>
      )
    })
  }
  render()
}

async function flush(): Promise<void> {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
}

function chips(): HTMLButtonElement[] {
  return Array.from(document.querySelectorAll<HTMLButtonElement>('[data-model-btn]'))
}

function pop(): HTMLElement | null {
  return document.querySelector('[data-model-pop]')
}

async function open(index = 0): Promise<void> {
  const chip = chips()[index]
  if (chip === undefined) {
    throw new Error('missing model chip')
  }
  act(() => {
    chip.click()
  })
  await flush()
}

function searchBox(): HTMLInputElement {
  const input = document.querySelector<HTMLInputElement>('[data-model-pop] .mp-search input')
  if (input === null) {
    throw new Error('missing search input')
  }
  return input
}

function type(text: string): void {
  const input = searchBox()
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set
  act(() => {
    setter?.call(input, text)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

function press(key: string): void {
  act(() => {
    searchBox().dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }))
  })
}

beforeEach(() => {
  composerModelStore.reset()
})

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  root = null
  container?.remove()
  container = null
  document.body.innerHTML = ''
  composerModelStore.reset()
})

describe('打开与四态', () => {
  it('读取中显示骨架，拿到目录后按凭据分组，未启用的来源不出现', async () => {
    const gate = deferred<ProviderSummary[]>()
    mount({ loadProviders: () => gate.promise, single: true })
    await flush()

    await open()
    expect(document.querySelector('[data-testid="model-picker-loading"]')).not.toBeNull()
    expect(pop()?.className).toContain('on')

    gate.resolve(PROVIDERS)
    await flush()

    expect(document.querySelector('[data-testid="model-picker-loading"]')).toBeNull()
    const text = pop()?.textContent ?? ''
    expect(text).toContain('Nous Portal')
    expect(text).toContain('订阅登录')
    expect(text).toContain('官方 CLI')
    expect(text).toContain('API Key')
    expect(text).not.toContain('Disabled Source')
  })

  it('窗口来自 /models/meta，null 写「未知」而不补 200k', async () => {
    mount({ single: true })
    await flush()
    await open()

    const rows = Array.from(document.querySelectorAll('[data-testid="model-picker-loading"]'))
    expect(rows).toHaveLength(0)

    const windows = Array.from(document.querySelectorAll<HTMLElement>('[data-model-pop] .mp-r .win'))
    const texts = windows.map((node) => node.textContent)
    expect(texts).toContain('200k')
    expect(texts).toContain('未知')
    const na = windows.find((node) => node.textContent === '未知')
    expect(na?.className).toContain('na')
  })

  it('目录读取失败：红条 + 重试，重试真的再读一次', async () => {
    const loadProviders = vi
      .fn<() => Promise<ProviderSummary[]>>()
      .mockRejectedValueOnce(new Error('GET /providers 超时（8s）'))
      .mockResolvedValue(PROVIDERS)
    mount({ loadProviders, single: true })
    await flush()
    await open()

    const error = document.querySelector('[data-testid="model-picker-error"]')
    expect(error).not.toBeNull()
    expect(error?.textContent).toContain('GET /providers 超时（8s）')

    const retry = document.querySelector<HTMLButtonElement>('[data-testid="model-picker-retry"]')
    expect(retry).not.toBeNull()
    act(() => {
      retry?.click()
    })
    await flush()

    expect(loadProviders).toHaveBeenCalledTimes(2)
    expect(document.querySelector('[data-testid="model-picker-error"]')).toBeNull()
    expect(pop()?.textContent).toContain('Claude Code')
  })

  it('一个来源都没连：说清下一步，按钮去连接', async () => {
    const onManage = vi.fn()
    mount({ loadProviders: async () => [], onManage, single: true })
    await flush()
    await open()

    const empty = document.querySelector('[data-testid="model-picker-no-sources"]')
    expect(empty).not.toBeNull()
    expect(empty?.textContent).toContain('还没有连接任何来源')
    const go = document.querySelector<HTMLButtonElement>('[data-testid="model-picker-manage"]')
    expect(go).not.toBeNull()
    act(() => {
      go?.click()
    })
    expect(onManage).toHaveBeenCalledTimes(1)
  })

  it('搜索无结果：不空白，给下一步', async () => {
    mount({ single: true })
    await flush()
    await open()

    type('zzz-nope')
    await flush()
    const empty = document.querySelector('[data-testid="model-picker-no-match"]')
    expect(empty).not.toBeNull()
    expect(empty?.textContent).toContain('没有匹配的模型')

    type('opus')
    await flush()
    expect(document.querySelector('[data-testid="model-picker-no-match"]')).toBeNull()
    expect(document.querySelectorAll('[data-model-pop] .mp-r')).toHaveLength(1)
  })
})

describe('键盘与选中', () => {
  it('↑↓ 移动、⏎ 选中，并把两个输入区的 chip 一起改掉', async () => {
    mount()
    await flush()
    await open()

    press('ArrowDown')
    press('ArrowDown')
    const actRow = document.querySelector('[data-model-pop] .mp-r.act')
    expect(actRow?.textContent).toContain('Sonnet 4.5')

    press('Enter')
    await flush()

    const names = Array.from(document.querySelectorAll('[data-model-name]')).map(
      (node) => node.textContent
    )
    expect(names).toEqual(['Sonnet 4.5', 'Sonnet 4.5'])
    expect(pop()?.className ?? '').not.toContain('on')
    // 已接通：chip 不再标「未接线」，底部说明写明会写入当前会话。
    expect(chips()[0]?.getAttribute('data-wired')).toBeNull()
    expect(pop()?.textContent).toContain('选中即写入当前会话')
  })

  it('⏎ 选中的行回写到 chip，并成为下次打开时的首屏高亮', async () => {
    mount()
    await flush()
    await open()
    press('ArrowDown')
    press('Enter')
    await flush()

    await open()
    expect(document.querySelector('[data-model-pop] .mp-r.act')?.textContent).toContain('Opus 4.5')
  })

  it('Esc 关闭面板并把焦点交回 chip', async () => {
    mount({ single: true })
    await flush()
    await open()

    press('Escape')
    await flush()

    expect(pop()?.className ?? '').not.toContain('on')
    expect(document.activeElement).toBe(chips()[0])
  })

  it('点浮层外关闭', async () => {
    mount({ single: true })
    await flush()
    await open()

    act(() => {
      document.body.click()
    })
    await flush()

    expect(pop()?.className ?? '').not.toContain('on')
  })
})
