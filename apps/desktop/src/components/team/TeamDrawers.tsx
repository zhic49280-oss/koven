/**
 * The panel's two drawers (P4-05 / OD-03).
 *
 * - `CardDetailDrawer`: z-30, comments and receipts (image + text guidance) plus run
 *   details (branch / read status / file scope);
 * - `ToolLogsDrawer`: z-40, one-line summary with expandable structured JSON;
 * - both are `position: absolute`, scoped inside the TeamPanel `position: relative`
 *   body (`overflow: hidden`) and never `fixed`, so they can never cover the 138px
 *   strip of native window controls at the right end of the 36px title bar.
 */

import { useEffect, useMemo } from 'react'
import type { JSX } from 'react'
import RoleAvatar from '@/components/sprites/RoleAvatar'
import { ROLE_IDS } from '@/types/swarm'
import type { RoleId } from '@/types/swarm'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import SteerComposer from './SteerComposer'
import type { SteerPayload } from './steerTypes'
import {
  formatClock,
  formatJsonDetail,
  formatToolLogLine,
  selectCardDrawerTab,
  selectLogsFilter,
  selectLogsOpen,
  selectLogsRole,
  selectSelectedCard,
  selectSelectedCardComments,
  selectToolLogs,
  teamStore,
  useTeam,
} from '@/stores/teamStore'
import type { TeamCardView, ToolLogView } from '@/stores/teamStore'

const READ_STATUS_KEY: Record<string, MessageKey> = {
  fresh: 'team.read.fresh',
  stale: 'team.read.stale',
  missing: 'team.read.missing',
  unknown: 'team.read.unknown',
}

function readStatusKey(status: string): MessageKey {
  return READ_STATUS_KEY[status] ?? 'team.read.unknown'
}

function shortSha(sha: string | null): string {
  return sha === null ? '—' : sha.slice(0, 8)
}

function statusClass(status: string): string {
  if (status === 'error' || status === 'blocked') {
    return 'ds-log-error'
  }
  return status === 'running' ? 'ds-log-running' : 'ds-log-ok'
}

function CardComments({
  card,
  comments,
  onSteer,
}: {
  card: TeamCardView
  comments: ReturnType<typeof selectSelectedCardComments>
  onSteer?: (payload: SteerPayload) => Promise<void> | void
}): JSX.Element {
  const t = useT()

  const send = async (
    body: string,
    attachments: SteerPayload['attachments']
  ): Promise<void> => {
    const payload: SteerPayload = {
      cardId: card.id,
      role: card.role,
      body,
      attachments,
    }
    let delivered = false
    if (onSteer !== undefined) {
      await onSteer(payload)
      delivered = true
    }
    teamStore.addSteer({
      cardId: card.id,
      role: card.role,
      body,
      attachments,
      delivered,
    })
  }

  const rejection = card.lastRejectionReason

  return (
    <div className="ds-card-drawer-pane" data-drawer-pane="comments">
      <section className="ds-card-goal">
        <div className="ds-sec-label">{t('team.cardGoal')}</div>
        <p>{card.summary.length > 0 ? card.summary : t('team.noSummary')}</p>
      </section>

      <div className="ds-sec-label">{t('team.comments')}</div>
      <ol className="ds-comment-timeline">
        {rejection !== null ? (
          <li className="ds-comment ds-comment--system">
            <span className="ds-comment-author">@verifier</span>
            <span className="ds-comment-body">{t('team.rejectionReason', { reason: rejection })}</span>
          </li>
        ) : null}
        {card.blockedReason !== null ? (
          <li className="ds-comment ds-comment--system">
            <span className="ds-comment-author">@system</span>
            <span className="ds-comment-body">{t('team.blockedReason', { reason: card.blockedReason })}</span>
          </li>
        ) : null}
        {comments.map((comment) => (
          <li key={comment.id} className="ds-comment" data-comment-delivery={comment.delivery}>
            <span className="ds-comment-author">@{comment.author}</span>
            <span className="ds-comment-time">{formatClock(comment.at)}</span>
            <span className="ds-comment-body">
              {comment.body.length > 0 ? comment.body : t('team.imageOnly')}
            </span>
            {comment.attachments.length > 0 ? (
              <span className="ds-comment-attachments">
                {comment.attachments.map((attachment) => (
                  <span className="ds-comment-attachment" key={attachment.id}>
                    {attachment.url.length > 0 ? (
                      <img src={attachment.url} alt={attachment.name} />
                    ) : (
                      attachment.name
                    )}
                  </span>
                ))}
              </span>
            ) : null}
            <span className="ds-comment-delivery">
              {comment.delivery === 'queued' ? t('team.deliveryQueued') : t('team.deliveryLocal')}
            </span>
          </li>
        ))}
        {comments.length === 0 && rejection === null && card.blockedReason === null ? (
          <li className="ds-comment-empty">{t('team.noComments')}</li>
        ) : null}
      </ol>

      <SteerComposer
        placeholder={t('team.commentPlaceholder', { id: card.id, role: card.role })}
        onSend={send}
      />
    </div>
  )
}

