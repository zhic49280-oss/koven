/**
 * 防幻觉陈旧上下文提示条（03 §2.3-2）：条件渲染，不锁界面。
 *
 * 列出真实 `snapshot.anchors.items` 中 status=stale/missing 的路径与原因，
 * 三个动作：重读锚点校准 / 对比变更 Diff（展开路径与 stale_reason）/ Fork 新会话。
 */

import { useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { SnapshotAnchorOverview } from '@/api/client'
import { problemAnchors } from './contextHealth'

export interface StaleContextBannerProps {
  anchors: SnapshotAnchorOverview | null
  regrounding: boolean
  onReground: () => void
  onFork: () => void
}

export default function StaleContextBanner({
  anchors,
  regrounding,
  onReground,
  onFork,
}: StaleContextBannerProps): JSX.Element | null {
  const t = useT()
  const [diffOpen, setDiffOpen] = useState(false)
  const problems = problemAnchors(anchors)
  if (problems.length === 0) {
    return null
  }

  const preview = problems.slice(0, 3)
  const hidden = problems.length - preview.length

  return (
    <div className="ds-stale-banner" role="status" data-testid="stale-banner">
      <div className="ds-stale-main">
        <span className="ds-stale-icon" aria-hidden="true">
          !
        </span>
        <div className="ds-stale-copy">
          <span className="ds-stale-title">{t('context.banner', { count: problems.length })}</span>
          <span className="ds-stale-paths" data-testid="stale-paths">
            {preview.map((item) => (
              <code key={`${item.workspace_key}:${item.target_path}`} className="ds-stale-path">
                {item.target_path}
              </code>
            ))}
            {hidden > 0 ? (
              <span className="ds-stale-more">{t('context.more', { count: hidden })}</span>
            ) : null}
          </span>
        </div>
        <div className="ds-stale-actions">
          <button
            type="button"
            className="ds-btn-primary ds-btn-sm"
            onClick={onReground}
            disabled={regrounding}
            data-testid="stale-reground"
          >
            {regrounding ? t('context.rereading') : t('context.reread')}
          </button>
          <button
            type="button"
            className="ds-btn-quiet ds-btn-sm"
            onClick={() => {
              setDiffOpen((open) => !open)
            }}
            aria-expanded={diffOpen}
            data-testid="stale-diff"
          >
            {t('context.reviewChanges')}
          </button>
          <button type="button" className="ds-btn-quiet ds-btn-sm" onClick={onFork} data-testid="stale-fork">
            {t('empty.newChat')}
          </button>
        </div>
      </div>

      {diffOpen ? (
        <ul className="ds-stale-diff" data-testid="stale-diff-list">
          {problems.map((item) => (
            <li key={`${item.workspace_key}:${item.target_path}`}>
              <span className={`ds-stale-status is-${item.status}`}>
                {item.status === 'missing' ? t('context.missingState') : t('context.changedState')}
              </span>
              <code>{item.target_path}</code>
              <span className="ds-stale-reason">
                {item.status === 'missing' ? t('context.missingReason') : t('context.changedReason')}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}
