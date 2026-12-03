/**
 * 中栏顶部上下文条（03 §2.3-1）。
 *
 * 顶部只保留会话标题（左）与「详情」按钮（右）；分支、版本 sha、健康度、
 * 重新读取、从这里新建对话收进详情 popover，避免一排功能挤在顶栏。
 * props 与回调签名保持不变，App.tsx 无需感知；详情打开时按 Esc 关闭。
 */

import { useEffect, useState } from 'react'
import type { CSSProperties, JSX } from 'react'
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

/**
 * 详情层只依赖 keydown 订阅接口，而不是整个 `document`。
 * 这样 Esc 行为可以在 Node 环境的静态单测里用假 target 验证。
 */
export interface KeydownTarget {
  addEventListener: (type: 'keydown', handler: (event: KeyboardEvent) => void) => void
  removeEventListener: (type: 'keydown', handler: (event: KeyboardEvent) => void) => void
}

/** 订阅 Esc 关闭，返回解绑函数；其他按键不处理。 */
export function bindEscapeToClose(target: KeydownTarget, onClose: () => void): () => void {
  const handler = (event: KeyboardEvent): void => {
    if (event.key === 'Escape') {
      onClose()
    }
  }
  target.addEventListener('keydown', handler)
  return () => {
    target.removeEventListener('keydown', handler)
  }
}

function shortSha(sha: string | undefined): string {
  return sha !== undefined && sha.length >= 8 ? sha.slice(0, 8) : (sha ?? '')
}

/**
 * 浮层定位走内联样式：仓库里没有现成的 popover 类，本次又只允许改组件文件，
 * 所以不复用其他面板的类名，避免样式互相污染。
 */
const POPOVER_STYLE: CSSProperties = {
  position: 'absolute',
  top: 'calc(100% + 6px)',
  right: 'var(--sp-5)',
  zIndex: 20,
  display: 'flex',
  flexDirection: 'column',
  gap: 'var(--sp-2)',
  minWidth: 240,
  padding: 'var(--sp-3)',
  border: '1px solid var(--ds-border)',
  borderRadius: 'var(--card-r)',
  background: 'var(--ds-surface-1)',
  boxShadow: '0 12px 32px rgb(0 0 0 / 35%)',
}

const ROW_STYLE: CSSProperties = {
  display: 'flex',
  alignItems: 'center',
  gap: 'var(--sp-2)',
  flexWrap: 'wrap',
}

/** 详情浮层内容：五个原有操作与它们的 data-testid 钩子都在这里。 */
export function ContextHealthDetails({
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
    <div style={ROW_STYLE}>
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
        className="ds-btn-quiet ds-btn-sm ds-health-reground"
        onClick={onReground}
        disabled={regrounding || session === null}
        data-testid="reground"
      >
        {regrounding ? t('context.rereading') : t('context.reread')}
      </button>

      <button
        type="button"
        className="ds-btn-quiet ds-btn-sm"
        onClick={onFork}
        disabled={session === null}
        data-testid="fork-session-head"
      >
        {t('chat.newChatFromTurn')}
      </button>

      <span className="ds-muted">
        {syncing ? t('chat.syncing') : t('chat.messages', { count: messageCount })}
      </span>
    </div>
  )
}

export default function ContextHealthBar(props: ContextHealthBarProps): JSX.Element {
  const { session, health } = props
  const t = useT()
  const [detailsOpen, setDetailsOpen] = useState(false)

  useEffect(() => {
    if (!detailsOpen) {
      return undefined
    }
    return bindEscapeToClose(
      {
        addEventListener: (type, handler) => {
          document.addEventListener(type, handler)
        },
        removeEventListener: (type, handler) => {
          document.removeEventListener(type, handler)
        },
      },
      () => {
        setDetailsOpen(false)
      },
    )
  }, [detailsOpen])

  const title = session?.title?.trim() ? session.title : t('chat.untitled')

  return (
    <div
      className="ds-healthbar"
      data-testid="context-health-bar"
      data-health={health.state}
      style={{ position: 'relative' }}
    >
      <span className="ds-health-title">{title}</span>

      <button
        type="button"
        className="ds-btn-quiet ds-btn-sm ds-health-spacer"
        aria-haspopup="dialog"
        aria-expanded={detailsOpen}
        title={t('chat.detailsHint')}
        onClick={() => {
          setDetailsOpen((open) => !open)
        }}
        data-testid="context-details-toggle"
      >
        {t('chat.details')}
      </button>

      {detailsOpen ? (
        <div
          role="dialog"
          aria-label={t('chat.detailsHint')}
          className="ds-health-popover"
          data-testid="context-health-popover"
          style={POPOVER_STYLE}
        >
          <ContextHealthDetails
            {...props}
            onOpenMemory={() => {
              setDetailsOpen(false)
              props.onOpenMemory()
            }}
            onFork={() => {
              setDetailsOpen(false)
              props.onFork()
            }}
          />
        </div>
      ) : null}
    </div>
  )
}