function CardRunDetails({ card, logs }: { card: TeamCardView; logs: ToolLogView[] }): JSX.Element {
  const t = useT()
  const cardLogs = useMemo(() => logs.filter((log) => log.cardId === card.id).slice(0, 5), [logs, card.id])

  return (
    <div className="ds-card-drawer-pane" data-drawer-pane="run">
      <div className="ds-run-grid">
        <div>
          <span className="ds-run-key">{t('team.runStatus')}</span>
          <span className="ds-run-value">{t(`task.${card.column}`)}</span>
        </div>
        <div>
          <span className="ds-run-key">{t('team.roleRound')}</span>
          <span className="ds-run-value">
            @{card.role} · {t('team.cardRound', { wave: card.wave })}
          </span>
        </div>
        <div>
          <span className="ds-run-key">{t('team.branch')}</span>
          <span className="ds-run-value ds-run-branch" title={card.worktreeBranch ?? ''}>
            {card.worktreeBranch ?? '—'}
          </span>
        </div>
        <div>
          <span className="ds-run-key">{t('team.attempts')}</span>
          <span className="ds-run-value">
            {card.attempts} / {card.rejections}
          </span>
        </div>
      </div>

      <div className="ds-sec-label">{t('team.readStatus')}</div>
      <div className="ds-anchor-row">
        <span className={`ds-anchor-dot ds-anchor-${card.evidenceStatus}`} aria-hidden="true" />
        <span>{t('team.readValue', { value: t(readStatusKey(card.evidenceStatus)) })}</span>
        <span className="ds-anchor-sha">
          base {shortSha(card.baseCommit)} → head {shortSha(card.headCommit)}
        </span>
      </div>

      <div className="ds-sec-label">{t('team.ownership')}</div>
      <div className="ds-ownership">
        {card.ownership.length === 0 ? (
          <span className="ds-ownership-empty">{t('team.ownershipEmpty')}</span>
        ) : (
          card.ownership.map((path) => (
            <code key={path} className="ds-ownership-tag">
              {path}
            </code>
          ))
        )}
      </div>

      {card.blockedReason !== null ? (
        <div className="ds-warning-box">{t('team.blockedReason', { reason: card.blockedReason })}</div>
      ) : null}
      {card.lastRejectionReason !== null ? (
        <div className="ds-warning-box">
          {t('team.recentRejection', { reason: card.lastRejectionReason })}
        </div>
      ) : null}

      <div className="ds-sec-label">{t('team.summary')}</div>
      <p className="ds-run-summary">
        {card.summary.length > 0 ? card.summary : t('team.noSummaryShort')}
      </p>

      <div className="ds-sec-label">{t('team.tail')}</div>
      {cardLogs.length === 0 ? (
        <p className="ds-tail-empty">{t('team.tailEmpty')}</p>
      ) : (
        <ol className="ds-tail">
          {cardLogs.map((log) => (
            <li key={log.id} className={statusClass(log.status)}>
              {formatToolLogLine(log)}
            </li>
          ))}
        </ol>
      )}
      {card.worktreePath !== null ? (
        <p className="ds-worktree-path" title={card.worktreePath}>
          {t('team.worktreePath', { path: card.worktreePath })}
        </p>
      ) : null}
    </div>
  )
}

