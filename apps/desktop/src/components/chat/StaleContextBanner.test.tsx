/**
 * P4-04 陈旧上下文横幅：只列真实 stale/missing 路径，无问题不渲染。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { SnapshotAnchorOverview } from '@/api/client'
import StaleContextBanner from './StaleContextBanner'
import { problemAnchors } from './contextHealth'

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

function render(anchors: SnapshotAnchorOverview | null): string {
  return renderMarkup(
    <StaleContextBanner anchors={anchors} regrounding={false} onReground={() => undefined} onFork={() => undefined} />
  )
}

describe('StaleContextBanner', () => {
  it('列出 stale/missing 路径与三个恢复动作', () => {
    const html = render(ANCHORS)
    expect(html).toContain('你读过的 2 个文件有改动')
    expect(html).toContain('core/db.py')
    expect(html).toContain('src/api.ts')
    expect(html).not.toContain('src/ok.ts')
    expect(html).toContain('重新读取')
    expect(html).toContain('查看改动')
    expect(html).toContain('新建对话')
    expect(html).toContain('data-testid="stale-banner"')
  })

  it('无 stale/missing 时不渲染横幅', () => {
    const clean: SnapshotAnchorOverview = {
      ...ANCHORS,
      stale: 0,
      missing: 0,
      items: ANCHORS.items.filter((item) => item.status === 'fresh'),
    }
    expect(render(clean)).toBe('')
    expect(render(null)).toBe('')
  })

  it('problemAnchors 只返回 stale/missing', () => {
    const problems = problemAnchors(ANCHORS)
    expect(problems.map((item) => item.target_path)).toEqual(['core/db.py', 'src/api.ts'])
  })
})
