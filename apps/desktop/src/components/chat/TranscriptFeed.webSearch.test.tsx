/**
 * web_search 工具行：引擎徽标只来自真实 meta（used_source / degraded），
 * 拿不到就只显示工具名。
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

function renderSearch(
  payload: Record<string, unknown>,
  locale: 'zh-CN' | 'en-US' = 'zh-CN'
): string {
  return renderMarkup(
    <TranscriptFeed
      messages={[turn([{ name: 'web_search', status: 'completed', ...payload }])]}
      waves={[]}
    />,
    locale
  )
}

describe('web_search 工具行显示真实来源与降级次数', () => {
  it('降级时显示命中引擎与失败档数', () => {
    const html = renderSearch({
      meta: {
        used_source: 'brave',
        degraded: true,
        attempt_details: [
          { source: 'tavily', ok: false, status: 'failed', error_code: 'RATE_LIMITED' },
          { source: 'brave', ok: true, status: 'ok', count: 3 },
        ],
      },
    })
    expect(html).toContain('data-testid="tool-search-source"')
    expect(html).toContain('Brave · 降 1 级')
  })

  it('未降级只显示引擎名', () => {
    const html = renderSearch({ meta: { used_source: 'tavily', degraded: false } })
    expect(html).toContain('Tavily')
    expect(html).not.toContain('降 1 级')
    expect(html).not.toContain('降级')
  })

  it('拿不到 meta 时只显示工具名，不编来源', () => {
    const html = renderSearch({ args: { query: 'koven' } })
    expect(html).not.toContain('data-testid="tool-search-source"')
    expect(html).not.toContain('Brave')
  })

  it('降级但没有每档数据时只说降级，不编次数', () => {
    const html = renderSearch({ meta: { used_source: 'exa', degraded: true } })
    expect(html).toContain('Exa · 降级')
    expect(html).not.toContain('降 1 级')
  })

  it('英文界面同源翻译', () => {
    const html = renderSearch(
      {
        meta: {
          used_source: 'brave',
          degraded: true,
          attempt_details: [{ source: 'tavily', ok: false, status: 'failed' }],
        },
      },
      'en-US'
    )
    expect(html).toContain('Brave · 1 level(s) down')
  })
})
