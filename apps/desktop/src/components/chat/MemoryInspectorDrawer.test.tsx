/**
 * P4-04 记忆透视：四分区读取 + 废止/置顶 PATCH + Evidence 只读。
 * 同时覆盖 store 的 `normalizeMemory` 字段收窄（缺字段不造值）。
 */

import { describe, expect, it, vi } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { SwarmSession } from '@/types/swarm'
import type { MemoryItem, SessionMemory } from '@/stores/workspaceStore'
import { normalizeMemory } from '@/stores/workspaceStore'
import MemoryInspectorDrawer from './MemoryInspectorDrawer'
import { patchMemory } from './chatApi'

const SESSION: SwarmSession = {
  id: 's1',
  project_id: 'p1',
  title: '登录修复',
  created_at: 1,
  updated_at: 1,
}

function item(overrides: Partial<MemoryItem>): MemoryItem {
  return {
    id: 'm1',
    title: '事实',
    content: '内容',
    status: 'active',
    pinned_by_user: false,
    source_role: 'researcher',
    created_at: 1,
    ...overrides,
  }
}

const MEMORY: SessionMemory = {
  pinned_fact: [item({ id: 'f1', title: 'Node 版本', content: 'Node 24' })],
  decision: [item({ id: 'd1', title: '用 Worktree', content: '写任务独立 worktree' })],
  open_question: [item({ id: 'q1', title: '是否支持 pnpm', content: '待确认' })],
  evidence_ledger: [item({ id: 'e1', title: 'pytest', content: '12 passed', source_role: 'verifier' })],
}

const noop = (): void => undefined

describe('MemoryInspectorDrawer', () => {
  it('渲染 snapshot 四分区与条目', () => {
    const html = renderMarkup(
      <MemoryInspectorDrawer
        open
        session={SESSION}
        memory={MEMORY}
        busyId={null}
        onClose={noop}
        onSupersede={noop}
        onPin={noop}
      />
    )
    expect(html).toContain('确认的事实')
    expect(html).toContain('已定方案')
    expect(html).toContain('待确认问题')
    expect(html).toContain('运行记录')
    expect(html).toContain('Node 24')
    expect(html).toContain('data-testid="memory-pinned_fact"')
  })

  it('事实/决策可置顶废止，Evidence 只读不可篡改', () => {
    const html = renderMarkup(
      <MemoryInspectorDrawer
        open
        session={SESSION}
        memory={MEMORY}
        busyId={null}
        onClose={noop}
        onSupersede={noop}
        onPin={noop}
      />
    )
    expect(html).toContain('data-testid="memory-pin-f1"')
    expect(html).toContain('data-testid="memory-supersede-f1"')
    expect(html).toContain('自动记录，不能修改')
    expect(html).not.toContain('data-testid="memory-pin-e1"')
  })

  it('关闭时返回 null', () => {
    const html = renderMarkup(
      <MemoryInspectorDrawer
        open={false}
        session={SESSION}
        memory={MEMORY}
        busyId={null}
        onClose={noop}
        onSupersede={noop}
        onPin={noop}
      />
    )
    expect(html).toBe('')
  })
})

describe('patchMemory', () => {
  it('PATCH /sessions/{id}/memory 携带 memory_id 与操作字段', async () => {
    const request = vi.fn().mockResolvedValue(null)
    await patchMemory('s1', 'f1', { status: 'superseded' }, request)
    expect(request).toHaveBeenCalledWith({
      method: 'PATCH',
      path: '/sessions/s1/memory',
      body: { memory_id: 'f1', status: 'superseded' },
    })

    await patchMemory('s1', 'd1', { pinned_by_user: true }, request)
    expect(request).toHaveBeenLastCalledWith({
      method: 'PATCH',
      path: '/sessions/s1/memory',
      body: { memory_id: 'd1', pinned_by_user: true },
    })
  })
})

describe('normalizeMemory', () => {
  it('缺字段回落空串/0，不伪造 pinned', () => {
    const memory = normalizeMemory({
      pinned_fact: [{ id: 'f1', title: 'T', content: 'C' }],
      unknown_partition: [{ id: 'x1' }],
    })
    expect(memory.pinned_fact[0]).toEqual({
      id: 'f1',
      title: 'T',
      content: 'C',
      status: 'active',
      pinned_by_user: false,
      source_role: '',
      created_at: 0,
    })
    expect(memory.unknown_partition).toHaveLength(1)
  })

  it('丢弃非数组分区', () => {
    const raw = { pinned_fact: 'oops' } as unknown as Record<string, Array<Record<string, unknown>>>
    expect(normalizeMemory(raw)).toEqual({})
  })
})
