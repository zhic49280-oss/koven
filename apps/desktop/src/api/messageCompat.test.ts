/**
 * 读边界兼容层：board_messages 行 → ChatTurn（P4-04b）。
 *
 * 这个映射决定中栏是否渲染内容；错一个字段就是整屏空白，所以单测要钉住。
 */

import { describe, expect, it } from 'vitest'
import { toChatTurn, toChatTurns } from './messageCompat'

describe('toChatTurn', () => {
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
