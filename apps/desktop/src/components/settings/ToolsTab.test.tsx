/**
 * 工具与密钥页（od-09）重排后的行为测试（SSR，不依赖 jsdom）。
 *
 * 只看真实渲染：分组标题与计数、行网格、枚举翻译（不出现 http_bearer 等原始值）、
 * 真图标与 monogram 兜底、以及保存/测试按钮的可用性。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { JSX } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { resetRuntimeCache } from '@/api/client'
import { I18nProvider } from '@/i18n'
import type { SecretCatalogItem } from './settingsApi'
import { saveSecret, testSecret, toSecretStatuses, fetchSecretCatalog } from './settingsApi'
import {
  TOOL_GROUPS,
  ToolGroupSection,
  ToolRow,
  classifyTestResult,
  groupTools,
  recheckTargets,
  saveAndVerify,
} from './ToolsTab'
import type { ToolHandlers } from './ToolsTab'

const BASE = 'http://127.0.0.1:5099'

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

beforeEach(() => {
  resetRuntimeCache()
  vi.stubGlobal('window', {
    ds: { getRuntime: async () => ({ baseUrl: BASE, token: 'test-token' }) },
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  resetRuntimeCache()
})

function secret(overrides: Partial<SecretCatalogItem> = {}): SecretCatalogItem {
  return {
    id: 'firecrawl',
    name: 'Firecrawl',
    category: 'search',
    docs_url: '',
    optional: true,
    ref: 'cred:search:firecrawl',
    test_kind: 'http_bearer',
    supported: true,
    capabilities: ['search', 'extract'],
    note: '搜索 + 抓取一体',
    via: 'api_key',
    provider_hint: '',
    ...overrides,
  }
}

function handlers(overrides: Partial<ToolHandlers> = {}): ToolHandlers {
  return {
    status: {},
    drafts: {},
    busy: '',
    saving: '',
    probe: {},
    onDraft: () => undefined,
    onSave: () => undefined,
    onTest: () => undefined,
    ...overrides,
  }
}

function render(node: JSX.Element, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

/** 取包含 marker 的那个 <button …> 开标签，用来断言 disabled 状态。 */
function buttonTag(html: string, marker: string): string {
  const index = html.indexOf(marker)
  if (index < 0) return ''
  return html.slice(html.lastIndexOf('<button', index), html.indexOf('>', index) + 1)
}

