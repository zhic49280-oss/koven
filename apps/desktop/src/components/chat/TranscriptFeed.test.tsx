/**
 * P4-04 对话流：Markdown 不执行脚本（XSS）、工具卡折叠、Wave 结算 Fork。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { ChatTurn } from '@/types/swarm'
import TranscriptFeed, { summarizeToolCalls } from './TranscriptFeed'
import { renderMarkdown } from './markdown'
import type { WaveCardData } from './waves'

function turn(overrides: Partial<ChatTurn>): ChatTurn {
  return {
    id: 't1',
    session_id: 's1',
    seq: 1,
    role: 'architect',
    content: '',
    created_at: Date.now(),
    ...overrides,
  }
}

const WAVE: WaveCardData = {
  key: 'r1:1',
  runId: 'r1',
  runTitle: '登录修复',
  wave: 1,
  status: 'done',
  totalCards: 3,
  doneCards: 3,
}

describe('renderMarkdown（XSS 红线）', () => {
  it('<img onerror> 与 <script> 只以转义文本出现', () => {
    const html = renderMarkdown('<img src=x onerror="alert(1)"> <script>alert(2)</script>')
    expect(html).toContain('&lt;img')
    expect(html).not.toContain('<img')
    expect(html).not.toContain('<script')
    expect(html).toContain('&lt;script&gt;')
  })

  it('javascript: 链接不生成 <a href>', () => {
    const html = renderMarkdown('[点我](javascript:alert(1))')
    expect(html).not.toContain('href="javascript')
    expect(html).not.toContain('<a ')
    expect(html).toContain('点我')
  })

  it('http(s) 链接、代码块与粗体正常渲染', () => {
    const html = renderMarkdown('**重点** `x=1`\n\n```ts\nconst a = 1\n```\n\n[文档](https://example.com)')
    expect(html).toContain('<strong>重点</strong>')
    expect(html).toContain('<code>x=1</code>')
    expect(html).toContain('<pre class="ds-code" data-lang="ts">')
    expect(html).toContain('href="https://example.com"')
    expect(html).toContain('rel="noreferrer noopener"')
  })
})

describe('TranscriptFeed', () => {
  it('消息正文经过安全渲染，不产生可执行 <img>', () => {
    const html = renderMarkup(
      <TranscriptFeed
        messages={[turn({ content: '你好 <img src=x onerror="alert(1)">' })]}
        waves={[]}
        onForkTurn={() => undefined}
      />
    )
    expect(html).toContain('&lt;img')
    expect(html).not.toContain('<img src=x')
    expect(html).toContain('data-testid="message-row"')
    expect(html).toContain('从这里新建对话')
  })

  it('工具调用渲染为折叠卡，参数无 [object Object]', () => {
    const raw = [{ name: 'read_file', status: 'completed', args: { path: 'core/db.py' } }]
    const summaries = summarizeToolCalls(raw)
    expect(summaries).toEqual([
      {
        key: 'tool-0',
        name: 'read_file',
        status: 'completed',
        payload: raw[0],
      },
    ])
    const html = renderMarkup(
      <TranscriptFeed messages={[turn({ tool_calls_json: raw })]} waves={[]} />
    )
    expect(html).toContain('<details')
    expect(html).toContain('read_file')
    expect(html).toContain('&quot;path&quot;: &quot;core/db.py&quot;')
    expect(html).not.toContain('[object Object]')
  })

  it('工具调用收敛成一行统计，展开后仍是折叠明细', () => {
    const raw = [
      { name: 'read_file', status: 'completed', args: { path: 'a.py' }, duration_ms: 600 },
      { name: 'read_file', status: 'completed', args: { path: 'b.py' }, duration_ms: 600 },
      { name: 'write_file', status: 'completed', args: { path: 'c.py' }, duration_ms: 600 },
      { name: 'run_command', status: 'completed', args: { cmd: 'pytest -q' }, duration_ms: 138_000 },
    ]
    const html = renderMarkup(<TranscriptFeed messages={[turn({ tool_calls_json: raw })]} waves={[]} />)
    expect(html).toContain('data-testid="tool-summary"')
    expect(html).toContain('4 次调用')
    expect(html).toContain('读 2')
    expect(html).toContain('写 1')
    expect(html).toContain('跑 1')
    // 4 段真实 duration_ms 之和 = 139.8s
    expect(html).toContain('2m20s')
    // 明细仍然是一条条折叠卡，JSON 原样展示
    expect(html).toContain('data-testid="tool-summary"')
    expect(html).toContain('&quot;pytest -q&quot;')
  })

  it('Wave 结算卡带 from_wave Fork 入口', () => {
    const html = renderMarkup(
      <TranscriptFeed messages={[]} waves={[WAVE]} onForkWave={() => undefined} />
    )
    expect(html).toContain('阶段 1')
    expect(html).toContain('3/3 个任务完成')
    expect(html).toContain('从这个阶段新建对话')
    expect(html).toContain('data-testid="fork-from-wave"')
  })

  it('阶段结算卡展示真实打回次数与耗时（缺数据时不补 0）', () => {
    const withStats: WaveCardData = { ...WAVE, rejected: 1, durationMs: 372_000 }
    const html = renderMarkup(<TranscriptFeed messages={[]} waves={[withStats]} />)
    expect(html).toContain('打回')
    expect(html).toContain('6m12s')

    const withoutStats = renderMarkup(<TranscriptFeed messages={[]} waves={[WAVE]} />)
    expect(withoutStats).not.toContain('打回')
    expect(withoutStats).not.toContain('6m12s')
  })

  it('无消息无 Wave 时渲染传入空态', () => {
    const html = renderMarkup(
      <TranscriptFeed messages={[]} waves={[]} empty={<span>空对话</span>} />
    )
    expect(html).toContain('空对话')
  })
})
