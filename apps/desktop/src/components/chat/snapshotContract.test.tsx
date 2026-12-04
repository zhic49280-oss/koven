/**
 * B-B3 渲染回归：后端 `SnapshotMessageOut` 契约（chat_turns 全文）直接进中栏，
 * 不经过前端改名层也能渲染出正文、工具组与有序片段。
 *
 * 这里刻意只构造后端真实会返回的字段（见 `api/sessions.py: SnapshotMessageOut`），
 * 不参入 `author` / `body` 等 board 形状。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { ChatTurn } from '@/types/swarm'
import TranscriptFeed from './TranscriptFeed'

/** 后端快照里的一条 chat_turn（字段与 SnapshotMessageOut 一致）。 */
function backendMessage(overrides: Partial<ChatTurn> = {}): ChatTurn {
  return {
    id: 'turn-1',
    role: 'assistant',
    content: '',
    created_at: 1_700_000_000,
    session_id: 's1',
    run_id: 'r1',
    seq: 1,
    attachments_json: [],
    tool_calls_json: [],
    segments_json: [],
    token_count: 0,
    is_compacted: 0,
    compacted_group_id: '',
    ...overrides,
  }
}

describe('snapshot.messages 契约直接渲染（无兼容层）', () => {
  it('role/content 按后端字段渲染，不依赖 author/body', () => {
    const html = renderMarkup(
      <TranscriptFeed
        messages={[backendMessage({ role: 'user', content: '把兼容层删掉' })]}
        waves={[]}
      />
    )
    expect(html).toContain('data-testid="message-row"')
    expect(html).toContain('把兼容层删掉')
  })

  it('tool_calls_json 渲染成折叠工具组', () => {
    const html = renderMarkup(
      <TranscriptFeed
        messages={[
          backendMessage({
            content: '先读文件。',
            tool_calls_json: [{ name: 'read_file', status: 'completed', args: { path: 'a.ts' } }],
          }),
        ]}
        waves={[]}
      />
    )
    expect(html).toContain('data-testid="tool-summary"')
    expect(html).toContain('read_file')
    expect(html).toContain('调用了 1 次工具')
  })

  it('segments_json（后端数组）按真实顺序交错正文与工具', () => {
    const html = renderMarkup(
      <TranscriptFeed
        messages={[
          backendMessage({
            content: '先读文件。再跑测试。',
            segments_json: [
              { kind: 'text', text: '先读文件。' },
              { kind: 'tool', name: 'read_file', call_id: 'call_1' },
              { kind: 'text', text: '再跑测试。' },
            ],
            tool_calls_json: [{ id: 'call_1', name: 'read_file', status: 'completed' }],
          }),
        ]}
        waves={[]}
      />
    )
    expect(html.indexOf('先读文件。')).toBeGreaterThanOrEqual(0)
    expect(html.indexOf('先读文件。')).toBeLessThan(html.indexOf('data-testid="tool-summary"'))
    expect(html.indexOf('data-testid="tool-summary"')).toBeLessThan(html.indexOf('再跑测试。'))
  })
})
