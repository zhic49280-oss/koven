/**
 * B-B3 契约测试：`fetchSessionSnapshot` 直接透传后端 `snapshot.messages`，
 * 不再经过 `messageCompat` 的 author→role / body→content 改名层。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchSessionSnapshot, resetRuntimeCache } from './client'

/** 后端 `SnapshotMessageOut` 真实形状：id/role/content/created_at 必备 + 渲染载荷。 */
const BACKEND_MESSAGE = {
  id: 'turn-abc',
  role: 'assistant',
  content: '已经改完快照契约。',
  created_at: 1_700_000_002.5,
  session_id: 's1',
  run_id: 'r1',
  seq: 2,
  attachments_json: [],
  tool_calls_json: [{ name: 'edit_file', status: 'completed' }],
  segments_json: [{ kind: 'text', text: '已经改完快照契约。' }],
  token_count: 12,
  is_compacted: 0,
  compacted_group_id: '',
}

const BACKEND_SNAPSHOT = {
  project: { id: 'p1' },
  session: { id: 's1' },
  runs: [],
  messages: [BACKEND_MESSAGE],
  board: [
    { seq: 1, session_id: 's1', author: 'architect', body: '协作板消息', kind: 'progress' },
  ],
  since_seq: 0,
  snapshot_seq: 1,
  turns: [],
  anchors: { fresh: 0, stale: 0, missing: 0, unknown: 0, items: [] },
  memory: {},
}

function stubResponse(payload: unknown): void {
  const fetchMock = vi.fn(
    async () =>
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
  )
  vi.stubGlobal('fetch', fetchMock)
}

beforeEach(() => {
  resetRuntimeCache()
  vi.stubGlobal('window', {
    ds: {
      getRuntime: async () => ({ baseUrl: 'http://127.0.0.1:51234', token: 'test-token' }),
    },
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('fetchSessionSnapshot（snapshot.messages 后端契约）', () => {
  it('messages 原样返回：id/role/content/created_at 不被改名', async () => {
    stubResponse(BACKEND_SNAPSHOT)
    const snapshot = await fetchSessionSnapshot('s1')
    expect(snapshot.messages).toHaveLength(1)
    expect(snapshot.messages[0]).toEqual(BACKEND_MESSAGE)
    expect('author' in snapshot.messages[0]).toBe(false)
    expect('body' in snapshot.messages[0]).toBe(false)
  })

  it('board 与 messages 分开透传，不互相污染', async () => {
    stubResponse(BACKEND_SNAPSHOT)
    const snapshot = await fetchSessionSnapshot('s1')
    expect(snapshot.board).toEqual(BACKEND_SNAPSHOT.board)
    expect(snapshot.messages[0].content).toBe('已经改完快照契约。')
  })

  it('旧后端缺 board/messages 时兜底空数组，不崩', async () => {
    stubResponse({ ...BACKEND_SNAPSHOT, messages: undefined, board: undefined })
    const snapshot = await fetchSessionSnapshot('s1')
    expect(snapshot.messages).toEqual([])
    expect(snapshot.board).toEqual([])
  })
})
