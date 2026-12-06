/**
 * Context-health derivation (pure logic kept from the retired health bar tests).
 *
 * `deriveContextHealth` maps the anchor overview to the three states the shell
 * still shows (fresh / stale / missing); `problemAnchors` lists only the real
 * stale / missing paths, never a synthesised entry.
 */

import { describe, expect, it } from 'vitest'
import type { SnapshotAnchorOverview } from '@/api/client'
import { deriveContextHealth, problemAnchors } from './contextHealth'

function anchors(patch: Partial<SnapshotAnchorOverview>): SnapshotAnchorOverview {
  return { fresh: 0, stale: 0, missing: 0, unknown: 0, total: 0, items: [], ...patch }
}

const ANCHORS: SnapshotAnchorOverview = {
  fresh: 3,
  stale: 2,
  missing: 1,
  unknown: 0,
  total: 6,
  items: [
    {
      target_path: 'core/db.py',
      workspace_key: 'session',
      anchor_type: 'file',
      status: 'stale',
      stale_reason: 'mtime changed',
    },
    {
      target_path: 'src/api.ts',
      workspace_key: 'session',
      anchor_type: 'file',
      status: 'missing',
      stale_reason: 'file deleted',
    },
    {
      target_path: 'src/ok.ts',
      workspace_key: 'session',
      anchor_type: 'file',
      status: 'fresh',
      stale_reason: '',
    },
  ],
}

describe('deriveContextHealth', () => {
  it('无锚点 → missing', () => {
    expect(deriveContextHealth(null)).toEqual({
      state: 'missing',
      fresh: 0,
      stale: 0,
      missing: 0,
      total: 0,
      percent: 0,
    })
  })

  it('全部新鲜 → fresh 100%', () => {
    const health = deriveContextHealth(anchors({ fresh: 5, total: 5 }))
    expect(health.state).toBe('fresh')
    expect(health.percent).toBe(100)
  })

  it('有 stale → stale，缺失只算 missing', () => {
    expect(deriveContextHealth(anchors({ fresh: 6, stale: 2, total: 8 })).state).toBe('stale')
    const missing = deriveContextHealth(anchors({ fresh: 6, missing: 2, total: 8 }))
    expect(missing.state).toBe('missing')
    expect(missing.percent).toBe(75)
  })
})

describe('problemAnchors', () => {
  it('只返回 stale/missing', () => {
    const problems = problemAnchors(ANCHORS)
    expect(problems.map((item) => item.target_path)).toEqual(['core/db.py', 'src/api.ts'])
  })
})