describe('ToolRow', () => {
  it('renders icon, translated kind badge, key input, status and actions', () => {
    const html = render(<ToolRow item={secret()} {...handlers()} />)
    expect(html).toContain('ds-cfg-logo')
    expect(html).toContain('Firecrawl')
    expect(html).toContain('Bearer 头')
    expect(html).toContain('data-tool-capability="search"')
    expect(html).toContain('data-tool-capability="extract"')
    expect(html).toContain('>搜索<')
    expect(html).toContain('>抓取<')
    expect(html).toContain('placeholder="粘贴密钥"')
    expect(html).toContain('未配置')
    expect(html).toContain('测试连接')
  })

  it('never prints a raw test_kind as visible text', () => {
    for (const kind of ['http_bearer', 'http_header', 'github_user', 'unsupported']) {
      const html = render(<ToolRow item={secret({ test_kind: kind })} {...handlers()} />)
      expect(html).not.toContain(`>${kind}<`)
    }
  })

  it('translates every test_kind into human wording', () => {
    const header = render(<ToolRow item={secret({ test_kind: 'http_header' })} {...handlers()} />)
    expect(header).toContain('自定义头')
    const github = render(<ToolRow item={secret({ test_kind: 'github_user' })} {...handlers()} />)
    expect(github).toContain('GitHub Token')
    const none = render(<ToolRow item={secret({ test_kind: 'unsupported' })} {...handlers()} />)
    expect(none).toContain('无法测试')
  })

  it('shows the masked value of a configured key instead of the placeholder', () => {
    const html = render(
      <ToolRow
        item={secret()}
        {...handlers({
          status: { firecrawl: { id: 'firecrawl', configured: true, masked: 'sk-••••1234' } },
        })}
      />
    )
    expect(html).toContain('已配置 · sk-••••1234')
    expect(html).toContain('placeholder="••••••••"')
  })

  it('enables save only after a draft is typed', () => {
    const empty = render(<ToolRow item={secret()} {...handlers()} />)
    expect(buttonTag(empty, 'data-tool-save')).toContain('disabled')
    const typed = render(<ToolRow item={secret()} {...handlers({ drafts: { firecrawl: 'sk-1' } })} />)
    expect(buttonTag(typed, 'data-tool-save')).not.toContain('disabled')
  })

  it('keeps subscription entries out of the key form and marks them as such', () => {
    const html = render(
      <ToolRow
        item={secret({
          id: 'hermes-image',
          name: 'Hermes 订阅',
          category: 'media',
          via: 'subscription',
          supported: false,
          test_kind: 'unsupported',
          capabilities: ['image', 'subscription'],
          provider_hint: 'Nous Portal 订阅 · fal 队列',
        })}
        {...handlers()}
      />
    )
    expect(html).not.toContain('data-tool-key')
    expect(html).toContain('无需 Key')
    expect(html).toContain('订阅提供')
    expect(html).toContain('>订阅<')
  })

  it('prefers the bundled assets/tools logo, png and ico alike', () => {
    expect(render(<ToolRow item={secret({ id: 'firecrawl' })} {...handlers()} />)).toContain(
      'assets/tools/firecrawl.png'
    )
    // providers 里有 replicate.jpg，tools 里的同名 png 优先
    expect(render(<ToolRow item={secret({ id: 'replicate' })} {...handlers()} />)).toContain(
      'assets/tools/replicate.png'
    )
    // 同品牌只留一份图：openai / gemini 的 tools 副本已删，统一用 providers 下的
    expect(render(<ToolRow item={secret({ id: 'openai-image' })} {...handlers()} />)).toContain(
      'assets/providers/openai.ico'
    )
    expect(render(<ToolRow item={secret({ id: 'gemini-image' })} {...handlers()} />)).toContain(
      'assets/providers/gemini.png'
    )
  })

  it('falls back from assets/tools to assets/providers and then to the monogram block', () => {
    // google-image-sub 没有同名图，复用 assets/providers 的 gemini
    expect(render(<ToolRow item={secret({ id: 'google-image-sub' })} {...handlers()} />)).toContain(
      'assets/providers/gemini.png'
    )
    // brv 两级都没有品牌图，落两字缩写方块
    expect(render(<ToolRow item={secret({ id: 'brv' })} {...handlers()} />)).toContain(
      'ds-cfg-logo--mono'
    )
  })

  it('renders English labels when the locale is en-US', () => {
    const html = render(<ToolRow item={secret()} {...handlers()} />, 'en-US')
    expect(html).toContain('Bearer header')
    expect(html).toContain('Not set')
    expect(html).toContain('placeholder="Paste key"')
  })

  it('never renders a test button for unsupported entries', () => {
    const html = render(
      <ToolRow item={secret({ test_kind: 'unsupported', supported: false })} {...handlers()} />
    )
    expect(html).not.toContain('data-tool-test')
    // 有 Key 的条目仍然可以保存，只是不提供假的「测试」按钮。
    expect(html).toContain('data-tool-save')
  })

  it('renders capability chips straight from the catalog, one per capability', () => {
    const both = render(<ToolRow item={secret()} {...handlers()} />)
    expect(both).toContain('data-tool-caps="search,extract"')
    const searchOnly = render(
      <ToolRow item={secret({ id: 'brave', capabilities: ['search'] })} {...handlers()} />
    )
    expect(searchOnly).toContain('data-tool-capability="search"')
    expect(searchOnly).not.toContain('data-tool-capability="extract"')
    const none = render(
      <ToolRow item={secret({ id: 'hindsight', capabilities: [] })} {...handlers()} />
    )
    expect(none).toContain('data-tool-caps=""')
    expect(none).toContain('>—<')
  })

  it('writes real verification outcomes into the status cell, with a next step on failure', () => {
    const ok = render(
      <ToolRow item={secret()} {...handlers({ probe: { firecrawl: { state: 'ok', latencyMs: 412 } } })} />
    )
    expect(ok).toContain('可用 · 412ms')

    const invalid = render(
      <ToolRow item={secret()} {...handlers({ probe: { firecrawl: { state: 'invalid' } } })} />
    )
    expect(invalid).toContain('密钥无效')
    expect(invalid).toContain('重新复制密钥')

    const network = render(
      <ToolRow item={secret()} {...handlers({ probe: { firecrawl: { state: 'network' } } })} />
    )
    expect(network).toContain('网络失败')
    expect(network).toContain('检查网络或代理')
  })

  it('shows 验证中 on the save button while save + verification is running', () => {
    const html = render(
      <ToolRow
        item={secret()}
        {...handlers({ saving: 'firecrawl', drafts: { firecrawl: 'fc-1' } })}
      />
    )
    expect(buttonTag(html, 'data-tool-save')).toContain('disabled')
    expect(html).toContain('验证中')
    expect(html).not.toContain('>保存<')
  })
})

