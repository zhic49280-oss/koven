/** 上下文健康派生（03 §2.3-1）：只读 `snapshot.anchors`，不猜后端状态。 */

import type { SnapshotAnchorOverview, SnapshotAnchorItem } from '@/api/client'

export type ContextFreshness = 'fresh' | 'stale' | 'missing'

export interface ContextHealth {
  state: ContextFreshness
  fresh: number
  stale: number
  missing: number
  total: number
  /** 新鲜锚点占比（0-100）；无锚点时 0。 */
  percent: number
}

export function deriveContextHealth(anchors: SnapshotAnchorOverview | null): ContextHealth {
  if (anchors === null || anchors.total <= 0) {
    return { state: 'missing', fresh: 0, stale: 0, missing: 0, total: 0, percent: 0 }
  }
  const fresh = Math.max(0, anchors.fresh)
  const stale = Math.max(0, anchors.stale + (anchors.unknown ?? 0))
  const missing = Math.max(0, anchors.missing)
  const total = Math.max(anchors.total, fresh + stale + missing)
  const state: ContextFreshness = stale > 0 ? 'stale' : missing > 0 ? 'missing' : 'fresh'
  return {
    state,
    fresh,
    stale,
    missing,
    total,
    percent: total > 0 ? Math.round((fresh / total) * 100) : 0,
  }
}

export const CONTEXT_STATE_LABELS: Record<ContextFreshness, string> = {
  fresh: '文件都是最新的',
  stale: '有文件需要重读',
  missing: '还没读过文件',
}

/** 需要提示的锚点（stale + missing），供 StaleContextBanner 列出路径。 */
export function problemAnchors(anchors: SnapshotAnchorOverview | null): SnapshotAnchorItem[] {
  if (anchors === null) {
    return []
  }
  return anchors.items.filter((item) => item.status === 'stale' || item.status === 'missing')
}
