/**
 * 读边界兼容层单测：
 * - `toChatTurnFromTurn`：chat_turns 全文（中栏对话流）字段不能错，否则整屏空白；
 * - `toChatTurn`：旧 board_messages 映射（协作板展示）保留，防止回归。
 */

import { describe, expect, it } from 'vitest'
import { toChatTurn, toChatTurnFromTurn, toChatTurns, toChatTurnsFromTurns } from './messageCompat'

describe('toChatTurnFromTurn（chat_turns 全文）', () => {
  it('保留 role/content 与 *_json 字段，不经过 board 改名', () => {
    const turn = toChatTurnFromTurn({
      id: 'turn-abc',
      session_id: 's1',
      run_id: 'r1',
      seq: 3,
      role: 'user',
      content: '把快照切到 chat_turns',
      attachments_json: [{ path: 'a.ts' }],
      tool_calls_json: [{ name: 'read_file' }],
      token_count: 42,
      is_compacted: 0,
      compacted_group_id: '',
      created_at: 1_700_000_002.5,
    })
    expect(turn).toEqual({
      id: 'turn-abc',
      session_id: 's1',
      run_id: 'r1',
      seq: 3,
      role: 'user',
      content: '把快照切到 chat_turns',
      attachments_json: [{ path: 'a.ts' }],
      tool_calls_json: [{ name: 'read_file' }],
      token_count: 42,
      is_compacted: 0,
      created_at: 1_700_000_002.5,
    })
  })

  it('透传压缩组与可选摘要；空摘要不产生字段', () => {
    const compacted = toChatTurnFromTurn({
      id: 'c1',
      seq: 1,
      role: 'user',
      content: '旧轮',
      is_compacted: 1,
      compacted_group_id: 'cmp-3',
      compacted_summary: '## 决定',
    })
    expect(compacted.is_compacted).toBe(1)
    expect(compacted.compacted_group_id).toBe('cmp-3')
    expect(compacted.compacted_summary).toBe('## 决定')

    const plain = toChatTurnFromTurn({
      id: 'c2',
      seq: 2,
      role: 'user',
      content: '新轮',
      is_compacted: 0,
      compacted_group_id: '',
      compacted_summary: '',
    })
    expect(plain.compacted_summary).toBeUndefined()
  })

  it('兼容 DB 层 attachments/tool_calls 别名与 JSON 字符串', () => {
    const turn = toChatTurnFromTurn({
      id: 'turn-1',
      seq: 1,
      role: 'assistant',
      content: '结果',
      attachments: [{ name: 'x' }],
      tool_calls: '[{"name":"run_command"}]',
      created_at: 1,
    })
    expect(turn.attachments_json).toEqual([{ name: 'x' }])
    expect(turn.tool_calls_json).toEqual([{ name: 'run_command' }])
  })

  it('保留 segments_json（数组或字符串），空串不产生字段以触发旧渲染', () => {
    const segments = [
      { kind: 'text', text: '先读。' },
      { kind: 'tool', name: 'read_file', call_id: 'call_1' },
    ]
    const asArray = toChatTurnFromTurn({ seq: 1, content: '先读。', segments_json: segments })
    expect(asArray.segments_json).toEqual(segments)

    const asString = toChatTurnFromTurn({
      seq: 2,
      content: '先读。',
      segments: JSON.stringify(segments),
    })
    expect(asString.segments_json).toBe(JSON.stringify(segments))

    const legacy = toChatTurnFromTurn({ seq: 3, content: '旧行', segments_json: '' })
    expect(legacy.segments_json).toBeUndefined()
  })

  it('缺字段不崩：id 回落到 seq，role 回落 system，可选字段不伪造', () => {
    const turn = toChatTurnFromTurn({ seq: 5, content: '只有正文' })
    expect(turn.id).toBe('turn-5')
    expect(turn.role).toBe('system')
    expect(turn.content).toBe('只有正文')
    expect(turn.created_at).toBe(0)
    expect(turn.run_id).toBeUndefined()
    expect(turn.token_count).toBeUndefined()
  })

  it('toChatTurnsFromTurns 过滤非对象并保留 seq 升序', () => {
    const list = toChatTurnsFromTurns([
      { seq: 1, role: 'user', content: 'a' },
      null,
      'x',
      { seq: 2, role: 'assistant', content: 'b' },
    ])
    expect(list.map((item) => item.content)).toEqual(['a', 'b'])
    expect(toChatTurnsFromTurns(undefined)).toEqual([])
  })
})

describe('toChatTurn（旧 board 映射，保留）', () => {
  it('board 行：author→role、body→content、meta.tool_calls→tool_calls_json', () => {
    const turn = toChatTurn({
      seq: 7,
      session_id: 's1',
      author: 'verifier',
      body: '证据缺失，退回补测',
      created_at: 1_700_000_000,
      kind: 'review_result',
      meta: { tool_calls: [{ name: 'run_command' }] },
    })
    expect(turn.role).toBe('verifier')
    expect(turn.content).toBe('证据缺失，退回补测')
    expect(turn.seq).toBe(7)
    expect(turn.id).toBe('msg-7')
    expect(turn.tool_calls_json).toEqual([{ name: 'run_command' }])
  })

  it('已是 ChatTurn 形状的行原样透传（content/role 优先）', () => {
    const turn = toChatTurn({
      id: 't9',
      session_id: 's1',
      seq: 9,
      role: 'architect',
      content: '已锁定契约',
      created_at: 1_700_000_001,
    })
    expect(turn).toEqual({
      id: 't9',
      session_id: 's1',
      seq: 9,
      role: 'architect',
      content: '已锁定契约',
      attachments_json: undefined,
      tool_calls_json: undefined,
      created_at: 1_700_000_001,
    })
  })

  it('缺 meta / 缺 author 时不崩：role 回落 system，工具字段 undefined', () => {
    const turn = toChatTurn({ seq: 1, body: '无作者' })
    expect(turn.role).toBe('system')
    expect(turn.tool_calls_json).toBeUndefined()
    expect(turn.created_at).toBe(0)
  })

  it('toChatTurns 过滤非对象并保留顺序', () => {
    const list = toChatTurns([{ seq: 1, body: 'a' }, null, 'x', { seq: 2, body: 'b' }])
    expect(list.map((item) => item.content)).toEqual(['a', 'b'])
    expect(toChatTurns(undefined)).toEqual([])
  })
})