describe('ToolGroupSection', () => {
  const ITEMS: SecretCatalogItem[] = [
    secret({ id: 'firecrawl', name: 'Firecrawl', category: 'search' }),
    secret({ id: 'github', name: 'GitHub Token', category: 'code', test_kind: 'github_user' }),
    secret({ id: 'fal', name: 'fal.ai（FLUX）', category: 'media', provider_hint: 'FLUX' }),
    secret({
      id: 'elevenlabs',
      name: 'ElevenLabs',
      category: 'media',
      test_kind: 'http_header',
      supported: true,
    }),
    secret({ id: 'brv', name: 'BRV', category: 'other', test_kind: 'unsupported' }),
    secret({
      id: 'hermes-image',
      name: 'Hermes 订阅',
      category: 'media',
      via: 'subscription',
      test_kind: 'unsupported',
      supported: false,
    }),
  ]

  it('merges image and voice into one card with a count badge and a hint', () => {
    const imageGroup = TOOL_GROUPS.find((group) => group.id === 'image')
    expect(imageGroup).toBeDefined()
    const html = render(
      <ToolGroupSection
        group={imageGroup!}
        items={groupTools(ITEMS, 'image')}
        {...handlers()}
      />
    )
    expect(html).toContain('图像与语音')
    expect(html).toContain('<span class="ds-cfg-count">2</span>')
    expect(html).toContain('图像与语音生成服务')
    expect(html).toContain('fal.ai（FLUX）')
    expect(html).toContain('ElevenLabs')
    expect(html).not.toContain('Firecrawl')
  })

  it('renders the subscription card separately from key-based entries', () => {
    const subscriptionGroup = TOOL_GROUPS.find((group) => group.id === 'subscription')
    const html = render(
      <ToolGroupSection
        group={subscriptionGroup!}
        items={groupTools(ITEMS, 'subscription')}
        {...handlers()}
      />
    )
    expect(html).toContain('订阅提供')
    expect(html).toContain('<span class="ds-cfg-count">1</span>')
    expect(html).toContain('Hermes 订阅')
    expect(html).not.toContain('fal.ai（FLUX）')
  })

  it('renders nothing for an empty group', () => {
    const group = TOOL_GROUPS[0]
    expect(render(<ToolGroupSection group={group} items={[]} {...handlers()} />)).toBe('')
  })
})

