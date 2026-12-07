/**
 * Session memory: the snapshot normalization contract.
 *
 * Missing fields fall back to empty values and never fabricate `pinned`.
 */

import { describe, expect, it } from 'vitest'
import { normalizeMemory } from '@/stores/workspaceStore'

describe('normalizeMemory', () => {
  it('fills missing fields cleanly and never fabricates pinned', () => {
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

  it('drops non-array partitions', () => {
    const raw = { pinned_fact: 'oops' } as unknown as Record<string, Array<Record<string, unknown>>>
    expect(normalizeMemory(raw)).toEqual({})
  })
})
