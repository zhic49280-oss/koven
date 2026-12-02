/**
 * P4-04 上下文健康条：fresh/stale/missing 三态派生与 0 锚点处理。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { SnapshotAnchorOverview } from '@/api/client'
import type { SwarmSession } from '@/types/swarm'
import ContextHealthBar from './ContextHealthBar'
import { deriveContextHealth } from './contextHealth'

const SESSION: SwarmSession = {
  id: 's1',
  project_id: 'p1',
  title: '修复登录',
  workspace_mode: 'isolated_worktree',
  session_branch: 'swarm/s1',
  head_commit_sha: '8f3a1c2d4e5f6a7b',
  created_at: 1,
  updated_at: 1,
}

function anchors(patch: Partial<SnapshotAnchorOverview>): SnapshotAnchorOverview {
  return { fresh: 0, stale: 0, missing: 0, unknown: 0, total: 0, items: [], ...patch }
}

function render(health: SnapshotAnchorOverview | null): string {
  return renderMarkup(
    <ContextHealthBar
      session={SESSION}
      health={deriveContextHealth(health)}
      messageCount={4}
      syncing={false}
      regrounding={false}
      onOpenMemory={() => undefined}
      onReground={() => undefined}
      onFork={() => undefined}
    />
  )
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

describe('ContextHealthBar', () => {
  it('渲染健康度、分支锚点与 reground/Fork 按钮', () => {
    const html = render(anchors({ fresh: 6, stale: 2, total: 8 }))
    expect(html).toContain('2 个文件有改动，需要重读')
    expect(html).toContain('需要重读')
    expect(html).toContain('分支 · swarm/s1')
    expect(html).toContain('版本 8f3a1c2d')
    expect(html).toContain('data-testid="reground"')
    expect(html).toContain('从这里新建对话')
  })

  it('锚点缺失时显示无锚点并标记 is-missing', () => {
    const html = render(null)
    expect(html).toContain('还没读过文件')
    expect(html).toContain('is-missing')
    expect(html).toContain('还没读过文件')
  })
})
