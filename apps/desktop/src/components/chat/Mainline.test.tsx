/**
 * Mainline (W1 chat rewrite): thread aggregation, floating questions, trace
 * rows, closure card and empty state.
 *
 * Rendering assertions use the real zh-CN locale values (no hardcoded copies)
 * and only observable markup.
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import { zhCN } from '@/i18n/locales/zh-CN'
import type { BoardMessage, ChatTurn } from '@/types/swarm'
import type { SnapshotRun } from '@/api/client'
import Mainline, {
  DecisionCard,
  ThreadCard,
  groupThreads,
  pendingQuestions,
  traceOf,
} from './Mainline'
import ClosureCard from './ClosureCard'

function turn(overrides: Partial<ChatTurn> = {}): ChatTurn {
  return {
    id: 't1',
    session_id: 's1',
    seq: 1,
    role: 'architect',
    content: '正文',
    created_at: 1_700_000_000,
    ...overrides,
  }
}

function boardRow(overrides: Partial<BoardMessage> = {}): BoardMessage {
  return {
    seq: 1,
    session_id: 's1',
    card_id: 'c1',
    thread_id: 'th1',
    author: 'architect',
    kind: 'handoff',
    body: '交给后端补唯一索引',
    created_at: 1_700_000_000,
    ...overrides,
  }
}

function run(overrides: Partial<SnapshotRun> = {}): SnapshotRun {
  return {
    id: 'r1',
    project_id: 'p1',
    session_id: 's1',
    title: 'run',
    goal: 'goal',
    phase: 'completed',
    created_at: 1_700_000_000,
    updated_at: 1_700_000_100,
    summary: '并发写已修，测试通过',
    files: ['src/session.ts'],
    waves: [],
    ...overrides,
  }
}

describe('groupThreads', () => {
  it('按 thread_id 聚合，缺 thread_id 时回退 card_id，跳过错行', () => {
    const threads = groupThreads([
      boardRow({ seq: 1, thread_id: 'th1', body: '索引建在 (session_id, created_at)' }),
      boardRow({ seq: 2, thread_id: 'th1', body: '已改 session.ts 的 upsert' }),
      boardRow({ seq: 3, thread_id: '', card_id: 'c-loan', body: '另一个线程' }),
      boardRow({ seq: 4, thread_id: '', card_id: '', body: '没有 id 的行' }),
    ])
    expect(threads).toHaveLength(2)
    const main = threads.find((thread) => thread.id === 'th1')
    expect(main?.hops.map((hop) => hop.seq)).toEqual([1, 2])
    expect(main?.title).toBe('索引建在 (session_id, created_at)')
    expect(threads.some((thread) => thread.id === 'c-loan')).toBe(true)
    expect(threads.some((thread) => thread.title === '没有 id 的行')).toBe(false)
  })

  it('同一线程里 question 后面没有 answer 才算未决；有 answer 就收口', () => {
    const open = groupThreads([
      boardRow({ seq: 1, kind: 'question', body: '旧 token 需要迁移吗？' }),
    ])
    expect(open[0]?.status).toBe('waiting')
    expect(pendingQuestions(open)).toHaveLength(1)

    const answered = groupThreads([
      boardRow({ seq: 1, kind: 'question', body: '旧 token 需要迁移吗？' }),
      boardRow({ seq: 2, kind: 'answer', body: '先清洗再建索引' }),
    ])
    expect(answered[0]?.status).toBe('done')
    expect(pendingQuestions(answered)).toHaveLength(0)
  })

  it('最后一跳是 block 且没有未决提问时显示阻塞', () => {
    const threads = groupThreads([
      boardRow({ seq: 1, kind: 'progress', body: '改了一半' }),
      boardRow({ seq: 2, kind: 'block', body: '迁移窗口等确认' }),
    ])
    expect(threads[0]?.status).toBe('blocked')
  })
})

describe('ThreadCard', () => {
  it('默认只显示最后 3 跳，并给出「展开全部 N 条」与证据合计', () => {
    const thread = groupThreads([
      boardRow({ seq: 1, body: '第 1 跳', meta_json: { title: '会话表唯一索引' } }),
      boardRow({ seq: 2, body: '第 2 跳' }),
      boardRow({ seq: 3, body: '第 3 跳' }),
      boardRow({ seq: 4, body: '第 4 跳', evidence_refs_json: ['ev-1', 'ev-2'] }),
      boardRow({ seq: 5, body: '第 5 跳', evidence_refs_json: ['ev-3'] }),
    ])[0]
    if (thread === undefined) {
      throw new Error('thread missing')
    }
    const html = renderMarkup(<ThreadCard thread={thread} onOpenBoard={() => undefined} />)
    expect(html).toContain('data-testid="thread-card"')
    expect(html).toContain(zhCN['chat.mainline.threadTag'])
    expect(html).toContain(zhCN['chat.mainline.threadMore'].replace('{n}', '2'))
    expect(html).not.toContain('第 1 跳')
    expect(html).toContain('第 3 跳')
    expect(html).toContain('第 5 跳')
    expect(html).toContain(zhCN['chat.mainline.evidenceCount'].replace('{n}', '3'))
    expect(html).toContain('data-testid="thread-open-board"')
    expect(html).toContain(zhCN['chat.mainline.openInBoard'])
  })

  it('≤3 跳时不渲染展开按钮', () => {
    const thread = groupThreads([boardRow({ seq: 1 }), boardRow({ seq: 2 })])[0]
    if (thread === undefined) {
      throw new Error('thread missing')
    }
    const html = renderMarkup(<ThreadCard thread={thread} />)
    expect(html).not.toContain('data-testid="thread-toggle"')
    expect(html).not.toContain('data-testid="thread-open-board"')
  })
})

describe('DecisionCard（主线浮动提问）', () => {
  const question: BoardMessage = boardRow({
    seq: 9,
    kind: 'question',
    body: '旧数据需要迁移吗？',
    meta_json: { options: ['先清洗再建索引', '只处理新写入', '交给队长决定', '第四个不应出现'] },
  })

  it('用 meta options 渲染最多 3 个按钮 + 自由输入，不自己发请求', () => {
    const html = renderMarkup(<DecisionCard question={question} onAnswer={() => undefined} />)
    expect(html).toContain('data-testid="decision-card"')
    expect(html).toContain(zhCN['chat.mainline.needsYou'])
    expect(html).toContain('旧数据需要迁移吗？')
    expect(html).toContain('data-testid="decision-free-input"')
    const buttons = html.match(/data-testid="decision-choice"/g) ?? []
    expect(buttons).toHaveLength(3)
    expect(html).not.toContain('第四个不应出现')
  })

  it('没有 options 时给一个主按钮 + 自由输入', () => {
    const noOptions = boardRow({ seq: 3, kind: 'question', body: '要现在合并吗？' })
    const html = renderMarkup(<DecisionCard question={noOptions} onAnswer={() => undefined} />)
    expect(html).toContain('data-testid="decision-answer"')
    expect(html).toContain(zhCN['chat.mainline.answer'])
    expect(html).toContain('data-testid="decision-submit"')
  })

  it('没有 onAnswer 时不渲染操作区（不伪装可提交）', () => {
    const html = renderMarkup(<DecisionCard question={question} />)
    expect(html).toContain('data-testid="decision-card"')
    expect(html).not.toContain('data-testid="decision-free-input"')
    expect(html).not.toContain('data-testid="decision-choice"')
  })
})

describe('Mainline', () => {
  it('空态：默认给标题 + 示例，调用方空态只补示例', () => {
    const html = renderMarkup(
      <Mainline sessionId="s1" messages={[]} board={[]} runs={[]} rejections={[]} mode="solo" />
    )
    expect(html).toContain('data-testid="chat-starter"')
    expect(html).toContain(zhCN['chat.empty.title'])
    expect(html.match(/data-testid="starter-example"/g)).toHaveLength(3)

    const withEmpty = renderMarkup(
      <Mainline
        sessionId="s1"
        messages={[]}
        board={[]}
        runs={[]}
        rejections={[]}
        mode="solo"
        empty={<span>自定义空态</span>}
      />
    )
    expect(withEmpty).toContain('自定义空态')
    expect(withEmpty).not.toContain(zhCN['chat.empty.title'])
  })

  it('消息按工作日志渲染：角色标签 + 时间 + 正文，不出现左右气泡标记', () => {
    const html = renderMarkup(
      <Mainline
        sessionId="s1"
        messages={[
          turn({ id: 'u1', seq: 1, role: 'user', content: '先修并发写' }),
          turn({ id: 'a1', seq: 2, role: 'architect', content: '范围收窄到 3 个文件。' }),
        ]}
        board={[boardRow()]}
        runs={[]}
        rejections={[]}
        mode="studio"
      />
    )
    expect(html).toContain('data-testid="message-row"')
    expect(html).toContain('data-testid="message-time"')
    expect(html).toContain(zhCN['roles.you'])
    expect(html).toContain(zhCN['roles.architect'])
    expect(html).toContain(zhCN['chat.mainline.identity.captain'])
    expect(html).toContain('范围收窄到 3 个文件。')
  })

  it('未知 role 不渲染标签（不冒充架构师）', () => {
    const html = renderMarkup(
      <Mainline
        sessionId="s1"
        messages={[turn({ role: '', content: '纯文本' })]}
        board={[]}
        runs={[]}
        rejections={[]}
        mode="solo"
      />
    )
    expect(html).toContain('data-testid="message-row"')
    expect(html).not.toContain('data-testid="message-role-label"')
  })

  it('有工具调用的轮次出现一条轨迹统计；没有调用就没有', () => {
    const withTools = renderMarkup(
      <Mainline
        sessionId="s1"
        messages={[
          turn({
            tool_calls_json: [
              { id: 'c1', name: 'read_file', args: { path: 'a.ts' } },
              { id: 'c2', name: 'write_file', args: { path: 'b.ts' } },
            ],
          }),
        ]}
        board={[]}
        runs={[]}
        rejections={[]}
        mode="solo"
      />
    )
    expect(withTools).toContain('data-testid="trace-line"')
    expect(withTools).toContain(zhCN['chat.mainline.traceCalls'].replace('{n}', '2'))
    expect(withTools).toContain(zhCN['chat.mainline.traceFiles'].replace('{n}', '2'))

    const withoutTools = renderMarkup(
      <Mainline
        sessionId="s1"
        messages={[turn({ content: '纯对话' })]}
        board={[]}
        runs={[]}
        rejections={[]}
        mode="solo"
      />
    )
    expect(withoutTools).not.toContain('data-testid="trace-line"')
  })

  it('traceOf 从 segments_json 读工具调用（无 tool_calls_json 时）', () => {
    const trace = traceOf(
      turn({
        segments_json: [
          { kind: 'text', text: '先读' },
          { kind: 'tool', name: 'read_file', call_id: 'call_1' },
          { kind: 'tool', name: 'search_code', call_id: 'call_2' },
        ],
      })
    )
    expect(trace?.calls).toBe(2)
    expect(trace?.summary.groups.map((group) => group.group)).toEqual(['read', 'search'])
  })

  it('未决 question 浮到主线；有 answer 的线程不再浮', () => {
    const open = renderMarkup(
      <Mainline
        sessionId="s1"
        messages={[turn()]}
        board={[boardRow({ kind: 'question', body: '要迁移旧数据吗？' })]}
        runs={[]}
        rejections={[]}
        mode="studio"
        onAnswer={() => undefined}
      />
    )
    expect(open).toContain('data-testid="decision-card"')
    expect(open).toContain('要迁移旧数据吗？')

    const answered = renderMarkup(
      <Mainline
        sessionId="s1"
        messages={[turn()]}
        board={[
          boardRow({ seq: 1, kind: 'question', body: '要迁移旧数据吗？' }),
          boardRow({ seq: 2, kind: 'answer', body: '先清洗' }),
        ]}
        runs={[]}
        rejections={[]}
        mode="studio"
        onAnswer={() => undefined}
      />
    )
    expect(answered).not.toContain('data-testid="decision-card"')
  })

  it('收口卡只在终态 run 上出现，running 不占位', () => {
    const done = renderMarkup(
      <Mainline
        sessionId="s1"
        messages={[turn({ run_id: 'r1' })]}
        board={[]}
        runs={[run()]}
        rejections={[]}
        mode="solo"
      />
    )
    expect(done).toContain('data-testid="run-summary"')
    expect(done).toContain('并发写已修，测试通过')
    expect(done).toContain(zhCN['chat.runSummary.fileCount'].replace('{count}', '1'))

    const running = renderMarkup(
      <Mainline
        sessionId="s1"
        messages={[turn()]}
        board={[]}
        runs={[run({ phase: 'running' })]}
        rejections={[]}
        mode="solo"
      />
    )
    expect(running).not.toContain('data-testid="run-summary"')
  })

  it('收口卡带未决计数', () => {
    const html = renderMarkup(<ClosureCard run={run()} openQuestions={2} />)
    expect(html).toContain('data-testid="closure-open-questions"')
    expect(html).toContain(zhCN['chat.mainline.closure.open'].replace('{n}', '2'))
  })

  it('markdown 先转义：正文里的 img onerror 不会变成可执行标签', () => {
    const html = renderMarkup(
      <Mainline
        sessionId="s1"
        messages={[turn({ content: '<img src=x onerror=alert(1)>' })]}
        board={[]}
        runs={[]}
        rejections={[]}
        mode="solo"
      />
    )
    expect(html).not.toContain('<img')
    expect(html).toContain('&lt;img')
  })

  it('长正文默认折叠并给出展开按钮', () => {
    const html = renderMarkup(
      <Mainline
        sessionId="s1"
        messages={[turn({ content: Array.from({ length: 9 }, (_item, index) => `第 ${String(index)} 行`).join('\n') })]}
        board={[]}
        runs={[]}
        rejections={[]}
        mode="solo"
      />
    )
    expect(html).toContain('data-testid="message-toggle"')
    expect(html).toContain(zhCN['chat.msg.expand'])
  })
})
