/**
 * 面板内双抽屉（P4-05 / OD-03）。
 *
 * - `CardDetailDrawer`：z-30，评论与回执（图文 steer）+ 运行详情（分支/锚点/所有权）；
 * - `ToolLogsDrawer`：z-40，单行摘要 + 可展开结构化 JSON；
 * - 两者均为 `position: absolute`，限死在 TeamPanel 的 `position: relative`
 *   body 内（父级 `overflow: hidden`），不使用 fixed，因此永远不会盖住
 *   36px TitleBar 右侧 138px 原生窗口控件。
 */

import { useMemo } from 'react'
import type { JSX } from 'react'
import RoleAvatar from '@/components/sprites/RoleAvatar'
import { ROLE_SPRITES } from '@/components/sprites/spriteData'
import { ROLE_IDS } from '@/types/swarm'
import type { RoleId } from '@/types/swarm'
import SteerComposer from './SteerComposer'
import type { SteerPayload } from './steerTypes'
import {
  BOARD_COLUMN_LABELS,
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

const ANCHOR_LABELS: Record<string, string> = {
  fresh: '新鲜（已校验）',
  stale: '过期（需重读）',
  missing: '文件缺失',
  unknown: '未知',
}

function anchorLabel(status: string): string {
  return ANCHOR_LABELS[status] ?? status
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
        <div className="ds-sec-label">任务目标</div>
        <p>{card.summary.length > 0 ? card.summary : '（卡片未填写摘要）'}</p>
      </section>

      <div className="ds-sec-label">评论与回执</div>
      <ol className="ds-comment-timeline">
        {rejection !== null ? (
          <li className="ds-comment ds-comment--system">
            <span className="ds-comment-author">@verifier</span>
            <span className="ds-comment-body">打回原因：{rejection}</span>
          </li>
        ) : null}
        {card.blockedReason !== null ? (
          <li className="ds-comment ds-comment--system">
            <span className="ds-comment-author">@system</span>
            <span className="ds-comment-body">阻塞：{card.blockedReason}</span>
          </li>
        ) : null}
        {comments.map((comment) => (
          <li key={comment.id} className="ds-comment" data-comment-delivery={comment.delivery}>
            <span className="ds-comment-author">@{comment.author}</span>
            <span className="ds-comment-time">{formatClock(comment.at)}</span>
            <span className="ds-comment-body">{comment.body.length > 0 ? comment.body : '（仅图片）'}</span>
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
              {comment.delivery === 'queued' ? '已入 steer 队列' : '本地时间线（未投递）'}
            </span>
          </li>
        ))}
        {comments.length === 0 && rejection === null && card.blockedReason === null ? (
          <li className="ds-comment-empty">还没有评论；在下方输入即可实时 steer 该卡片角色。</li>
        ) : null}
      </ol>

      <SteerComposer
        placeholder={`评论 ${card.id} 并实时 steer @${card.role}`}
        onSend={send}
      />
    </div>
  )
}

function CardRunDetails({ card, logs }: { card: TeamCardView; logs: ToolLogView[] }): JSX.Element {
  const cardLogs = useMemo(() => logs.filter((log) => log.cardId === card.id).slice(0, 5), [logs, card.id])

  return (
    <div className="ds-card-drawer-pane" data-drawer-pane="run">
      <div className="ds-run-grid">
        <div>
          <span className="ds-run-key">状态</span>
          <span className="ds-run-value">{BOARD_COLUMN_LABELS[card.column]}</span>
        </div>
        <div>
          <span className="ds-run-key">角色与波次</span>
          <span className="ds-run-value">
            @{card.role} · Wave {card.wave}
          </span>
        </div>
        <div>
          <span className="ds-run-key">工作分支</span>
          <span className="ds-run-value ds-run-branch" title={card.worktreeBranch ?? ''}>
            {card.worktreeBranch ?? '—'}
          </span>
        </div>
        <div>
          <span className="ds-run-key">尝试 / 打回</span>
          <span className="ds-run-value">
            {card.attempts} / {card.rejections}
          </span>
        </div>
      </div>

      <div className="ds-sec-label">工作区锚点</div>
      <div className="ds-anchor-row">
        <span className={`ds-anchor-dot ds-anchor-${card.evidenceStatus}`} aria-hidden="true" />
        <span>锚点状态：{anchorLabel(card.evidenceStatus)}</span>
        <span className="ds-anchor-sha">
          base {shortSha(card.baseCommit)} → head {shortSha(card.headCommit)}
        </span>
      </div>

      <div className="ds-sec-label">文件所有权 ownership</div>
      <div className="ds-ownership">
        {card.ownership.length === 0 ? (
          <span className="ds-ownership-empty">未声明 ownership</span>
        ) : (
          card.ownership.map((path) => (
            <code key={path} className="ds-ownership-tag">
              {path}
            </code>
          ))
        )}
      </div>

      {card.blockedReason !== null ? (
        <div className="ds-warning-box">阻塞原因：{card.blockedReason}</div>
      ) : null}
      {card.lastRejectionReason !== null ? (
        <div className="ds-warning-box">最近打回：{card.lastRejectionReason}</div>
      ) : null}

      <div className="ds-sec-label">执行摘要</div>
      <p className="ds-run-summary">{card.summary.length > 0 ? card.summary : '（暂无摘要）'}</p>

      <div className="ds-sec-label">实时 Tail 输出</div>
      {cardLogs.length === 0 ? (
        <p className="ds-tail-empty">该卡片还没有工具调用记录。</p>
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
          worktree: {card.worktreePath}
        </p>
      ) : null}
    </div>
  )
}

