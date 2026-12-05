/**
 * Solo model helpers: summary counts, anchor dedupe, memory ordering, date
 * label and the suggestion → draft prefill contract.
 */

import { describe, expect, it } from 'vitest'
import type { SessionUsage } from '@/components/chat/chatApi'
import type { ChatTurn } from '@/types/swarm'
import type { MemoryItem } from '@/stores/workspaceStore'
import {
  anchorStatus,
  memoryPartitions,
  prefillSuggestion,
  recentFiles,
  summarizeSession,
  todayLabel,
} from './soloModel'

function turn(seq: number, toolCalls?: Array<Record<string, unknown>>): ChatTurn {
  return {
    id: `t${String(seq)}`,
    session_id: 's1',
    seq,
    role: 'architect',
    content: '',
    created_at: 1_700_000_000,
    tool_calls_json: toolCalls,
  }
}

function usage(used: number | null): SessionUsage {
  return {
    context: { used_tokens: used, window: null, ratio: null, baseline: null, anchored_at_seq: null },
    cache: { prompt_tokens: null, cached_tokens: null, hit_ratio: null },
    speed: { completion_tokens: null, latency_ms: null, tokens_per_second: null },
    model: { provider: '', model: '' },
    updated_at: null,
    sources: { window: 'unavailable', usage: 'llm_requests' },
  }
}

function mem(id: string, overrides: Partial<MemoryItem> = {}): MemoryItem {
  return {
    id,
    title: id,
    content: '',
    status: 'active',
    pinned_by_user: false,
    source_role: '',
    created_at: 0,
    ...overrides,
  }
}

describe('summarizeSession', () => {
  it('按 tool_calls_json 统计调用数与去重文件数，没有 usage 时不补 token', () => {
    const summary = summarizeSession(
      [
        turn(1, [
          { name: 'read_file', args: { path: 'src/a.ts' } },
          { name: 'write_file', path: 'src/b.ts' },
        ]),
        turn(2, [{ name: 'read_file', input: { files: ['src/a.ts'] } }]),
        turn(3),
      ],
      null
    )
    expect(summary.calls).toBe(3)
    expect(summary.files).toBe(2)
    expect(summary.tokens).toBeNull()
  })

  it('读取真实上下文用量；没有工具调用时 files 为 null 而不是 0', () => {
    const summary = summarizeSession([turn(1)], usage(1200))
    expect(summary.calls).toBe(0)
    expect(summary.files).toBeNull()
    expect(summary.tokens).toBe(1200)
  })

  it('usage 存在但字段为 null 时 tokens 仍为 null', () => {
    expect(summarizeSession([], usage(null)).tokens).toBeNull()
  })
})

describe('anchors', () => {
  const overview = {
    fresh: 1,
    stale: 1,
    missing: 0,
    unknown: 1,
    total: 4,
    items: [
      { target_path: 'a.md', workspace_key: 'w', anchor_type: 'file', status: 'fresh', stale_reason: '' },
      { target_path: 'a.md', workspace_key: 'w', anchor_type: 'file', status: 'fresh', stale_reason: '' },
      { target_path: 'b.ts', workspace_key: 'w', anchor_type: 'file', status: 'stale', stale_reason: 'mtime' },
      { target_path: '  ', workspace_key: 'w', anchor_type: 'file', status: 'fresh', stale_reason: '' },
    ],
  }

  it('同一 target_path 只出现一次，空路径跳过', () => {
    expect(recentFiles(overview).map((row) => row.path)).toEqual(['a.md', 'b.ts'])
  })

  it('未知状态落成 unknown，不会被当成 fresh', () => {
    expect(anchorStatus('weird').tone).toBe('unknown')
    expect(anchorStatus('STALE').tone).toBe('stale')
    expect(anchorStatus('').tone).toBe('unknown')
  })
})

describe('memoryPartitions', () => {
  it('四分区按产品顺序，作废条目过滤，额外分区排在后面', () => {
    const views = memoryPartitions({
      evidence_ledger: [mem('e1')],
      pinned_fact: [mem('f1')],
      decision: [mem('d1'), mem('d2', { status: 'superseded' })],
      open_question: [],
      custom_partition: [mem('c1')],
    })
    expect(views.map((view) => view.partition)).toEqual([
      'pinned_fact',
      'decision',
      'evidence_ledger',
      'custom_partition',
    ])
    expect(views[1]?.items.map((item) => item.id)).toEqual(['d1'])
    expect(views[3]?.labelKey).toBeNull()
  })
})

describe('todayLabel', () => {
  const day = new Date(2026, 11, 6)
  it('中文与英文都来自 Intl（不写死月份/星期）', () => {
    expect(todayLabel('zh-CN', day)).toBe('12月6日 星期日')
    expect(todayLabel('en-US', day)).toBe('Sunday, December 6')
  })
})

describe('prefillSuggestion', () => {
  it('把建议写进当前会话的草稿，没有会话时落到新会话键', () => {
    expect(prefillSuggestion({}, 's1', '拆任务')).toEqual({ s1: '拆任务' })
    expect(prefillSuggestion({}, null, '拆任务')).toEqual({ __new__: '拆任务' })
  })

  it('覆盖已有草稿，空串等于清空', () => {
    expect(prefillSuggestion({ s1: '旧' }, 's1', '新')).toEqual({ s1: '新' })
    expect(prefillSuggestion({ s1: '旧' }, 's1', '')).toEqual({})
  })
})
