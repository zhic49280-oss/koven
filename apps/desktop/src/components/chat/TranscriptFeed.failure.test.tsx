/**
 * Failed rounds: one visible error line + retry.
 *
 * Snapshot contract: a turn is failed when it carries `status: error/failed/
 * blocked` (or a non-empty `error_code`); today's backend writes the readable
 * reason into assistant `content`, so those exact markers are the fallback.
 * Missing fields mean success — normal messages keep zero extra controls.
 */

import { describe, expect, it, vi } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { ChatTurn } from '@/types/swarm'
import TranscriptFeed, {
  retrySourceFor,
  retryTurnFor,
  turnFailureOf,
} from './TranscriptFeed'
import type { RetrySend } from './TranscriptFeed'
import type { TurnBody } from './chatApi'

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

function renderFeed(messages: ChatTurn[], onRetry?: (source: ChatTurn) => Promise<void>): string {
  return renderMarkup(<TranscriptFeed messages={messages} waves={[]} onRetry={onRetry} />)
}

function deps(): { send: RetrySend; reload: (sessionId: string) => Promise<void> } {
  return {
    send: vi.fn(async (_sessionId: string, _body: TurnBody) => ({ ok: true })),
    reload: vi.fn(async (_sessionId: string) => undefined),
  }
}

describe('turnFailureOf', () => {
  it('结构化 status=error + error_code 优先，错误码映射成人话', () => {
    const failed = turn({ role: 'assistant', status: 'error', error_code: 'AUTH_FAILED' } as Partial<ChatTurn>)
    expect(turnFailureOf(failed)).toEqual({ code: 'AUTH_FAILED', reasonKey: 'chat.fail.auth' })
  })

  it('status=blocked 且没有 code 时按 blocked 文案，不伪造代码', () => {
    const failed = turn({ role: 'assistant', status: 'blocked' } as Partial<ChatTurn>)
    expect(turnFailureOf(failed)).toEqual({ code: '', reasonKey: 'chat.fail.blocked' })
  })

  it('超窗句落进 assistant 正文时识别为 CONTEXT_WINDOW_EXCEEDED', () => {
    const failed = turn({
      role: 'assistant',
      content:
        '我先读一下。\n\n上下文过长：本轮内容超出模型上下文窗口，已丢弃最旧的对话轮次并重试一次，仍然超窗。',
    })
    expect(turnFailureOf(failed)).toEqual({
      code: 'CONTEXT_WINDOW_EXCEEDED',
      reasonKey: 'chat.fail.contextWindow',
    })
  })

  it('后端 [blocked: CODE] 与空答复占位都能识别', () => {
    expect(turnFailureOf(turn({ content: '[blocked: GATE_BLOCKED] 本轮未落结论。' }))).toEqual({
      code: 'GATE_BLOCKED',
      reasonKey: 'chat.fail.blocked',
    })
    expect(turnFailureOf(turn({ content: '[error] 本轮没有生成正文。' }))).toEqual({
      code: '',
      reasonKey: 'chat.fail.noReply',
    })
    expect(turnFailureOf(turn({ content: '[max_turns] 本轮没有生成正文。' }))).toEqual({
      code: 'MAX_TURNS',
      reasonKey: 'chat.fail.maxTurns',
    })
  })

  it('缺字段的普通消息与 user 正文里的同样字样都不算失败', () => {
    expect(turnFailureOf(turn({ content: '正常回答。' }))).toBeNull()
    expect(turnFailureOf(turn({ role: 'user', content: '[error] 本轮没有生成正文。' }))).toBeNull()
  })
})

describe('失败轮次渲染', () => {
  it('失败轮次下渲染错误条 + 重试按钮（不碰成功消息）', () => {
    const html = renderFeed([
      turn({ id: 'u1', seq: 1, role: 'user', content: '帮我改登录' }),
      turn({
        id: 'a1',
        seq: 2,
        role: 'architect',
        content: '上下文过长：本轮内容超出模型上下文窗口，已重试一次仍然超窗。',
      }),
    ])
    expect(html).toContain('data-testid="turn-failure"')
    expect(html).toContain('data-error-code="CONTEXT_WINDOW_EXCEEDED"')
    expect(html).toContain('data-testid="turn-failure-reason"')
    expect(html).toContain('上下文太长，这一轮没能完成')
    expect(html).toContain('data-testid="turn-retry"')
    expect(html).toContain('重试')
  })

  it('成功消息不渲染错误条或重试按钮', () => {
    const html = renderFeed([
      turn({ id: 'u1', seq: 1, role: 'user', content: '你好' }),
      turn({ id: 'a1', seq: 2, role: 'architect', content: '你好，有什么可以帮你？' }),
    ])
    expect(html).not.toContain('data-testid="turn-failure"')
    expect(html).not.toContain('data-testid="turn-retry"')
  })

  it('旧数据缺状态字段时按成功处理', () => {
    const html = renderFeed([turn({ id: 'a1', role: 'architect', content: '纯文本回答' })])
    expect(html).not.toContain('data-testid="turn-failure"')
  })
})

describe('retrySourceFor', () => {
  it('失败的是 assistant 时回退到最近一条 user 正文', () => {
    const messages = [
      turn({ id: 'u1', role: 'user', content: '旧问题' }),
      turn({ id: 'a1', role: 'architect', content: '旧回答' }),
      turn({ id: 'u2', role: 'user', content: '新问题' }),
      turn({ id: 'a2', role: 'architect', content: '[error] 本轮没有生成正文。' }),
    ]
    expect(retrySourceFor(messages, 3)?.id).toBe('u2')
    expect(retrySourceFor(messages, 0)?.id).toBe('u1')
  })
})

describe('retryTurnFor', () => {
  it('用原 user 内容向同一会话发一次请求，然后刷新快照', async () => {
    const source = turn({
      id: 'u2',
      role: 'user',
      content: '帮我改登录',
      attachments_json: [{ id: 'att-1', mime: 'image/png', size: 4 }],
    })
    const { send, reload } = deps()
    await retryTurnFor(source, { send, reload })

    expect(send).toHaveBeenCalledTimes(1)
    expect(send).toHaveBeenCalledWith('s1', {
      content: '帮我改登录',
      attachments: [{ id: 'att-1', mime: 'image/png' }],
    })
    expect(reload).toHaveBeenCalledTimes(1)
    expect(reload).toHaveBeenCalledWith('s1')
  })

  it('没有会话 id 时不发请求', async () => {
    const { send, reload } = deps()
    await expect(
      retryTurnFor(turn({ role: 'user', content: 'x', session_id: '' }), { send, reload })
    ).rejects.toThrow('retry needs a session id')
    expect(send).not.toHaveBeenCalled()
  })
})
