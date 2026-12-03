/**
 * 工具与密钥页（od-09）重排后的行为测试（SSR，不依赖 jsdom）。
 *
 * 只看真实渲染：分组标题与计数、行网格、枚举翻译（不出现 http_bearer 等原始值）、
 * 真图标与 monogram 兜底、以及保存/测试按钮的可用性。
 */

import { describe, expect, it } from 'vitest'
import type { JSX } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import type { SecretCatalogItem } from './settingsApi'
import { TOOL_GROUPS, ToolGroupSection, ToolRow, groupTools } from './ToolsTab'
import type { ToolHandlers } from './ToolsTab'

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
    expect(html).toContain('搜索 + 抓取一体')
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
    expect(render(<ToolRow item={secret({ id: 'openai-image' })} {...handlers()} />)).toContain(
      'assets/tools/openai-image.ico'
    )
    expect(render(<ToolRow item={secret({ id: 'gemini-image' })} {...handlers()} />)).toContain(
      'assets/tools/gemini-image.png'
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
