/**
 * 同项目多 Swarm 会话列表（03 §2.2-2）：
 * 新建大按钮 + 全部/进行中/阻塞筛选行 + 状态徽章 + `wt:`/`ro:` 分支标签 +
 * 归档折叠 + 每行 Fork 入口。
 *
 * 只读 `sessions` 真实字段；归档折叠默认收起，避免活跃列表被历史淹没。
 * 筛选计数与列表都由 `sessionFilter` 从真实会话状态算出，不补占位数字。
 */

import { useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { SwarmSession } from '@/types/swarm'
import { sessionBranchChip, sessionStatus, useRelativeLabel } from './format'
import {
  SESSION_FILTERS,
  applySessionFilter,
  sessionFilterCounts,
  type SessionFilter,
} from './sessionFilter'

export interface SessionListProps {
  sessions: SwarmSession[]
  archivedSessions: SwarmSession[]
  activeSessionId: string | null
  loading: boolean
  /** 一键新建进行中：按钮置灰，防止连点。 */
  creating?: boolean
  onSelect: (sessionId: string) => void
  onFork: (sessionId: string) => void
  /** 点一下即建。 */
  onNewSession: () => void
  /** 高级新建（指定标题/隔离方式）；右键「新建对话」或 Ctrl+Shift+N 触发。 */
  onNewSessionAdvanced?: () => void
  /** 没有项目时新建入口置灰（弹窗无项目可用）。 */
  newSessionDisabled?: boolean
  /** 当前会话的 agent_mode：非 null 时在「对话」标题行显示模式 chip。 */
  activeAgentMode?: 'chat' | 'collab' | null
  /** 点击模式 chip：对当前会话 PATCH 到另一模式（不自动改其他会话）。 */
  onToggleAgentMode?: () => void
  /** 受控筛选：传了就以它为准，否则用组件内部状态。 */
  filter?: SessionFilter
  onFilterChange?: (filter: SessionFilter) => void
}

function SessionRow({
  session,
  active,
  onSelect,
  onFork,
}: {
  session: SwarmSession
  active: boolean
  onSelect: (sessionId: string) => void
  onFork: (sessionId: string) => void
}): JSX.Element {
  const t = useT()
  const timeLabel = useRelativeLabel()
  const status = sessionStatus(session.status)
  const branch = sessionBranchChip(session)
  const stale = session.stale_anchor_count ?? 0
  // B-A3：只显示后端真实聚合的进度；total 为 0（或字段缺失）时整块不渲染。
  const cards = session.cards ?? null
  const cardsVisible = cards !== null && cards.total > 0
  return (
    <div
      className={`ds-session-row${active ? ' is-active' : ''}`}
      data-status={status.tone}
      data-testid="session-row"
    >
      <button
        type="button"
        className="ds-session-item"
        onClick={() => {
          onSelect(session.id)
        }}
        aria-current={active ? 'true' : undefined}
      >
        <span className="ds-session-head">
          <span className="ds-session-title" title={session.title}>
            {session.title.length > 0 ? session.title : t('chat.untitled')}
          </span>
          <span className="ds-session-time">{timeLabel(session.updated_at)}</span>
        </span>
        <span className="ds-session-meta">
          <span className="ds-status-badge" data-status={status.tone}>
            <span className="ds-status-dot" aria-hidden="true" />
            {t(status.key)}
          </span>
          <span className="ds-chip" title={t('sidebar.currentBranch')}>
            {t(branch.key, branch.vars)}
          </span>
          {cardsVisible ? (
            <span className="ds-chip" data-testid="session-task-count">
              {t('sidebar.tasks', { done: cards.done, total: cards.total })}
            </span>
          ) : null}
          {stale > 0 ? (
            <span className="ds-stale-dot" title={t('context.changed', { count: stale })}>
              {t('context.changed', { count: stale })}
            </span>
          ) : null}
        </span>
      </button>
      <button
        type="button"
        className="ds-session-fork"
        title={t('sidebar.copyChatHint')}
        aria-label={t('sidebar.copyChatAria', { title: session.title })}
        onClick={() => {
          onFork(session.id)
        }}
        data-testid="fork-session"
      >
        {t('sidebar.copyChat')}
      </button>
    </div>
  )
}

export default function SessionList({
  sessions,
  archivedSessions,
  activeSessionId,
  loading,
  creating = false,
  onSelect,
  onFork,
  onNewSession,
  onNewSessionAdvanced,
  newSessionDisabled = false,
  activeAgentMode = null,
  onToggleAgentMode,
  filter,
  onFilterChange,
}: SessionListProps): JSX.Element {
  const t = useT()
  const [archivedOpen, setArchivedOpen] = useState(false)
  const [innerFilter, setInnerFilter] = useState<SessionFilter>('all')
  const activeFilter = filter ?? innerFilter
  const changeFilter = (next: SessionFilter): void => {
    if (filter === undefined) {
      setInnerFilter(next)
    }
    onFilterChange?.(next)
  }
  const counts = sessionFilterCounts(sessions)
  const visibleSessions = applySessionFilter(sessions, activeFilter)
  // 大按钮走「高级新建」弹窗；没注入弹窗回调时才退回到点一下即建。
  const openNewDialog = onNewSessionAdvanced ?? onNewSession

  return (
    <section className="ds-left-section ds-left-grow" data-testid="session-list">
      <button
        type="button"
        className="ds-new-session-lg"
        onClick={openNewDialog}
        disabled={creating || newSessionDisabled}
        data-testid="new-session-lg"
      >
        <span className="ds-new-session-lg-plus" aria-hidden="true">
          +
        </span>
        {t('empty.newChat')}
      </button>

      <div
        className="ds-session-filters"
        role="group"
        aria-label={t('sidebar.filter.label')}
        data-testid="session-filters"
      >
        {SESSION_FILTERS.map((id) => (
          <button
            key={id}
            type="button"
            className="ds-filter-chip"
            aria-pressed={activeFilter === id}
            onClick={() => {
              changeFilter(id)
            }}
            data-testid={`session-filter-${id}`}
          >
            {t(`sidebar.filter.${id}`)}
            <b>{counts[id]}</b>
          </button>
        ))}
      </div>

      <div className="ds-sec-label">
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 'var(--sp-2)' }}>
          <span>
            {t('nav.chats')} <b>{visibleSessions.length}</b>
          </span>
          {activeAgentMode !== null ? (
            <button
              type="button"
              className="ds-chip"
              title={t('mode.sessionChipHint')}
              onClick={onToggleAgentMode}
              disabled={onToggleAgentMode === undefined}
              data-testid="session-mode-chip"
              data-agent-mode={activeAgentMode}
            >
              {t(activeAgentMode === 'collab' ? 'mode.dev' : 'mode.normal')}
            </button>
          ) : null}
        </span>
        <button
          type="button"
          className="ds-new-session"
          onClick={onNewSession}
          disabled={creating}
          title={t('newsession.advancedShortcut')}
          onContextMenu={(event) => {
            // Right click = advanced new session, so mouse users can find it too.
            if (onNewSessionAdvanced !== undefined) {
              event.preventDefault()
              onNewSessionAdvanced()
            }
          }}
          data-testid="new-session"
        >
          {t('empty.newChat')}
        </button>
      </div>

      {loading ? <p className="ds-muted">{t('sidebar.readingChats')}</p> : null}

      {!loading && sessions.length === 0 ? (
        <div className="ds-empty">
          <span className="ds-empty-title">{t('empty.noChats')}</span>
          <button type="button" className="ds-btn-primary ds-btn-sm" onClick={onNewSession}>
            {t('empty.newChat')}
          </button>
        </div>
      ) : null}

      {!loading && sessions.length > 0 && visibleSessions.length === 0 ? (
        <div className="ds-empty" data-testid="filter-empty">
          <span className="ds-empty-title">{t('sidebar.filter.empty')}</span>
          <button
            type="button"
            className="ds-btn-primary ds-btn-sm"
            onClick={() => {
              changeFilter('all')
            }}
            data-testid="filter-reset"
          >
            {t('sidebar.filter.reset')}
          </button>
        </div>
      ) : null}

      <div className="ds-session-list" role="list">
        {visibleSessions.map((session) => (
          <SessionRow
            key={session.id}
            session={session}
            active={session.id === activeSessionId}
            onSelect={onSelect}
            onFork={onFork}
          />
        ))}
      </div>

      {archivedSessions.length > 0 ? (
        <div className="ds-archived">
          <button
            type="button"
            className="ds-archived-toggle"
            aria-expanded={archivedOpen}
            onClick={() => {
              setArchivedOpen((open) => !open)
            }}
          >
            {t('sidebar.archived', { count: archivedSessions.length })} {archivedOpen ? '▾' : '▸'}
          </button>
          {archivedOpen ? (
            <div className="ds-session-list" role="list" data-testid="archived-list">
              {archivedSessions.map((session) => (
                <SessionRow
                  key={session.id}
                  session={session}
                  active={session.id === activeSessionId}
                  onSelect={onSelect}
                  onFork={onFork}
                />
              ))}
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}
