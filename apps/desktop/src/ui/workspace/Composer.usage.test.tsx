// @vitest-environment jsdom
/**
 * S12 用量读数：null 规则、超出、阈值线、刷新时机。
 *
 * 数字规则本身在 `lib/chat/sessionUsage.test.ts`；这里只钉**界面按不按它渲染**：
 * `used_tokens=null` 整行不渲染、`window=null` 走虚纹 + 「窗口未知」、
 * `estimated` 加 `~`、`ratio>1` 写「超出」、缓存/速度为 null 就不出现，
 * 以及条上的竖线读的是 `compression.max_context_ratio`。
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import type { SessionUsage } from '@/api/chat'
import type { SystemConfigRecord } from '@/api/settings'
import { composerModelStore } from '@/stores/composerModelStore'
import Composer from './Composer'

interface UsageOverride {
  context?: Partial<SessionUsage['context']>
  cache?: Partial<SessionUsage['cache']>
  speed?: Partial<SessionUsage['speed']>
  updated_at?: string | null
  sources?: Partial<SessionUsage['sources']>
}

function usage(overrides: UsageOverride = {}): SessionUsage {
  return {
    context: {
      used_tokens: 53600,
      window: 200000,
      ratio: 0.268,
      baseline: 'usage',
      anchored_at_seq: 12,
      ...overrides.context,
    },
    cache: { prompt_tokens: 52400, cached_tokens: 15720, hit_ratio: 0.3, ...overrides.cache },
    speed: { completion_tokens: 1180, latency_ms: 25200, tokens_per_second: 46.8, ...overrides.speed },
    model: { provider: 'anthropic', model: 'claude-opus-4-5' },
    updated_at: overrides.updated_at === undefined ? '2026-12-06T04:41:00Z' : overrides.updated_at,
    sources: { window: 'model_catalog', usage: 'llm_requests', ...overrides.sources },
  }
}

let root: Root | null = null
let container: HTMLDivElement | null = null

interface MountOptions {
  loadUsage: () => Promise<SessionUsage>
  loadConfig?: () => Promise<SystemConfigRecord>
  runActive?: boolean
}

function config(values: Record<string, SystemConfigRecord['values'][string]> = {}): SystemConfigRecord {
  return { config_file: '', exists: true, values, writable_keys: [], limits: [] }
}

function mount(options: MountOptions): (runActive: boolean) => void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  const paint = (runActive: boolean): void => {
    act(() => {
      root?.render(
        <I18nProvider initialLocale="zh-CN">
          <Composer
            projectId="p1"
            sessionId="s1"
            value=""
            onChange={() => undefined}
            placeholderKey="ws.composer.soloPlaceholder"
            runActive={runActive}
            onSent={() => undefined}
            onError={() => undefined}
            loadProviders={async () => []}
            loadModelMeta={async () => ({ context_window: null })}
            loadConfig={options.loadConfig ?? (async () => config())}
            loadUsage={options.loadUsage}
          />
        </I18nProvider>
      )
    })
  }
  paint(options.runActive ?? false)
  return (runActive: boolean) => {
    paint(runActive)
  }
}

async function flush(): Promise<void> {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
}

function strip(): HTMLButtonElement | null {
  return document.querySelector<HTMLButtonElement>('[data-usage-btn]')
}

function card(): HTMLElement | null {
  return document.querySelector('[data-usage-pop]')
}

async function openCard(): Promise<void> {
  const button = strip()
  if (button === null) {
    throw new Error('missing usage strip')
  }
  act(() => {
    button.click()
  })
  await flush()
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
})

describe('null 规则', () => {
  it('used_tokens=null：整行不渲染，不写 0%', async () => {
    mount({
      loadUsage: async () =>
        usage({
          context: { used_tokens: null, window: 200000, ratio: null, baseline: null },
        }),
    })
    await flush()
    expect(strip()).toBeNull()
    expect(document.body.textContent).not.toContain('0%')
  })

  it('window=null：虚纹 + 「窗口未知」，不给分母', async () => {
    mount({
      loadUsage: async () =>
        usage({ context: { window: null, ratio: null }, sources: { window: 'unavailable' } }),
    })
    await flush()

    const button = strip()
    expect(button).not.toBeNull()
    expect(button?.className).toContain('unknown')
    expect(button?.querySelector('.u-pct')?.textContent).toBe('窗口未知')
    expect(button?.style.getPropertyValue('--pct')).toBe('0%')
    // 没有分母：窗口值不出现在这一行里。
    expect(button?.textContent).not.toContain('200k')
  })

  it('baseline=estimated：百分比前加 ~', async () => {
    mount({
      loadUsage: async () =>
        usage({
          context: { used_tokens: 320000, window: 1000000, ratio: 0.32, baseline: 'estimated' },
        }),
    })
    await flush()
    expect(strip()?.querySelector('.u-pct')?.textContent).toBe('~32%')
  })

  it('缓存 / 速度为 null 时整段不出现', async () => {
    mount({
      loadUsage: async () =>
        usage({
          cache: { prompt_tokens: 52400, cached_tokens: null, hit_ratio: null },
          speed: { completion_tokens: 1180, latency_ms: 25200, tokens_per_second: null },
        }),
    })
    await flush()

    const text = strip()?.textContent ?? ''
    expect(text).not.toContain('缓存')
    expect(text).not.toContain('t/s')
    expect(text).toContain('27%')
  })

  it('hit_ratio=0 是真 0，照实显示', async () => {
    mount({
      loadUsage: async () =>
        usage({ cache: { prompt_tokens: 52400, cached_tokens: 0, hit_ratio: 0 } }),
    })
    await flush()
    expect(strip()?.textContent).toContain('缓存')
    expect(strip()?.textContent).toContain('0%')
  })
})

describe('超出与阈值', () => {
  it('ratio>1：写「超出」，条画满，详情给「超出 N」', async () => {
    mount({
      loadUsage: async () =>
        usage({
          context: { used_tokens: 212000, window: 200000, ratio: 1.06, baseline: 'usage' },
        }),
    })
    await flush()

    const button = strip()
    expect(button?.className).toContain('crit')
    expect(button?.querySelector('.u-pct')?.textContent).toBe('超出')
    expect(button?.style.getPropertyValue('--pct')).toBe('100.0%')

    await openCard()
    const row = document.querySelector('[data-testid="usage-row-context"]')
    expect(row?.textContent).toContain('212,000/200,000')
    expect(row?.textContent).toContain('超出 12,000')
    expect(row?.textContent).not.toContain('106%')
  })

  it('接近阈值转琥珀（warn），竖线读 compression.max_context_ratio=0.8', async () => {
    mount({
      loadUsage: async () =>
        usage({ context: { used_tokens: 168000, window: 200000, ratio: 0.84, baseline: 'usage' } }),
      loadConfig: async () => config({ 'compression.max_context_ratio': 0.8 }),
    })
    await flush()

    const button = strip()
    expect(button?.className).toContain('warn')
    expect(button?.style.getPropertyValue('--th')).toBe('80%')

    await openCard()
    expect(card()?.querySelector('.up-scale .th')?.textContent).toBe('压缩阈值 80%')
    expect(card()?.querySelector('.up-bar')?.getAttribute('style') ?? '').toContain('--th: 80%')
    expect(card()?.textContent).not.toContain('（默认）')
  })

  it('读不到配置：用 0.75 兜底，并在卡片上标注「默认」', async () => {
    mount({
      loadUsage: async () => usage(),
      loadConfig: async () => {
        throw new Error('config unavailable')
      },
    })
    await flush()
    expect(strip()?.style.getPropertyValue('--th')).toBe('75%')

    await openCard()
    expect(card()?.querySelector('.up-scale .th')?.textContent).toBe('压缩阈值 75%（默认）')
  })
})

describe('详情卡与刷新时机', () => {
  it('详情卡复用 usageDetailRows 的行，并给出更新时间与口径', async () => {
    mount({ loadUsage: async () => usage() })
    await flush()
    await openCard()

    expect(document.querySelector('[data-testid="usage-row-context"]')?.textContent).toContain(
      '53,600/200,000'
    )
    expect(document.querySelector('[data-testid="usage-row-cached"]')?.textContent).toContain(
      '15,720'
    )
    expect(document.querySelector('[data-testid="usage-row-latency"]')?.textContent).toContain('25.2s')
    expect(card()?.textContent).toContain('更新于 04:41')
    expect(card()?.textContent).toContain('按最近一次成功调用')
  })

  it('打开面板读一次；每轮结束再读一次（不轮询）', async () => {
    const loadUsage = vi.fn(async () => usage())
    const setRunActive = mount({ loadUsage })
    await flush()
    expect(loadUsage).toHaveBeenCalledTimes(1)

    await openCard()
    expect(loadUsage).toHaveBeenCalledTimes(2)

    act(() => {
      setRunActive(true)
    })
    await flush()
    // 开跑不读，只看结束时。
    expect(loadUsage).toHaveBeenCalledTimes(2)

    act(() => {
      setRunActive(false)
    })
    await flush()
    expect(loadUsage).toHaveBeenCalledTimes(3)
  })

  it('刷新按钮真的再读一次', async () => {
    const loadUsage = vi.fn(async () => usage())
    mount({ loadUsage })
    await flush()
    await openCard()

    const refresh = document.querySelector<HTMLButtonElement>('[data-testid="usage-refresh"]')
    expect(refresh).not.toBeNull()
    act(() => {
      refresh?.click()
    })
    await flush()
    expect(loadUsage).toHaveBeenCalledTimes(3)
  })
})
