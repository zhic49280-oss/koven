/**
 * P4-04 对话流：Markdown 不执行脚本（XSS）、工具卡折叠、Wave 结算 Fork。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { ChatTurnSegment, SegmentedChatTurn } from '@/types/swarm'
import TranscriptFeed, {
  decisionPromptOf,
  isClampable,
  messageTimestampLabel,
  sendDecisionChoice,
  summarizeToolCalls,
  ToolCallGroup,
} from './TranscriptFeed'
import { renderMarkdown } from './markdown'
import type { WaveCardData } from './waves'

function turn(overrides: Partial<SegmentedChatTurn>): SegmentedChatTurn {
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

  it('工具调用折叠成一组：一行统计 + 明细仍在', () => {
    const raw = [
      { name: 'read_file', status: 'completed', args: { path: 'a.py' }, duration_ms: 600 },
      { name: 'read_file', status: 'completed', args: { path: 'b.py' }, duration_ms: 600 },
      { name: 'write_file', status: 'completed', args: { path: 'c.py' }, duration_ms: 600 },
      { name: 'run_command', status: 'completed', args: { cmd: 'pytest -q' }, duration_ms: 138_000 },
    ]
    const html = renderMarkup(<TranscriptFeed messages={[turn({ tool_calls_json: raw })]} waves={[]} />)
    expect(html).toContain('data-testid="tool-summary"')
    // 折叠组的统计文案：按分组动词 + 真实总耗时，不再出现「调用了 N 次工具」。
    expect(html).toContain('读 2 · 写 1 · 跑 1 · 2m20s')
    expect(html).not.toContain('调用了 4 次工具')
    // 明细仍在（原文 JSON 展开后可见）
    expect(html).toContain('&quot;pytest -q&quot;')
  })

  it('展开后逐条显示工具名、参数摘要、结果首行与耗时，顺序与事件一致', () => {
    const raw = [
      {
        name: 'read_file',
        status: 'completed',
        args: { path: 'a.py' },
        output: 'first line\nsecond line',
        duration_ms: 120,
      },
      {
        name: 'run_command',
        status: 'completed',
        args: { cmd: 'pytest -q' },
        result: { text: '3 passed' },
        duration_ms: 240,
      },
      {
        name: 'write_file',
        status: 'error',
        args: { path: 'b.py' },
        error: 'permission denied',
        started_at: 1_700_000_000,
        finished_at: 1_700_000_000.03,
      },
    ]
    const html = renderMarkup(<TranscriptFeed messages={[turn({ tool_calls_json: raw })]} waves={[]} />)

    const summaryTag = /<details[^>]*data-testid="tool-summary"[^>]*>/.exec(html)?.[0] ?? ''
    expect(summaryTag).toContain('data-expanded="false"')
    expect(summaryTag).not.toContain('open')
    expect(html).toContain('data-testid="tool-detail-list"')
    expect(html.match(/data-testid="tool-call-row"/g)?.length).toBe(3)
    // 名称 / 参数 / 结果首行 / 耗时都有真实来源。
    expect(html).toContain('path=a.py')
    expect(html).toContain('first line')
    expect(html).toContain('120ms')
    expect(html).toContain('cmd=pytest -q')
    expect(html).toContain('3 passed')
    expect(html).toContain('240ms')
    expect(html).toContain('path=b.py')
    expect(html).toContain('permission denied')
    expect(html).toContain('30ms')

    // 顺序与 tool_calls_json 一致：a.py → pytest -q → b.py。
    const first = html.indexOf('path=a.py')
    const second = html.indexOf('cmd=pytest -q')
    const third = html.indexOf('path=b.py')
    expect(first).toBeGreaterThanOrEqual(0)
    expect(first).toBeLessThan(second)
    expect(second).toBeLessThan(third)
  })

  it('没有真实工具调用时显示「暂无工具调用」，不造假条目', () => {
    const html = renderMarkup(<ToolCallGroup tools={[]} />)
    expect(html).toContain('data-testid="tool-detail-list"')
    expect(html).toContain('data-testid="tool-empty"')
    expect(html).toContain('暂无工具调用')
    expect(html).not.toContain('data-testid="tool-call-row"')
  })

  it('每条消息的 Fork 收进默认折叠的 hover 菜单，不再平铺', () => {
    const html = renderMarkup(
      <TranscriptFeed messages={[turn({ content: '你好' })]} waves={[]} onForkTurn={() => undefined} />
    )
    expect(html).toContain('data-testid="message-actions-menu"')
    const menuTag = /<details[^>]*data-testid="message-actions-menu"[^>]*>/.exec(html)?.[0] ?? ''
    expect(menuTag).toContain('ds-msg-menu')
    expect(menuTag).not.toContain('open')
    expect(html.indexOf('data-testid="message-actions-menu"')).toBeLessThan(
      html.indexOf('data-testid="fork-from-turn"')
    )
    expect(html).toContain('ds-msg-actions')
    expect(html).toContain('从这里新建对话')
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

  it('有打回事件时渲染琥珀卡：谁/原因/时间/卡片 id 都在', () => {
    const rejection = {
      card_id: 'card-a4-01',
      reason: '证据不足：缺测试输出',
      at: Date.now() / 1000 - 30,
      by: 'verifier',
    }
    const html = renderMarkup(
      <TranscriptFeed
        messages={[]}
        waves={[]}
        rejections={[rejection]}
        empty={<span>空对话</span>}
        onLocateCard={() => undefined}
      />
    )
    expect(html).toContain('data-testid="rejection-card"')
    expect(html).toContain('data-card-id="card-a4-01"')
    expect(html).toContain('打回')
    expect(html).toContain('证据不足：缺测试输出')
    expect(html).toContain('来自 verifier')
    expect(html).toContain('定位任务卡')
    expect(html).not.toContain('空对话')
  })

  it('无打回事件时不渲染打回卡（不补空卡）', () => {
    const html = renderMarkup(
      <TranscriptFeed
        messages={[turn({ content: '正常对话' })]}
        waves={[]}
        rejections={[]}
      />
    )
    expect(html).not.toContain('data-testid="rejection-card"')
    expect(html).not.toContain('定位任务卡')
  })
})

describe('压缩分隔行（BACKLOG B-A2）', () => {
  const compactedTurn = (id: string, seq: number, group: string, extra: Partial<SegmentedChatTurn> = {}) =>
    turn({ id, seq, content: `第 ${String(seq)} 轮`, is_compacted: 1, compacted_group_id: group, ...extra })

  it('5 轮压缩 → 首个压缩轮位置出现一次分隔行，N = 5', () => {
    const messages = [
      compactedTurn('t1', 1, 'cmp-1'),
      compactedTurn('t2', 2, 'cmp-1'),
      compactedTurn('t3', 3, 'cmp-1'),
      compactedTurn('t4', 4, 'cmp-1'),
      compactedTurn('t5', 5, 'cmp-1'),
      turn({ id: 't6', seq: 6, content: '最新一轮' }),
    ]
    const html = renderMarkup(<TranscriptFeed messages={messages} waves={[]} />)

    expect(html.match(/data-testid="compaction-divider"/g)?.length).toBe(1)
    expect(html).toContain('更早 5 轮已压缩为索引')
    expect(html.indexOf('data-testid="compaction-divider"')).toBeLessThan(
      html.indexOf('第 1 轮')
    )
    expect(html.indexOf('第 5 轮')).toBeLessThan(html.indexOf('最新一轮'))
  })

  it('未压缩会话不出现分隔行', () => {
    const html = renderMarkup(
      <TranscriptFeed messages={[turn({ id: 't1', seq: 1, content: '你好' })]} waves={[]} />
    )
    expect(html).not.toContain('data-testid="compaction-divider"')
    expect(html).not.toContain('已压缩为索引')
  })

  it('有摘要才可展开；没有摘要时只是分隔线', () => {
    const withSummary = renderMarkup(
      <TranscriptFeed
        messages={[compactedTurn('t1', 1, 'cmp-1', { compacted_summary: '## 决定\n- 用 A' })]}
        waves={[]}
      />
    )
    expect(withSummary).toContain('<details')
    expect(withSummary).toContain('data-testid="compaction-summary"')
    expect(withSummary).toContain('## 决定')

    const withoutSummary = renderMarkup(
      <TranscriptFeed messages={[compactedTurn('t1', 1, 'cmp-1')]} waves={[]} />
    )
    expect(withoutSummary).toContain('data-testid="compaction-divider"')
    expect(withoutSummary).not.toContain('<details')
    expect(withoutSummary).not.toContain('data-testid="compaction-summary"')
  })

  it('两个压缩组各出现一次分隔行，轮数按组独立统计', () => {
    const html = renderMarkup(
      <TranscriptFeed
        messages={[
          compactedTurn('t1', 1, 'cmp-1'),
          compactedTurn('t2', 2, 'cmp-1'),
          compactedTurn('t3', 3, 'cmp-2'),
          compactedTurn('t4', 4, 'cmp-2'),
          compactedTurn('t5', 5, 'cmp-2'),
        ]}
        waves={[]}
      />
    )
    expect(html.match(/data-testid="compaction-divider"/g)?.length).toBe(2)
    expect(html).toContain('更早 2 轮已压缩为索引')
    expect(html).toContain('更早 3 轮已压缩为索引')
  })
})

describe('按 segments_json 还原真实顺序', () => {
  const summaryCount = (html: string): number =>
    html.match(/data-testid="tool-summary"/g)?.length ?? 0

  it('新格式多段：正文与工具组按片段顺序交错，不再一轮一组', () => {
    const segments: ChatTurnSegment[] = [
      { kind: 'text', text: '先读文件。' },
      { kind: 'tool', name: 'read_file', call_id: 'call_1' },
      { kind: 'text', text: '再查日志。' },
      { kind: 'tool', name: 'run_command', call_id: 'call_2' },
    ]
    const html = renderMarkup(
      <TranscriptFeed
        messages={[turn({ content: '先读文件。再查日志。', segments_json: segments })]}
        waves={[]}
      />
    )
    const firstText = html.indexOf('先读文件。')
    const firstTools = html.indexOf('data-testid="tool-summary"')
    const secondText = html.indexOf('再查日志。')
    const secondTools = html.lastIndexOf('data-testid="tool-summary"')

    expect(firstText).toBeGreaterThanOrEqual(0)
    expect(firstText).toBeLessThan(firstTools)
    expect(firstTools).toBeLessThan(secondText)
    expect(secondText).toBeLessThan(secondTools)
    expect(summaryCount(html)).toBe(2)
  })

  it('segments_json 为 JSON 字符串时同样按段还原', () => {
    const segments: ChatTurnSegment[] = [
      { kind: 'text', text: '先解释。' },
      { kind: 'tool', name: 'read_file', call_id: 'call_1' },
      { kind: 'text', text: '然后总结。' },
    ]
    const html = renderMarkup(
      <TranscriptFeed
        messages={[
          turn({ content: '先解释。然后总结。', segments_json: JSON.stringify(segments) }),
        ]}
        waves={[]}
      />
    )
    expect(html.indexOf('先解释。')).toBeLessThan(html.indexOf('data-testid="tool-summary"'))
    expect(html.indexOf('data-testid="tool-summary"')).toBeLessThan(html.indexOf('然后总结。'))
    expect(summaryCount(html)).toBe(1)
  })

  it('旧格式（segments 缺失或空串）回退：正文整块在前，工具组一轮一组', () => {
    const raw = [{ name: 'read_file', status: 'completed', args: { path: 'a.py' } }]

    const emptySegments = renderMarkup(
      <TranscriptFeed
        messages={[turn({ content: '旧数据正文', tool_calls_json: raw, segments_json: '' })]}
        waves={[]}
      />
    )
    expect(emptySegments).toContain('旧数据正文')
    expect(emptySegments).toContain('读 1')
    expect(emptySegments).not.toContain('调用了 1 次工具')
    expect(summaryCount(emptySegments)).toBe(1)
    expect(emptySegments.indexOf('旧数据正文')).toBeLessThan(
      emptySegments.indexOf('data-testid="tool-summary"')
    )

    const missing = renderMarkup(
      <TranscriptFeed messages={[turn({ content: '旧数据正文', tool_calls_json: raw })]} waves={[]} />
    )
    expect(missing).toContain('旧数据正文')
    expect(summaryCount(missing)).toBe(1)
  })

  it('连续工具段之间夹空文本时不拆成两组', () => {
    const segments: ChatTurnSegment[] = [
      { kind: 'tool', name: 'read_file', call_id: 'call_1' },
      { kind: 'text', text: '   ' },
      { kind: 'tool', name: 'read_file', call_id: 'call_2' },
    ]
    const html = renderMarkup(
      <TranscriptFeed messages={[turn({ segments_json: segments })]} waves={[]} />
    )
    expect(summaryCount(html)).toBe(1)
    expect(html).toContain('读 2')
  })

  it('片段工具按 call_id 复用扁平明细的真实参数与状态', () => {
    const segments: ChatTurnSegment[] = [
      { kind: 'text', text: '跑测试。' },
      { kind: 'tool', name: 'run_command', call_id: 'call_9' },
    ]
    const raw = [
      { id: 'call_9', name: 'run_command', status: 'error', args: { cmd: 'pytest -q' } },
    ]
    const html = renderMarkup(
      <TranscriptFeed
        messages={[turn({ content: '跑测试。', segments_json: segments, tool_calls_json: raw })]}
        waves={[]}
      />
    )
    expect(html).toContain('&quot;pytest -q&quot;')
    expect(html).toContain('出错')
  })
})

describe('本地系统行（/ 命令结果）', () => {
  it('命令结果按本地行渲染，不写 role、成功与失败样式可区分', () => {
    const html = renderMarkup(
      <TranscriptFeed
        messages={[]}
        waves={[]}
        localLines={[
          { text: '上下文 12000 / 128000 · 缓存 42% · 速度 13.2 t/s', ok: true },
          { text: '导出暂不可用。', ok: false },
        ]}
      />
    )
    expect(html).toContain('data-testid="command-log"')
    expect(html).toContain('上下文 12000 / 128000')
    expect(html).toMatch(/data-ok="true"/)
    expect(html).toMatch(/data-ok="false"[^>]*class="ds-command-line is-error"|class="ds-command-line is-error"[^>]*data-ok="false"/)
    expect(html).not.toContain('message-role-label')
  })
})

describe('A1 消息元信息', () => {
  const now = new Date(2026, 11, 5, 14, 40, 0).getTime()

  it('1 小时内显示相对时间；当天显示时刻；昨天带「昨天」；更早带日期', () => {
    expect(messageTimestampLabel(now - 8 * 60 * 1000, now)).toEqual({
      key: 'time.minutesAgo',
      vars: { n: '8' },
    })
    expect(messageTimestampLabel(now - 2 * 60 * 60 * 1000, now)).toEqual({
      key: 'chat.time.clock',
      vars: { time: '12:40' },
    })
    expect(messageTimestampLabel(now - 25 * 60 * 60 * 1000, now)).toEqual({
      key: 'chat.time.yesterday',
      vars: { time: '13:40' },
    })
    expect(messageTimestampLabel(new Date(2026, 11, 3, 9, 5, 0).getTime(), now)).toEqual({
      key: 'chat.time.date',
      vars: { date: '12-03', time: '09:05' },
    })
  })

  it('消息头只出现角色 + 时间，不再渲染内部序号', () => {
    const html = renderMarkup(
      <TranscriptFeed
        messages={[turn({ seq: 42, created_at: Date.now() - 8 * 60 * 1000, content: '你好' })]}
        waves={[]}
      />
    )
    expect(html).not.toContain('#42')
    expect(html).not.toContain('ds-msg-seq')
    expect(html).toMatch(/data-testid="message-time">8 分钟前/)
  })
})

describe('A2 三行折叠', () => {
  it('短正文不出现展开按钮；长正文默认夹住并给出展开文案', () => {
    expect(isClampable('短句')).toBe(false)
    expect(isClampable('a'.repeat(200))).toBe(true)

    const short = renderMarkup(<TranscriptFeed messages={[turn({ content: '短句' })]} waves={[]} />)
    expect(short).not.toContain('data-testid="message-toggle"')

    const long = renderMarkup(
      <TranscriptFeed messages={[turn({ content: '长'.repeat(220) })]} waves={[]} />
    )
    expect(long).toContain('data-clamped="true"')
    expect(long).toContain('data-testid="message-toggle"')
    expect(long).toContain('展开')
  })
})

describe('A3 工具行统计文案', () => {
  it('只显示 count>0 的分组；没有耗时就不显示时长', () => {
    const html = renderMarkup(
      <ToolCallGroup
        tools={[
          { key: '1', name: 'web_search', status: 'done', payload: {} },
          { key: '2', name: 'read_file', status: 'done', payload: {} },
        ]}
      />
    )
    expect(html).toContain('读 1 · 查 1')
    expect(html).not.toContain('其它')
    expect(html).not.toMatch(/\d+(\.\d+)?s\b/)
  })

  it('空调用用虚线空态，正常行默认 solid', () => {
    const empty = renderMarkup(<ToolCallGroup tools={[]} />)
    expect(empty).toContain('ds-toolsum is-empty')
    expect(empty).toContain('暂无工具调用')

    const solid = renderMarkup(
      <ToolCallGroup tools={[{ key: '1', name: 'read_file', status: 'done', payload: {} }]} />
    )
    expect(solid).not.toContain('is-empty')
  })

  it('koven_* 协作工具折叠成「调度 3」，明细行给具体动作名', () => {
    const html = renderMarkup(
      <ToolCallGroup
        tools={[
          { key: '1', name: 'koven_init_run', status: 'done', payload: {} },
          { key: '2', name: 'koven_lock_contract', status: 'done', payload: {} },
          { key: '3', name: 'koven_dispatch_wave', status: 'done', payload: {} },
        ]}
      />
    )
    expect(html).toContain('调度 3')
    expect(html).not.toContain('其它 3')
    expect(html).toContain('初始化 Run')
    expect(html).toContain('锁定契约')
    expect(html).toContain('派发波次')
    // 具体动作名优先，不落「执行工具」/「调度工具」兜底。
    expect(html).not.toContain('执行工具')
    expect(html).not.toContain('调度工具')
  })

  it('未知 koven_* 仍归「调度」并用「调度工具」兜底，不落「其它」', () => {
    const html = renderMarkup(
      <ToolCallGroup
        tools={[{ key: '1', name: 'koven_brand_new_tool', status: 'done', payload: {} }]}
      />
    )
    expect(html).toContain('调度 1')
    expect(html).toContain('调度工具')
    expect(html).not.toContain('其它 1')
  })
})

describe('A4 决策卡（显式 kind=decision 才渲染）', () => {
  const decisionTurn = {
    ...turn({ id: 'd1', content: '选择合并策略' }),
    kind: 'decision',
    options: ['逐个合入', '一次性合入'],
  } as unknown as SegmentedChatTurn

  it('后端普通 turn 不带 kind 时不渲染决策卡（不造假数据）', () => {
    const html = renderMarkup(
      <TranscriptFeed messages={[turn({ content: '普通回复' })]} waves={[]} />
    )
    expect(html).not.toContain('data-testid="decision-card"')
    expect(decisionPromptOf(turn({ content: '普通回复' }))).toBeNull()
  })

  it('decision turn 渲染标题 + 选项按钮', () => {
    expect(decisionPromptOf(decisionTurn)).toEqual({
      title: '选择合并策略',
      choices: [
        { key: 'choice-0', label: '逐个合入' },
        { key: 'choice-1', label: '一次性合入' },
      ],
    })
    const html = renderMarkup(<TranscriptFeed messages={[decisionTurn]} waves={[]} />)
    expect(html).toContain('data-testid="decision-card"')
    expect(html).toContain('选择合并策略')
    expect(html.match(/data-testid="decision-choice"/g)?.length).toBe(2)
  })

  it('点选项走真实发送端点（普通 turn + 快照重载）', async () => {
    const sent: Array<{ sessionId: string; body: unknown }> = []
    const reloaded: string[] = []
    await sendDecisionChoice(decisionTurn, '一次性合入', {
      send: async (sessionId, body) => {
        sent.push({ sessionId, body })
        return {}
      },
      reload: async (sessionId) => {
        reloaded.push(sessionId)
      },
    })
    expect(sent).toHaveLength(1)
    expect(sent[0]?.sessionId).toBe('s1')
    expect(JSON.stringify(sent[0]?.body)).toContain('一次性合入')
    expect(reloaded).toEqual(['s1'])
  })
})

describe('A5 空态示例目标', () => {
  it('没有上层空态时显示标题 + 3 个示例（都 ≤18 字）', () => {
    const html = renderMarkup(<TranscriptFeed messages={[]} waves={[]} />)
    expect(html).toContain('data-testid="chat-starter"')
    expect(html).toContain('从一个目标开始')
    const examples = [...html.matchAll(/data-testid="starter-example"[^>]*>([^<]+)</g)].map(
      (match) => match[1] ?? ''
    )
    expect(examples).toHaveLength(3)
    for (const label of examples) {
      expect([...label].length).toBeLessThanOrEqual(18)
    }
  })

  it('上层已给空态时只补示例，不重复标题', () => {
    const html = renderMarkup(
      <TranscriptFeed messages={[]} waves={[]} empty={<span>空对话</span>} />
    )
    expect(html).toContain('空对话')
    expect(html).toContain('data-testid="chat-starter"')
    expect(html.match(/data-testid="starter-example"/g)?.length).toBe(3)
    expect(html).not.toContain('从一个目标开始')
  })
})
