/**
 * 中栏顶部上下文健康条（03 §2.3-1）。
 *
 * 左侧：会话标题 + 分支/Commit 锚点 + 协作模式；右侧：健康度胶囊
 * （fresh/stale/missing，点击打开 MemoryInspectorDrawer）、一键 reground、
 * Fork 干净会话。读数全部来自 `snapshot.anchors` 与会话真实字段。
 */

import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { SwarmSession } from '@/types/swarm'
import { sessionBranchChip } from '@/components/sidebar/format'
import { type ContextHealth } from './contextHealth'

export interface ContextHealthBarProps {
  session: SwarmSession | null
  health: ContextHealth
  messageCount: number
  syncing: boolean
  regrounding: boolean
  onOpenMemory: () => void
  onReground: () => void
  onFork: () => void
}

function shortSha(sha: string | undefined): string {
  return sha !== undefined && sha.length >= 8 ? sha.slice(0, 8) : (sha ?? '')
}

export default function ContextHealthBar({
  session,
  health,
  messageCount,
  syncing,
  regrounding,
  onOpenMemory,
  onReground,
  onFork,
}: ContextHealthBarProps): JSX.Element {
  const t = useT()
  const branch = sessionBranchChip(session)
  const anchorText =
    session === null ? '—' : session.head_commit_sha?.length ? shortSha(session.head_commit_sha) : '—'
  const healthText =
    health.state === 'fresh'
      ? t('context.fresh')
      : health.state === 'stale'
        ? t('context.changed', { count: health.stale })
        : health.total === 0
          ? t('context.none')
          : t('context.missing', { count: health.missing })

  return (
    <div className="ds-healthbar" data-testid="context-health-bar" data-health={health.state}>
      <span className="ds-health-title">{session?.title ?? t('chat.untitled')}</span>

      <span className="ds-pill" title={t('chat.branchHint')}>
        {t(branch.key, branch.vars)}
      </span>
      <span className="ds-pill ds-pill-mono" title={t('chat.versionHint')}>
        {t('chat.version', { sha: anchorText })}
      </span>

      <button
        type="button"
        className={`ds-health-pill is-${health.state}`}
        onClick={onOpenMemory}
        title={t('chat.memoryHint')}
        data-testid="health-pill"
      >
        <span className="ds-health-dot" aria-hidden="true" />
        {healthText}
      </button>

      <button
        type="button"
        className="ds-btn-quiet ds-health-reground"
        onClick={onReground}
        disabled={regrounding || session === null}
        data-testid="reground"
      >
        {regrounding ? t('context.rereading') : t('context.reread')}
      </button>

      <button
        type="button"
        className="ds-btn-quiet"
        onClick={onFork}
        disabled={session === null}
        data-testid="fork-session-head"
      >
        {t('chat.newChatFromTurn')}
      </button>

      <span className="ds-muted ds-health-spacer">
        {syncing ? t('chat.syncing') : t('chat.messages', { count: messageCount })}
      </span>
    </div>
  )
}
