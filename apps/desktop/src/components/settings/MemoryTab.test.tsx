/**
 * Memory tab: SSR rendering + clear wiring.
 *
 * Covers: two read-only previews with usage, empty state, missing file,
 * confirmation dialog, and that clearing actually hits the API (DELETE
 * /memory/{target}) — no optimistic success.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { JSX } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { resetRuntimeCache } from '@/api/client'
import { I18nProvider } from '@/i18n'
import { MemoryView, clearMemoryAndReload } from './MemoryTab'
import { clearMemory, fetchMemory, toMemoryState } from './settingsApi'
import type { MemoryFileRecord, MemoryState } from './settingsApi'

const BASE = 'http://127.0.0.1:5099'

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

function stubRuntime(): void {
  vi.stubGlobal('window', {
    ds: { getRuntime: async () => ({ baseUrl: BASE, token: 'test-token' }) },
  })
}

beforeEach(() => {
  resetRuntimeCache()
  stubRuntime()
})

afterEach(() => {
  vi.unstubAllGlobals()
  resetRuntimeCache()
})

function render(node: JSX.Element, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

function file(overrides: Partial<MemoryFileRecord> = {}): MemoryFileRecord {
  return {
    target: 'memory',
    path: 'memories/MEMORY.md',
    content: '',
    chars: 0,
    limit: 8000,
    exists: true,
    ...overrides,
  }
}

const FILLED: MemoryState = {
  enabled: true,
  files: [
    file({
      target: 'memory',
      path: 'memories/MEMORY.md',
      content: '# Memory\n\n## Facts\n\n- hello\n',
      chars: 7,
      limit: 8000,
    }),
    file({
      target: 'user',
      path: 'memories/USER.md',
      content: '# User\n\n- 喜欢简短\n',
      chars: 6,
      limit: 4000,
    }),
  ],
}

const EMPTY: MemoryState = {
  enabled: true,
  files: [
    file({ target: 'memory', chars: 0 }),
    file({ target: 'user', chars: 0 }),
  ],
}

function renderView(
  overrides: Partial<Parameters<typeof MemoryView>[0]> = {},
  locale: 'zh-CN' | 'en-US' = 'zh-CN'
): string {
  return render(
    <MemoryView
      state={FILLED}
      loadError={null}
      error={null}
      notice={null}
      clearing={null}
      confirmTarget={null}
      onRequestClear={() => undefined}
      onConfirmClear={() => undefined}
      onCancelClear={() => undefined}
      onRetry={() => undefined}
      {...overrides}
    />,
    locale
  )
}

function buttonTag(html: string, marker: string): string {
  const index = html.indexOf(marker)
  if (index < 0) return ''
  return html.slice(html.lastIndexOf('<button', index), html.indexOf('>', index) + 1)
}

describe('MemoryView', () => {
  it('renders both previews in memory→user order with usage', () => {
    const html = renderView()

    expect(html).toContain('data-memory-file="memory"')
    expect(html).toContain('data-memory-file="user"')
    // Order fixed: memory block before user block.
    expect(html.indexOf('data-memory-file="memory"')).toBeLessThan(
      html.indexOf('data-memory-file="user"')
    )
    expect(html).toContain('data-memory-preview="memory"')
    expect(html).toContain('- hello')
    expect(html).toContain('data-memory-preview="user"')
    // Usage from chars/limit, not fudged.
    expect(html).toContain('已用 7 / 8000 字')
    expect(html).toContain('已用 6 / 4000 字')
  })

  it('shows the empty state when nothing is remembered', () => {
    const html = renderView({ state: EMPTY })

    expect(html).toContain('data-memory-empty')
    expect(html).toContain('还没有记住任何东西')
    // No preview blocks when empty.
    expect(html).not.toContain('data-memory-preview')
    // Clear buttons are disabled when there is nothing to clear.
    expect(buttonTag(html, 'data-memory-clear="memory"')).toContain('disabled')
    expect(buttonTag(html, 'data-memory-clear="user"')).toContain('disabled')
  })

  it('does not leak template text into previews; missing file is reported', () => {
    const state: MemoryState = {
      enabled: true,
      files: [
        file({ target: 'memory', chars: 0 }),
        file({ target: 'user', chars: 0, exists: false, content: '' }),
      ],
    }
    const html = renderView({ state })

    expect(html).not.toContain('data-memory-preview')
    expect(html).toContain('文件还没创建')
  })

  it('top hint is one short line (<= 18 chars)', () => {
    const html = renderView()
    const first = html.match(/<p class="ds-cfg-hint">([^<]*)<\/p>/)
    expect(first).not.toBeNull()
    const head = first === null ? '' : first[1]
    expect(head).toBe('跨会话记住的事，可在这里清掉')
    expect(head.length).toBeLessThanOrEqual(18)
  })

  it('asks for confirmation before clearing', () => {
    const html = renderView({ confirmTarget: 'memory' })

    expect(html).toContain('data-confirm-dialog')
    expect(html).toContain('清空这段记忆？')
    expect(html).toContain('data-confirm-accept')
  })

  it('read error shows retry instead of a fake empty page', () => {
    const html = renderView({
      state: null,
      loadError: { code: 'MEMORY_READ_FAILED', message: '读取失败', status: 500, hint: '' },
    })

    expect(html).toContain('MEMORY_READ_FAILED')
    expect(html).toContain('data-memory-retry')
  })

  it('English locale mixes no Chinese', () => {
    const html = renderView({}, 'en-US')
    expect(html).toContain('Long-term memory')
    expect(html).toContain('chars used')
    expect(html).not.toContain('已用')
    expect(html).not.toContain('清空')
  })
})

describe('clearMemoryAndReload', () => {
  it('clears the target then reloads the real state', async () => {
    const cleared: MemoryState = {
      enabled: true,
      files: [file({ target: 'memory', chars: 0 }), file({ target: 'user', chars: 6 })],
    }
    const clear = vi.fn(async (_target: string) => ({ target: 'memory', chars: 0 }))
    const load = vi.fn(async () => cleared)

    const next = await clearMemoryAndReload('memory', { clear, load })

    expect(next).toBe(cleared)
    expect(clear.mock.calls).toEqual([['memory']])
    expect(load).toHaveBeenCalledTimes(1)
  })

  it('propagates a failed clear (no fake success)', async () => {
    const clear = vi.fn(async () => {
      throw new Error('MEMORY_CLEAR_FAILED')
    })
    const load = vi.fn(async () => EMPTY)

    await expect(clearMemoryAndReload('user', { clear, load })).rejects.toThrow(
      'MEMORY_CLEAR_FAILED'
    )
    expect(load).not.toHaveBeenCalled()
  })
})

describe('settingsApi · memory', () => {
  it('toMemoryState narrows known fields and never invents content', () => {
    const state = toMemoryState({
      files: [{ target: 'user', chars: 3, limit: 4000, exists: true }],
      enabled: false,
    })
    expect(state.enabled).toBe(false)
    expect(state.files[0]).toEqual({
      target: 'user',
      path: '',
      content: '',
      chars: 3,
      limit: 4000,
      exists: true,
    })
  })

  it('clearMemory sends DELETE to /memory/{target}', async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ target: 'user', chars: 0 }))
    vi.stubGlobal('fetch', fetchMock)

    const result = await clearMemory('user')

    expect(result).toEqual({ target: 'user', chars: 0 })
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe(`${BASE}/api/v1/memory/user`)
    expect(init.method).toBe('DELETE')
  })

  it('fetchMemory reads GET /memory and coerces order-safe data', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({
        files: [
          { target: 'memory', path: 'memories/MEMORY.md', content: '- hi', chars: 4, limit: 8000, exists: true },
          { target: 'user', path: 'memories/USER.md', content: '', chars: 0, limit: 4000, exists: false },
        ],
        enabled: true,
      })
    )
    vi.stubGlobal('fetch', fetchMock)

    const state = await fetchMemory()

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe(`${BASE}/api/v1/memory`)
    expect(init.method).toBe('GET')
    expect(state.files.map((f) => f.target)).toEqual(['memory', 'user'])
    expect(state.files[0].chars).toBe(4)
  })
})
