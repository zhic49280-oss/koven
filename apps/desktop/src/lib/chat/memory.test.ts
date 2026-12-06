/**
 * Session memory: the PATCH contract and the snapshot narrowing that the
 * memory drawer used to cover (the drawer itself is retired).
 *
 * Missing fields fall back to empty values and never fabricate `pinned`.
 */

import { describe, expect, it, vi } from 'vitest'
import { normalizeMemory } from '@/stores/workspaceStore'
import { patchMemory } from '@/api/chat'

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
