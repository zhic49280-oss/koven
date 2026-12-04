/**
 * 草稿按会话隔离（P4）：这三个函数就是 App 维护 `Record<sessionId, string>` 用的，
 * 所以「A 输入 → 切 B 为空 → 切回 A 还在」在这里是真实行为的断言。
 */

import { describe, expect, it } from 'vitest'
import { NEW_SESSION_KEY, draftKey, draftOf, setDraft } from './drafts'
import type { DraftMap } from './drafts'

describe('draftKey', () => {
  it('有会话用会话 id，没有会话落固定键', () => {
    expect(draftKey('sess-a')).toBe('sess-a')
    expect(draftKey(null)).toBe(NEW_SESSION_KEY)
  })
})

describe('setDraft / draftOf', () => {
  it('A 输入半句 → 切到 B 为空 → 切回 A 半句还在', () => {
    let drafts: DraftMap = {}
    drafts = setDraft(drafts, 'sess-a', '帮我改一下登录')
    expect(draftOf(drafts, 'sess-b')).toBe('')
    drafts = setDraft(drafts, 'sess-b', '另一条会话的草稿')
    expect(draftOf(drafts, 'sess-a')).toBe('帮我改一下登录')
    expect(draftOf(drafts, 'sess-b')).toBe('另一条会话的草稿')
  })

  it('新会话键与真实会话互不影响', () => {
    const drafts = setDraft({}, null, '还没选会话')
    expect(draftOf(drafts, null)).toBe('还没选会话')
    expect(draftOf(drafts, 'sess-a')).toBe('')
  })

  it('写空串等于删除该键，值没变时返回原对象', () => {
    const filled = setDraft({}, 'sess-a', 'hi')
    expect(Object.keys(filled)).toEqual(['sess-a'])
    const cleared = setDraft(filled, 'sess-a', '')
    expect(cleared).toEqual({})
    expect(draftOf(cleared, 'sess-a')).toBe('')
    expect(setDraft(filled, 'sess-a', 'hi')).toBe(filled)
    expect(setDraft(cleared, 'sess-a', '')).toBe(cleared)
  })
})