export interface CardDetailDrawerProps {
  onSteer?: (payload: SteerPayload) => Promise<void> | void
}

export function CardDetailDrawer({ onSteer }: CardDetailDrawerProps): JSX.Element | null {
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
      aria-label={`任务卡 ${card.id} 详情`}
    >
      <header className="ds-drawer-head">
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--icon"
          aria-label="返回看板"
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
            #{card.id} · @{card.role} · {ROLE_SPRITES[card.role].name}
          </span>
        </div>
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--sm"
          onClick={() => {
            teamStore.openLogs(card.role)
          }}
        >
          Tool Logs
        </button>
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--sm"
          disabled
          title="删除卡片端点尚未接入；接入后由会话调度器执行"
        >
          删除
        </button>
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--icon"
          aria-label="关闭卡片详情"
          onClick={() => {
            teamStore.closeCard()
          }}
        >
          ×
        </button>
      </header>

      <div className="ds-drawer-tabs" role="tablist" aria-label="卡片详情页签">
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'comments'}
          className={tab === 'comments' ? 'is-active' : ''}
          onClick={() => {
            teamStore.setCardDrawerTab('comments')
          }}
        >
          评论与回执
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
          运行详情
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

  if (!open) {
    return null
  }

  return (
    <aside
      className="ds-team-drawer ds-logs-drawer"
      data-team-drawer="logs"
      data-drawer-scope="panel-body"
      role="dialog"
      aria-modal="true"
      aria-label="工具调用日志"
    >
      <header className="ds-drawer-head">
        <span className="ds-drawer-title">
          <span className="ds-drawer-title-main">Tool Logs</span>
          <span className="ds-drawer-title-sub">{logs.length} 条 · 单行摘要</span>
        </span>
        <div className="ds-logs-filters">
          <button
            type="button"
            className={`ds-team-btn ds-team-btn--sm${filter === 'all' ? ' is-active' : ''}`}
            onClick={() => {
              teamStore.setLogsFilter('all')
            }}
          >
            全部
          </button>
          <button
            type="button"
            className={`ds-team-btn ds-team-btn--sm${filter === 'error' ? ' is-active' : ''}`}
            onClick={() => {
              teamStore.setLogsFilter('error')
            }}
          >
            仅异常
          </button>
          <select
            aria-label="按角色筛选工具日志"
            className="ds-logs-select"
            value={role ?? ''}
            onChange={(event) => {
              const next = event.target.value
              teamStore.setLogsRole(next.length > 0 ? (next as RoleId) : null)
            }}
          >
            <option value="">按角色</option>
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
          清空
        </button>
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--icon"
          aria-label="关闭工具日志"
          onClick={() => {
            teamStore.closeLogs()
          }}
        >
          ×
        </button>
      </header>

      <div className="ds-drawer-body ds-logs-body">
        {filtered.length === 0 ? (
          <div className="ds-team-empty" data-team-empty="logs">
            <span className="ds-team-empty-title">暂无工具调用</span>
            <span>Worker 触发 read_file / run_command 等工具后会实时出现在这里。</span>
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
                    <div className="ds-log-detail-key">参数</div>
                    <pre>{formatJsonDetail(log.args ?? {})}</pre>
                    {log.resultSummary !== null ? (
                      <>
                        <div className="ds-log-detail-key">结果</div>
                        <pre>{formatJsonDetail(log.resultSummary)}</pre>
                      </>
                    ) : null}
                    {log.errorCode !== null ? (
                      <div className="ds-log-error-code">error_code: {log.errorCode}</div>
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
