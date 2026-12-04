/**
 * web_extract 明细（定向）：正常 / 截断 / 缺字段 三种数据形态。
 * 只验证工具明细区的人话渲染，不覆盖其它模块。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { ChatTurn } from '@/types/swarm'
import TranscriptFeed from './TranscriptFeed'

function turn(toolCalls: Array<Record<string, unknown>>): ChatTurn {
  return {
    id: 't1',
    session_id: 's1',
    seq: 1,
    role: 'architect',
    content: '',
    created_at: Date.now(),
    tool_calls_json: toolCalls,
  }
}

function renderWebExtract(
  results: Array<Record<string, unknown>>,
  locale: 'zh-CN' | 'en-US' = 'zh-CN',
  toolName = 'web_extract'
): string {
  return renderMarkup(
    <TranscriptFeed
      messages={[
        turn([
          {
            name: toolName,
            status: 'completed',
            meta: { results },
          },
        ]),
      ]}
      waves={[]}
    />,
    locale
  )
}

describe('web_extract 明细说人话', () => {
  it('正常结果展示「提取 N 字」，不出现截断与路径', () => {
    const html = renderWebExtract([
      { url: 'https://example.com/post', chars: 1200, char_count: 1200, truncated: false, full_text_path: '' },
    ])
    expect(html).toContain('https://example.com/post')
    expect(html).toContain('提取 1200 字')
    expect(html).not.toContain('已截断')
    expect(html).not.toContain('data-testid="web-extract-full-text-path"')
    // 已转成人话，不再把原始字段名摊给用户看。
    expect(html).not.toContain('&quot;char_count&quot;')
  })

  it('truncated=true 追加「已截断（原 M 字）」，并给出可复制的全文路径', () => {
    const html = renderWebExtract([
      {
        url: 'https://example.com/long',
        chars: 500,
        char_count: 2000,
        truncated: true,
        full_text_path: '/var/full/long-page.md',
      },
    ])
    expect(html).toContain('提取 500 字')
    expect(html).toContain('已截断（原 2000 字）')
    expect(html).toContain('全文')
    expect(html).toContain('/var/full/long-page.md')
    expect(html).toContain('data-testid="web-extract-full-text-path"')
    expect(html).toContain('user-select:all')
  })

  it('缺字段时不补 0：没有 chars / truncated / 路径就整段不渲染', () => {
    const html = renderWebExtract([{ url: 'https://example.com/plain' }])
    expect(html).toContain('https://example.com/plain')
    expect(html).not.toMatch(/提取 \d+ 字/)
    expect(html).not.toContain('0 字')
    expect(html).not.toContain('已截断')
    expect(html).not.toContain('data-testid="web-extract-full-text-path"')
  })

  it('英文界面走同名 key 的英文文案', () => {
    const html = renderWebExtract(
      [
        {
          url: 'https://example.com/en',
          chars: 500,
          char_count: 2000,
          truncated: true,
          full_text_path: '/var/full/en.md',
        },
      ],
      'en-US'
    )
    expect(html).toContain('500 chars extracted')
    expect(html).toContain('Truncated (2000 chars originally)')
    expect(html).toContain('Full text')
  })

  it('历史 web_fetch 记录按 web_extract 显示文案与明细', () => {
    const html = renderWebExtract(
      [{ url: 'https://example.com/legacy', chars: 800, char_count: 800, truncated: false }],
      'zh-CN',
      'web_fetch'
    )
    expect(html).toContain('网页提取')
    expect(html).toContain('data-testid="web-extract-results"')
    expect(html).toContain('提取 800 字')
  })

  it('新 web_extract 调用与历史 web_fetch 记录落到同一个标签', () => {
    const results = [
      { url: 'https://example.com/same', chars: 300, char_count: 300, truncated: false },
    ]
    const fresh = renderWebExtract(results, 'zh-CN', 'web_extract')
    const legacy = renderWebExtract(results, 'zh-CN', 'web_fetch')
    expect(fresh).toContain('网页提取')
    expect(legacy).toContain('网页提取')
    expect(fresh).not.toContain('执行工具')
    expect(legacy).not.toContain('执行工具')
  })

  it('其它工具的明细仍是原始 JSON（行为不变）', () => {
    const html = renderMarkup(
      <TranscriptFeed
        messages={[turn([{ name: 'read_file', status: 'completed', args: { path: 'core/db.py' } }])]}
        waves={[]}
      />
    )
    expect(html).toContain('&quot;path&quot;: &quot;core/db.py&quot;')
    expect(html).not.toContain('data-testid="web-extract-results"')
  })
})
