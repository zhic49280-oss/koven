/**
 * Pure chat turn model: failure detection, retry source, ordered segments,
 * compaction dividers, timestamps, decision parsing.
 *
 * These helpers used to live in the retired transcript feed; the work-log rewrite
 * moved them to `turnModel.ts` unchanged (same behaviour, same tests).
 */

import { describe, expect, it, vi } from 'vitest'
import type { ChatTurn } from '@/types/swarm'
import {
  buildTurnBlocks,
  compactionDividerMap,
  decisionPromptOf,
  messageTimestampLabel,
  parseTurnSegments,
  retrySourceFor,
  retryTurnFor,
  summarizeToolCalls,
  turnFailureOf,
} from './turnModel'
import type { RetrySend } from './turnModel'
import type { TurnBody } from '@/api/chat'

function turn(overrides: Partial<ChatTurn> = {}): ChatTurn {
  return {
    id: 't1',
    session_id: 's1',
    seq: 1,
    role: 'architect',
    content: '',
    created_at: 1_700_000_000,
    ...overrides,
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

describe('retrySourceFor / retryTurnFor', () => {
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

  it('用原 user 内容向同一会话发一次请求，然后刷新快照', async () => {
    const source = turn({
      id: 'u2',
      role: 'user',
      content: '帮我改登录',
      attachments_json: [{ id: 'att-1', mime: 'image/png', size: 4 }],
    })
    const send: RetrySend = vi.fn(async (_sessionId: string, _body: TurnBody) => ({ ok: true }))
    const reload = vi.fn(async (_sessionId: string) => undefined)
    await retryTurnFor(source, { send, reload })

    expect(send).toHaveBeenCalledTimes(1)
    expect(send).toHaveBeenCalledWith('s1', {
      content: '帮我改登录',
      attachments: [{ id: 'att-1', mime: 'image/png' }],
    })
    expect(reload).toHaveBeenCalledWith('s1')
  })

  it('没有会话 id 时不发请求', async () => {
    const send: RetrySend = vi.fn(async () => ({ ok: true }))
    const reload = vi.fn(async (_sessionId: string) => undefined)
    await expect(
      retryTurnFor(turn({ role: 'user', content: 'x', session_id: '' }), { send, reload })
    ).rejects.toThrow('retry needs a session id')
    expect(send).not.toHaveBeenCalled()
  })
})

describe('buildTurnBlocks / segments_json', () => {
  it('新格式多段：正文与工具组按片段顺序交错', () => {
    const blocks = buildTurnBlocks(
      turn({
        content: '先读文件。再跑测试。',
        segments_json: [
          { kind: 'text', text: '先读文件。' },
          { kind: 'tool', name: 'read_file', call_id: 'call_1' },
          { kind: 'text', text: '再跑测试。' },
        ],
        tool_calls_json: [{ id: 'call_1', name: 'read_file', status: 'completed', args: { path: 'a.ts' } }],
      })
    )
    expect(blocks.map((block) => block.kind)).toEqual(['text', 'tools', 'text'])
    const tools = blocks.find((block) => block.kind === 'tools')
    expect(tools?.kind === 'tools' ? tools.tools[0]?.status : null).toBe('completed')
  })

  it('旧格式（segments 缺失或空串）回退：正文整块在前，工具一组在后', () => {
    const blocks = buildTurnBlocks(
      turn({
        content: '正文',
        segments_json: '',
        tool_calls_json: [{ id: 'c1', name: 'read_file' }],
      })
    )
    expect(blocks.map((block) => block.kind)).toEqual(['text', 'tools'])
  })

  it('连续工具段之间夹空文本时不拆成两组', () => {
    const segments = parseTurnSegments([
      { kind: 'tool', name: 'read_file', call_id: 'a' },
      { kind: 'text', text: '   ' },
      { kind: 'tool', name: 'read_file', call_id: 'b' },
    ])
    const blocks = buildTurnBlocks(turn({ segments_json: segments, content: '' }))
    expect(blocks).toHaveLength(1)
    expect(blocks[0]?.kind).toBe('tools')
  })

  it('坏 JSON 的 segments 返回空数组（调用方回退旧布局）', () => {
    expect(parseTurnSegments('{not json')).toEqual([])
  })

  it('summarizeToolCalls 兼容 name/tool_name 与缺 id 的行', () => {
    const calls = summarizeToolCalls([
      { tool_name: 'read_file', status: 'running' },
      { name: 'write_file' },
    ])
    expect(calls.map((call) => call.name)).toEqual(['read_file', 'write_file'])
    expect(calls[0]?.status).toBe('running')
    expect(calls[1]?.status).toBe('done')
    expect(calls[1]?.key).toBe('tool-1')
  })
})

describe('compactionDividerMap', () => {
  function compactedTurn(id: string, seq: number, group: string, summary = ''): ChatTurn {
    return turn({ id, seq, is_compacted: 1, compacted_group_id: group, compacted_summary: summary })
  }

  it('同一组只在首个压缩轮出现一次，N = 真实轮数', () => {
    const messages = [
      compactedTurn('t1', 1, 'g1'),
      compactedTurn('t2', 2, 'g1'),
      compactedTurn('t3', 3, 'g1'),
      turn({ id: 't4', seq: 4, content: '正常' }),
    ]
    const dividers = compactionDividerMap(messages)
    expect(dividers.size).toBe(1)
    expect(dividers.get('t1')?.count).toBe(3)
    expect(dividers.has('t2')).toBe(false)
  })

  it('未压缩会话不出现分隔行', () => {
    expect(compactionDividerMap([turn({ id: 't1' })]).size).toBe(0)
  })
})

describe('messageTimestampLabel', () => {
  const now = new Date(2026, 11, 6, 15, 0, 0).getTime()

  it('1 小时内相对、当天时刻、昨天、更早日期', () => {
    const recent = messageTimestampLabel(now / 1000 - 60 * 8, now)
    const today = messageTimestampLabel(new Date(2026, 11, 6, 9, 58).getTime() / 1000, now)
    const yesterday = messageTimestampLabel(new Date(2026, 11, 5, 14, 32).getTime() / 1000, now)
    const older = messageTimestampLabel(new Date(2026, 11, 1, 14, 32).getTime() / 1000, now)
    expect(recent.key).toBe('time.minutesAgo')
    expect(today).toEqual({ key: 'chat.time.clock', vars: { time: '09:58' } })
    expect(yesterday).toEqual({ key: 'chat.time.yesterday', vars: { time: '14:32' } })
    expect(older).toEqual({ key: 'chat.time.date', vars: { date: '12-01', time: '14:32' } })
  })
})

describe('decisionPromptOf', () => {
  it('普通 turn 不带 kind 时不渲染决策卡（不造假数据）', () => {
    expect(decisionPromptOf(turn({ content: '要现在合并吗？' }))).toBeNull()
  })

  it('显式 kind=decision + options 才返回标题与选项', () => {
    const decision = decisionPromptOf(
      turn({
        content: '要现在合并吗？',
        kind: 'decision',
        options: ['合并', '先等验收'],
      } as Partial<ChatTurn>)
    )
    expect(decision?.choices.map((choice) => choice.label)).toEqual(['合并', '先等验收'])
  })
})