export interface CardDetailDrawerProps {
  onSteer?: (payload: SteerPayload) => Promise<void> | void
}

export function CardDetailDrawer({ onSteer }: CardDetailDrawerProps): JSX.Element | null {
  const t = useT()
  const card = useTeam(selectSelectedCard)
  const tab = useTeam(selectCardDrawerTab)
  const comments = useTeam(selectSelectedCardComments)
  const logs = useTeam(selectToolLogs)

  if (card === null) {
    return null
  }

  return (
    <aside
      className="ds-team-drawer ds-card-drawer"
      data-team-drawer="card"
      data-drawer-scope="panel-body"
      role="dialog"
      aria-modal="true"
      aria-label={t('team.cardDrawerAria', { id: card.id })}
    >
      <header className="ds-drawer-head">
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--icon"
          aria-label={t('team.backToBoard')}
          onClick={() => {
            teamStore.closeCard()
          }}
        >
          ←
        </button>
        <RoleAvatar role={card.role} size={32} activity="idle" />
        <div className="ds-drawer-title">
          <span className="ds-drawer-title-main">{card.title}</span>
          <span className="ds-drawer-title-sub">
            #{card.id} · @{card.role} · {t(`roles.${card.role}`)}
          </span>
        </div>
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--sm"
          onClick={() => {
            teamStore.openLogs(card.role)
          }}
        >
          {t('team.toolLogs')}
        </button>
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--sm"
          disabled
          title={t('team.deleteHint')}
        >
          {t('common.delete')}
        </button>
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--icon"
          aria-label={t('team.closeCard')}
          onClick={() => {
            teamStore.closeCard()
          }}
        >
          ×
        </button>
      </header>

      <div className="ds-drawer-tabs" role="tablist" aria-label={t('team.cardTabsAria')}>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'comments'}
          className={tab === 'comments' ? 'is-active' : ''}
          onClick={() => {
            teamStore.setCardDrawerTab('comments')
          }}
        >
          {t('team.comments')}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'run'}
          className={tab === 'run' ? 'is-active' : ''}
          onClick={() => {
            teamStore.setCardDrawerTab('run')
          }}
        >
          {t('team.runDetails')}
        </button>
      </div>

      <div className="ds-drawer-body">
        {tab === 'comments' ? (
          <CardComments card={card} comments={comments} onSteer={onSteer} />
        ) : (
          <CardRunDetails card={card} logs={logs} />
        )}
      </div>
    </aside>
  )
}

