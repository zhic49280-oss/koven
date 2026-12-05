/**
 * 搜索页（B-D4 / B-D5）行为测试：SSR 渲染 + 主源切换 + 真实探测结果展示。
 *
 * 关键约束：未配置的来源不能设为主用（按钮禁用，后端仍会 400）；测试失败显示
 * 真实错误码，不显示绿点。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { JSX } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { resetRuntimeCache } from '@/api/client'
import { I18nProvider } from '@/i18n'
import { SearchSourceRow, SearchView, applyPrimarySearchSource, searchCapabilityChips } from './SearchTab'
import { fetchSearchSources, runWebSearch, selectSearchSource } from './settingsApi'
import type { SearchOutcomeRecord, SearchProbeRecord, SearchSourceRecord, SearchSourcesState } from './settingsApi'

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

function source(overrides: Partial<SearchSourceRecord> = {}): SearchSourceRecord {
  return {
    id: 'tavily',
    name: 'Tavily',
    priority: 10,
    secret_ref: 'cred:search:tavily',
    requires_key: true,
    configured: true,
    available: true,
    selected: false,
    docs_url: 'https://docs.tavily.com',
    note: 'AI 原生搜索',
    capabilities: ['search'],
    ...overrides,
  }
}

const SOURCES: SearchSourcesState = {
  providers: [
    source({ id: 'tavily', name: 'Tavily', selected: true, capabilities: ['search', 'extract'] }),
    source({ id: 'brave', name: 'Brave Search', priority: 20 }),
    source({
      id: 'exa',
      name: 'Exa',
      priority: 30,
      secret_ref: 'cred:search:exa',
      configured: false,
      available: false,
      capabilities: ['search', 'extract'],
    }),
    source({
      id: 'firecrawl',
      name: 'Firecrawl',
      priority: 40,
      secret_ref: 'cred:search:firecrawl',
      configured: false,
      available: false,
      capabilities: ['search', 'extract'],
    }),
  ],
  selected: 'tavily',
  chain: ['tavily', 'brave'],
}

function buttonTag(html: string, marker: string): string {
  const index = html.indexOf(marker)
  if (index < 0) return ''
  return html.slice(html.lastIndexOf('<button', index), html.indexOf('>', index) + 1)
}

function renderView(
  overrides: Partial<Parameters<typeof SearchView>[0]> = {},
  locale: 'zh-CN' | 'en-US' = 'zh-CN'
): string {
  return render(
    <SearchView
      sources={SOURCES}
      probes={{}}
      selectingId={null}
      testingId={null}
      loadError={null}
      error={null}
      notice={null}
      onSelect={() => undefined}
      onTest={() => undefined}
      onRetry={() => undefined}
      onGotoTools={() => undefined}
      {...overrides}
    />,
    locale
  )
}

describe('SearchSourceRow', () => {
  it('已配置来源可设为主用，未配置来源按钮禁用', () => {
    const configured = render(
      <SearchSourceRow
        source={source({ id: 'brave', name: 'Brave Search' })}
        probe={null}
        selecting={false}
        testing={false}
        onSelect={() => undefined}
        onTest={() => undefined}
      />
    )
    expect(buttonTag(configured, 'data-search-select="brave"')).not.toContain('disabled')

    const missing = render(
      <SearchSourceRow
        source={source({ id: 'exa', configured: false, available: false })}
        probe={null}
        selecting={false}
        testing={false}
        onSelect={() => undefined}
        onTest={() => undefined}
      />
    )
    expect(buttonTag(missing, 'data-search-select="exa"')).toContain('disabled')
    expect(missing).toContain('未配置')
  })

  it('主用来源显示标记且按钮不再可点', () => {
    const html = render(
      <SearchSourceRow
        source={source({ selected: true })}
        probe={null}
        selecting={false}
        testing={false}
        onSelect={() => undefined}
        onTest={() => undefined}
      />
    )
    expect(html).toContain('data-search-main')
    expect(html).toContain('主用')
    expect(buttonTag(html, 'data-search-select="tavily"')).toContain('disabled')
  })

  it('名称旁按后端能力清单渲染 搜索 / 抓取 chip', () => {
    const both = render(
      <SearchSourceRow
        source={source({ id: 'firecrawl', name: 'Firecrawl', capabilities: ['search', 'extract'] })}
        probe={null}
        selecting={false}
        testing={false}
        onSelect={() => undefined}
        onTest={() => undefined}
      />
    )
    expect(both).toContain('data-search-cap="search"')
    expect(both).toContain('data-search-cap="extract"')
    expect(both).toContain('>搜索<')
    expect(both).toContain('>抓取<')

    const searchOnly = render(
      <SearchSourceRow
        source={source({ id: 'brave', name: 'Brave Search', capabilities: ['search'] })}
        probe={null}
        selecting={false}
        testing={false}
        onSelect={() => undefined}
        onTest={() => undefined}
      />
    )
    expect(searchOnly).toContain('data-search-cap="search"')
    expect(searchOnly).not.toContain('data-search-cap="extract"')
    expect(searchOnly).not.toContain('>抓取<')
  })

  it('未知能力不打印原始枚举，重复能力只保留一个 chip', () => {
    expect(
      searchCapabilityChips(['search', 'search', 'browser', 'extract']).map((item) => item.id)
    ).toEqual(['search', 'extract'])
  })

  it('真实探测结果如实显示延迟 / 结果数 / 错误码', () => {
    const okProbe: SearchProbeRecord = {
      source_id: 'tavily',
      ok: true,
      latency_ms: 312,
      status_code: 200,
      error_code: '',
      message: '',
      result_count: 3,
      had_key: true,
    }
    const ok = render(
      <SearchSourceRow
        source={source()}
        probe={okProbe}
        selecting={false}
        testing={false}
        onSelect={() => undefined}
        onTest={() => undefined}
      />
    )
    expect(ok).toContain('312ms')
    expect(ok).toContain('3 条结果')

    const failProbe: SearchProbeRecord = {
      ...okProbe,
      ok: false,
      latency_ms: 88,
      status_code: 401,
      error_code: 'HTTP_401',
      message: 'invalid api key',
    }
    const fail = render(
      <SearchSourceRow
        source={source()}
        probe={failProbe}
        selecting={false}
        testing={false}
        onSelect={() => undefined}
        onTest={() => undefined}
      />
    )
    expect(fail).toContain('失败 · HTTP_401')
    expect(fail).toContain('invalid api key')
  })
})

describe('SearchView', () => {
  it('列出四家来源、主用标记与真实回退顺序', () => {
    const html = renderView()
    expect(html).toContain('data-search-source="tavily"')
    expect(html).toContain('data-search-source="brave"')
    expect(html).toContain('data-search-source="exa"')
    expect(html).toContain('data-search-source="firecrawl"')
    expect(html).toContain('data-search-chain')
    expect(html).toContain('Tavily → Brave Search')
  })

  it('没有可用来源时给出空态与去填密钥入口', () => {
    const html = renderView({ sources: { providers: [], selected: '', chain: [] } })
    expect(html).toContain('data-search-empty')
    expect(html).toContain('还没有可用的搜索来源')
    expect(html).toContain('data-search-goto-tools')
  })

  it('读取失败显示真实错误码并可重试', () => {
    const html = renderView({
      sources: null,
      loadError: { code: 'SEARCH_STORE_UNAVAILABLE', message: '读取失败', status: 500, hint: '' },
    })
    expect(html).toContain('SEARCH_STORE_UNAVAILABLE')
    expect(html).toContain('data-search-retry')
  })

  it('切换成功显示提示，切换失败显示后端消息', () => {
    const ok = renderView({ notice: '主用来源已切换为 Brave Search' })
    expect(ok).toContain('主用来源已切换为 Brave Search')
    const fail = renderView({
      error: { code: 'SEARCH_SOURCE_NOT_CONFIGURED', message: '尚未配置', status: 400, hint: '' },
    })
    expect(fail).toContain('SEARCH_SOURCE_NOT_CONFIGURED')
    expect(fail).toContain('尚未配置')
  })

  it('文案红线：行内不写解释句，顶部说明不超过 18 字', () => {
    const html = renderView()
    const first = html.match(/<p class="ds-cfg-hint">([^<]*)<\/p>/)
    expect(first).not.toBeNull()
    const head = first === null ? '' : first[1]
    expect(head).toBe('未配置密钥的来源不可设为主用')
    expect(head.length).toBeLessThanOrEqual(18)
    for (const forbidden of [
      '选择优先使用的搜索来源',
      '先到「工具与密钥」页填写',
      '接口',
      '字段',
      'GET',
      'PUT',
    ]) {
      expect(html).not.toContain(forbidden)
    }
  })

  it('英文界面不混中文', () => {
    const html = renderView({}, 'en-US')
    expect(html).toContain('Search sources')
    expect(html).toContain('Primary')
    expect(html).not.toContain('主用')
  })
})

describe('applyPrimarySearchSource', () => {
  it('先切换注册表，再把 web.search.primary 写进配置文件', async () => {
    const select = vi.fn(async () => ({ ...SOURCES, selected: 'brave' }))
    const putConfig = vi.fn(async (_key: string, _value: string) => undefined)

    const next = await applyPrimarySearchSource('brave', { select, putConfig })

    expect(next.selected).toBe('brave')
    expect(select.mock.calls).toEqual([['brave']])
    expect(putConfig.mock.calls).toEqual([['web.search.primary', 'brave']])
  })

  it('配置文件写入失败时抛出，不返回只写了一半的成功状态', async () => {
    const putConfig = vi.fn(async () => {
      throw new Error('CONFIG_WRITE_FAILED')
    })
    await expect(
      applyPrimarySearchSource('brave', {
        select: async () => ({ ...SOURCES, selected: 'brave' }),
        putConfig,
      })
    ).rejects.toThrow('CONFIG_WRITE_FAILED')
  })
})

describe('settingsApi · 搜索来源', () => {
  it('GET 只收窄已知字段，缺字段不猜成已配置', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse({
          providers: [
            {
              id: 'tavily',
              configured: false,
              available: false,
              selected: false,
            },
          ],
          selected: '',
          chain: [],
        })
      )
    )
    const state = await fetchSearchSources()
    expect(state.providers[0]).toEqual({
      id: 'tavily',
      name: 'tavily',
      priority: 0,
      secret_ref: '',
      requires_key: true,
      configured: false,
      available: false,
      selected: false,
      docs_url: '',
      note: '',
      capabilities: [],
    })
  })

  it('切换主源只发 {id} 到 /search/provider', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({
        providers: [{ id: 'brave', name: 'Brave Search', configured: true, available: true, selected: true }],
        selected: 'brave',
        chain: ['brave'],
      })
    )
    vi.stubGlobal('fetch', fetchMock)

    const state = await selectSearchSource('brave')
    expect(state.selected).toBe('brave')

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe(`${BASE}/api/v1/search/provider`)
    expect(init.method).toBe('PUT')
    expect(JSON.parse(String(init.body))).toEqual({ id: 'brave' })
  })

  it('POST /search 只发 query，并按 used_source / attempt_details 收窄；缺计数保持 null', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({
        query: 'koven',
        used_source: 'brave',
        source: 'brave',
        degraded: true,
        attempts: ['tavily', 'brave'],
        attempt_details: [
          {
            source: 'tavily',
            ok: false,
            status: 'failed',
            error_code: 'RATE_LIMITED',
            message: 'HTTP 429 限流',
          },
          { source: 'brave', ok: true, status: 'ok', count: 3, latency_ms: 120 },
        ],
        failures: [{ source: 'tavily', code: 'RATE_LIMITED', message: 'HTTP 429 限流' }],
        skipped: [],
        results: [{ title: 'a' }, { title: 'b' }, { title: 'c' }],
      })
    )
    vi.stubGlobal('fetch', fetchMock)

    const trace = await runWebSearch('  koven  ')
    expect(trace.source).toBe('brave')
    expect(trace.degraded).toBe(true)
    expect(trace.result_count).toBe(3)
    expect(trace.attempt_details[0]).toEqual({
      source: 'tavily',
      ok: false,
      count: null,
      latency_ms: null,
      status: 'failed',
      error_code: 'RATE_LIMITED',
    })

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe(`${BASE}/api/v1/search`)
    expect(init.method).toBe('POST')
    expect(JSON.parse(String(init.body))).toEqual({ query: 'koven' })
  })
})

const DEGRADED_TRACE: SearchOutcomeRecord = {
  query: 'test',
  source: 'brave',
  degraded: true,
  attempts: ['tavily', 'brave'],
  attempt_details: [
    {
      source: 'tavily',
      ok: false,
      count: null,
      latency_ms: 88,
      status: 'failed',
      error_code: 'RATE_LIMITED',
    },
    { source: 'brave', ok: true, count: 3, latency_ms: 120, status: 'ok', error_code: '' },
  ],
  failures: [
    { source: 'tavily', code: 'RATE_LIMITED', message: 'HTTP 429', status_code: 429, latency_ms: 88 },
  ],
  skipped: [],
  result_count: 3,
}

const CLEAN_TRACE: SearchOutcomeRecord = {
  query: 'test',
  source: 'tavily',
  degraded: false,
  attempts: ['tavily'],
  attempt_details: [
    { source: 'tavily', ok: true, count: 2, latency_ms: 50, status: 'ok', error_code: '' },
  ],
  failures: [],
  skipped: [],
  result_count: 2,
}

const UNKNOWN_TRACE: SearchOutcomeRecord = {
  query: 'test',
  source: '',
  degraded: false,
  attempts: [],
  attempt_details: [
    {
      source: 'tavily',
      ok: false,
      count: null,
      latency_ms: null,
      status: 'skipped',
      error_code: 'SKIPPED_NO_KEY',
    },
  ],
  failures: [],
  skipped: [{ source: 'tavily', reason: 'MISSING_KEY' }],
  result_count: null,
}

describe('SearchView · real search trace', () => {
  it('degraded run names the actual source and the failed stage', () => {
    const html = renderView({ trace: DEGRADED_TRACE })
    expect(html).toContain('本次由 Brave Search 返回（Tavily 限流，降 1 级）')
    expect(html).toContain('data-search-attempt="tavily"')
    expect(html).toContain('data-search-attempt-status="failed"')
    expect(html).toContain('88ms')
    expect(html).toContain('3 条')
    expect(html).not.toContain('已连接')
  })

  it('non-degraded run is one sentence naming the source, no level count', () => {
    const html = renderView({ trace: CLEAN_TRACE })
    expect(html).toContain('由 Tavily 返回')
    expect(html).not.toContain('降 1 级')
  })

  it('missing fields say unknown instead of 0 / 0ms', () => {
    const html = renderView({ trace: UNKNOWN_TRACE })
    expect(html).toContain('本次来源未知')
    expect(html).toContain('条数未知')
    expect(html).toContain('耗时未知')
    expect(html).toContain('未配置密钥')
    expect(html).not.toContain('0 条')
    expect(html).not.toContain('0ms')
  })

  it('English UI translates the same conclusion', () => {
    const html = renderView({ trace: DEGRADED_TRACE }, 'en-US')
    expect(html).toContain('Returned by Brave Search (Tavily rate limited, 1 level(s) down)')
    expect(html).not.toContain('本次由')
  })

  it('renders the try-search field and result area only from real data', () => {
    const empty = renderView()
    expect(empty).toContain('data-search-try')
    expect(empty).not.toContain('data-search-trace')
    const filled = renderView({ trace: DEGRADED_TRACE, query: 'test' })
    expect(filled).toContain('data-search-trace')
    expect(filled).toContain('data-search-source-used="brave"')
  })
})
