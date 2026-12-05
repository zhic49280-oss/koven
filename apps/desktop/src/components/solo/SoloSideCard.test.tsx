/**
 * Solo side card: every field is asserted against injected snapshot data —
 * real paths, real statuses, real counts, real memory rows. Missing values must
 * disappear instead of turning into zeros.
 */

import { createRef } from 'react'
import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import { zhCN } from '@/i18n/locales/zh-CN'
import type { SnapshotAnchorOverview } from '@/api/client'
import type { MemoryItem, SessionMemory } from '@/stores/workspaceStore'
import SoloSideCard, { type SoloSideCardProps } from './SoloSideCard'
import { EMPTY_SUMMARY } from './soloModel'

function anchors(overrides: Partial<SnapshotAnchorOverview> = {}): SnapshotAnchorOverview {
  return {
    fresh: 1,
    stale: 1,
    missing: 0,
    unknown: 0,
    total: 3,
    items: [
      { target_path: 'prd.md', workspace_key: 's1', anchor_type: 'file', status: 'fresh', stale_reason: '' },
      { target_path: 'src/session.ts', workspace_key: 's1', anchor_type: 'file', status: 'stale', stale_reason: 'mtime' },
      { target_path: 'prd.md', workspace_key: 's1', anchor_type: 'file', status: 'fresh', stale_reason: '' },
    ],
    ...overrides,
  }
}

function memoryItem(overrides: Partial<MemoryItem> = {}): MemoryItem {
  return {
    id: 'm1',
    title: '兼容旧客户端',
    content: 'PRD 里的「兼容旧客户端」指 0.8 以前版本，不支持自动迁移。',
    status: 'active',
    pinned_by_user: false,
    source_role: 'architect',
    created_at: 1_700_000_000,
    ...overrides,
  }
}

function memory(): SessionMemory {
  return {
    pinned_fact: [memoryItem({ id: 'm1', title: '兼容旧客户端' })],
    decision: [memoryItem({ id: 'm2', title: '并发写单独建卡', pinned_by_user: true })],
    open_question: [memoryItem({ id: 'm3', title: '迁移窗口', status: 'superseded' })],
    evidence_ledger: [],
  }
}

function render(overrides: Partial<SoloSideCardProps> = {}): string {
  const props: SoloSideCardProps = {
    workspacePath: 'C:/repo/koven-agent/workspaces/s1',
    anchors: anchors(),
    summary: { calls: 2, files: 1, tokens: null },
    memory: memory(),
    memoryBusyId: null,
    memoryRef: createRef<HTMLElement>(),
    onCollapse: () => undefined,
    onPin: () => undefined,
    onSupersede: () => undefined,
    ...overrides,
  }
  return renderMarkup(<SoloSideCard {...props} />)
}

describe('SoloSideCard · workspace & files', () => {
  it('显示真实工作区路径与去重后的最近文件状态（无时间就不编时间）', () => {
    const html = render()
    expect(html).toContain('C:/repo/koven-agent/workspaces/s1')
    expect(html).toContain('prd.md')
    expect(html).toContain('src/session.ts')
    expect(html).toContain(zhCN['solo.file.fresh'])
    expect(html).toContain(zhCN['solo.file.stale'])
    // prd.md 只出现一次（同一 target_path 去重），文件数 2。
    expect((html.match(/>prd\.md</g) ?? [])).toHaveLength(1)
    expect(html).toContain('>2</span>')
    expect(html).not.toContain('data-testid="solo-file-time"')
  })

  it('没有工作区路径 / 没有文件时说明未知，不造数据', () => {
    const html = render({
      workspacePath: null,
      anchors: null,
      summary: EMPTY_SUMMARY,
    })
    expect(html).toContain(zhCN['solo.side.noWorkspace'])
    expect(html).toContain(zhCN['solo.side.noFiles'])
    expect(html).not.toContain('data-testid="solo-summary"')
  })
})

describe('SoloSideCard · summary', () => {
  it('调用数 / 文件数来自真实统计；缺失的用量 tile 不出现', () => {
    const html = render()
    expect(html).toContain('data-testid="solo-summary"')
    expect(html).toContain('data-testid="solo-sum-calls"')
    expect(html).toContain('data-testid="solo-sum-files"')
    expect(html).not.toContain('data-testid="solo-sum-tokens"')
  })

  it('有真实 usage 时显示上下文用量', () => {
    const html = render({ summary: { calls: 1, files: null, tokens: 1500 } })
    expect(html).toContain('data-testid="solo-sum-tokens"')
    expect(html).toContain('1.5k')
    expect(html).toContain(zhCN['solo.side.tokens'])
  })
})

describe('SoloSideCard · memory', () => {
  it('按四分区顺序显示 title / content / created_at，作废条目不出现', () => {
    const html = render()
    expect(html).toContain(zhCN['solo.mem.pinned_fact'])
    expect(html).toContain(zhCN['solo.mem.decision'])
    expect(html).toContain('兼容旧客户端')
    expect(html).toContain('PRD 里的「兼容旧客户端」指 0.8 以前版本，不支持自动迁移。')
    expect(html).toContain('data-testid="solo-memory-time"')
    expect(html).not.toContain('迁移窗口')
    const fact = html.indexOf(zhCN['solo.mem.pinned_fact'])
    const decision = html.indexOf(zhCN['solo.mem.decision'])
    expect(fact).toBeGreaterThan(-1)
    expect(decision).toBeGreaterThan(fact)
  })

  it('已固定的记忆没有「固定」按钮；两条生效记忆各给作废入口', () => {
    const html = render()
    expect(html).toContain(zhCN['solo.mem.pinned'])
    expect((html.match(/data-testid="solo-mem-pin"/g) ?? [])).toHaveLength(1)
    expect((html.match(/data-testid="solo-mem-supersede"/g) ?? [])).toHaveLength(2)
  })
})