export function ToolLogsDrawer(): JSX.Element | null {
  const t = useT()
  const open = useTeam(selectLogsOpen)
  const logs = useTeam(selectToolLogs)
  const filter = useTeam(selectLogsFilter)
  const role = useTeam(selectLogsRole)

  const filtered = useMemo(() => {
    return logs.filter((log) => {
      if (filter === 'error') {
        return log.status === 'error' || log.status === 'blocked'
      }
      if (filter === 'role' && role !== null) {
        return log.role === role
      }
      return true
    })
  }, [logs, filter, role])

  // Esc 关闭日志抽屉（P0-3）。三条边界，避免抢别人的 Esc：
  // 1) 焦点在输入框 / 文本域 / 可编辑区时不处理（聊天与调整输入框优先）；
  // 2) 已有别的 modal 打开时不处理（设置面板自己会关）；
  // 3) 别的处理器已 preventDefault 时不处理。
  useEffect(() => {
    if (!open) {
      return undefined
    }
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key !== 'Escape' || event.defaultPrevented) {
        return
      }
      const target = event.target
      if (
        target instanceof HTMLElement &&
        (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))
      ) {
        return
      }
      if (document.querySelector('[role="dialog"][aria-modal="true"]:not([data-team-drawer])') !== null) {
        return
      }
      teamStore.closeLogs()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [open])

  if (!open) {
    return null
  }

  return (
    <aside
      className="ds-team-drawer ds-logs-drawer"
      data-team-drawer="logs"
      data-testid="tool-logs-drawer"
      data-drawer-scope="panel-body"
      role="dialog"
      aria-modal="true"
      aria-label={t('team.toolLogsAria')}
    >
      <header className="ds-drawer-head">
        <span className="ds-drawer-title">
          <span className="ds-drawer-title-main">{t('team.toolLogs')}</span>
          <span className="ds-drawer-title-sub">{t('team.logsCount', { count: logs.length })}</span>
        </span>
        <div className="ds-logs-filters">
          <button
            type="button"
            className={`ds-team-btn ds-team-btn--sm${filter === 'all' ? ' is-active' : ''}`}
            onClick={() => {
              teamStore.setLogsFilter('all')
            }}
          >
            {t('roles.all')}
          </button>
          <button
            type="button"
            className={`ds-team-btn ds-team-btn--sm${filter === 'error' ? ' is-active' : ''}`}
            onClick={() => {
              teamStore.setLogsFilter('error')
            }}
          >
            {t('team.logsErrors')}
          </button>
          <select
            aria-label={t('team.logsRoleFilter')}
            className="ds-logs-select"
            value={role ?? ''}
            onChange={(event) => {
              const next = event.target.value
              teamStore.setLogsRole(next.length > 0 ? (next as RoleId) : null)
            }}
          >
            <option value="">{t('team.byRole')}</option>
            {ROLE_IDS.map((item) => (
              <option key={item} value={item}>
                @{item}
              </option>
            ))}
          </select>
        </div>
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--sm"
          onClick={() => {
            teamStore.clearToolLogs()
          }}
        >
          {t('team.clear')}
        </button>
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--sm"
          aria-label={t('team.backToOverview')}
          data-testid="close-tool-logs"
          onClick={() => {
            teamStore.closeLogs()
            teamStore.setTab('overview')
          }}
        >
          ← {t('team.backToOverview')}
        </button>
      </header>

      <div className="ds-drawer-body ds-logs-body">
        {filtered.length === 0 ? (
          <div className="ds-team-empty" data-team-empty="logs">
            <span className="ds-team-empty-title">{t('team.logsEmpty')}</span>
            <span>{t('team.logsEmptyHint')}</span>
          </div>
        ) : (
          <ol className="ds-log-list">
            {filtered.map((log) => (
              <li key={log.id} className={`ds-log-row ${statusClass(log.status)}`} data-log-id={log.id}>
                <details>
                  <summary className="ds-log-summary">
                    <span className={`ds-log-dot ds-log-dot--${log.status}`} aria-hidden="true" />
                    <span className="ds-log-line">{formatToolLogLine(log)}</span>
                  </summary>
                  <div className="ds-log-detail">
                    <div className="ds-log-detail-key">{t('team.args')}</div>
                    <pre>{formatJsonDetail(log.args ?? {})}</pre>
                    {log.resultSummary !== null ? (
                      <>
                        <div className="ds-log-detail-key">{t('team.result')}</div>
                        <pre>{formatJsonDetail(log.resultSummary)}</pre>
                      </>
                    ) : null}
                    {log.errorCode !== null ? (
                      <div className="ds-log-error-code">
                        {t('team.errorCode', { code: log.errorCode })}
                      </div>
                    ) : null}
                  </div>
                </details>
              </li>
            ))}
          </ol>
        )}
      </div>
    </aside>
  )
}