describe('settingsApi · 工具与密钥读写边界', () => {
  it('GET /secrets 只保留 id / configured / masked，后端多给的明文被丢弃', () => {
    const statuses = toSecretStatuses({
      items: [
        {
          id: 'firecrawl',
          configured: true,
          masked: 'fc-5••••9d6c',
          value: 'fc-5-plaintext-secret-9d6c',
        },
        { id: 'exa', configured: false, masked: '' },
      ],
    })
    expect(statuses).toEqual([
      { id: 'firecrawl', configured: true, masked: 'fc-5••••9d6c' },
      { id: 'exa', configured: false, masked: '' },
    ])
    expect(JSON.stringify(statuses)).not.toContain('plaintext')
  })

  it('写入走 PUT /secrets/{id}，响应不进入返回值', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({ id: 'firecrawl', configured: true, masked: 'fc-5••••9d6c' })
    )
    vi.stubGlobal('fetch', fetchMock)

    await saveSecret('firecrawl', 'fc-5-new-key')

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe(`${BASE}/api/v1/secrets/firecrawl`)
    expect(init.method).toBe('PUT')
    expect(JSON.parse(String(init.body))).toEqual({ value: 'fc-5-new-key' })
  })

  it('测试连接走 POST /secrets/{id}/test，返回真实延迟与错误', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ ok: true, supported: true, latency_ms: 142, masked: 'fc-5••••9d6c' }))
      .mockResolvedValueOnce(jsonResponse({ ok: false, supported: true, message: 'HTTP 401', error_code: 'AUTH_FAILED', status_code: 401 }))
    vi.stubGlobal('fetch', fetchMock)

    const ok = await testSecret('firecrawl')
    expect(ok.ok).toBe(true)
    expect(ok.supported).toBe(true)
    expect(ok.latency_ms).toBe(142)

    const failed = await testSecret('github')
    expect(failed.ok).toBe(false)
    expect(failed.error_code).toBe('AUTH_FAILED')
    expect(failed.status_code).toBe(401)
    expect(failed.message).toBe('HTTP 401')

    const [firstUrl, firstInit] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(firstUrl).toBe(`${BASE}/api/v1/secrets/firecrawl/test`)
    expect(firstInit.method).toBe('POST')
  })

  it('目录解析保留 capabilities，缺字段或非数组回落空数组', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({
        items: [
          { ...secret(), capabilities: ['search', 'extract'] },
          { ...secret({ id: 'deepseek' }), capabilities: undefined },
          { ...secret({ id: 'brave' }), capabilities: 'search' },
        ],
      })
    )
    vi.stubGlobal('fetch', fetchMock)

    const items = await fetchSecretCatalog()
    expect(items[0].capabilities).toEqual(['search', 'extract'])
    expect(items[1].capabilities).toEqual([])
    expect(items[2].capabilities).toEqual([])
  })
})

describe('保存后自动验证', () => {
  it('先写密钥、刷新状态，再对 supported 条目发真实验证', async () => {
    const calls: string[] = []
    const result = await saveAndVerify('firecrawl', 'fc-1', true, {
      save: async (id, value) => {
        calls.push(`save:${id}:${value}`)
      },
      onSaved: () => {
        calls.push('reload')
      },
      test: async (id) => {
        calls.push(`test:${id}`)
        return { ok: true, supported: true, latency_ms: 412 }
      },
    })
    expect(calls).toEqual(['save:firecrawl:fc-1', 'reload', 'test:firecrawl'])
    expect(result?.state).toBe('ok')
    expect(result?.latencyMs).toBe(412)
  })

  it('没有可验证端点的条目不调用 test', async () => {
    const test = vi.fn()
    const result = await saveAndVerify('fal', 'fal-1', false, {
      save: async () => undefined,
      test,
    })
    expect(result).toBeNull()
    expect(test).not.toHaveBeenCalled()
  })

  it('保存失败就不再验证没写进去的 Key', async () => {
    const test = vi.fn()
    await expect(
      saveAndVerify('firecrawl', 'fc-1', true, {
        save: async () => {
          throw new Error('vault down')
        },
        test,
      })
    ).rejects.toThrow('vault down')
    expect(test).not.toHaveBeenCalled()
  })

  it('把真实错误码收敛成密钥无效 / 网络失败 / 限流', () => {
    expect(
      classifyTestResult({ ok: false, supported: true, error_code: 'AUTH_FAILED' }).state
    ).toBe('invalid')
    expect(
      classifyTestResult({ ok: false, supported: true, error_code: 'TIMEOUT' }).state
    ).toBe('network')
    expect(
      classifyTestResult({ ok: false, supported: true, error_code: 'RATE_LIMITED' }).state
    ).toBe('busy')
    expect(
      classifyTestResult({ ok: false, supported: false, error_code: 'UNSUPPORTED' }).state
    ).toBe('unsupported')
  })

  it('全部重新检查只挑 supported 且已配置的条目', () => {
    const items: SecretCatalogItem[] = [
      secret({ id: 'firecrawl' }),
      secret({ id: 'fal', supported: false, test_kind: 'unsupported' }),
      secret({ id: 'brave' }),
      secret({ id: 'exa' }),
    ]
    const targets = recheckTargets(items, {
      firecrawl: { id: 'firecrawl', configured: true, masked: 'fc-••••1' },
      fal: { id: 'fal', configured: true, masked: 'fa-••••1' },
      brave: { id: 'brave', configured: false, masked: '' },
      exa: { id: 'exa', configured: true, masked: 'ex-••••1' },
    })
    expect(targets).toEqual(['firecrawl', 'exa'])
  })
})
