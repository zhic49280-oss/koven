/**
 * 同项目多 Swarm 会话列表（03 §2.2-2）：
 * 状态徽章 + `wt:`/`ro:` 分支标签 + 归档折叠 + 每行 Fork 入口。
 *
 * 只读 `sessions` 真实字段；归档折叠默认收起，避免活跃列表被历史淹没。
 */

import { useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { SwarmSession } from '@/types/swarm'
import { sessionBranchChip, sessionStatus, useRelativeLabel } from './format'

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
}: SessionListProps): JSX.Element {
  const t = useT()
  const [archivedOpen, setArchivedOpen] = useState(false)

  return (
    <section className="ds-left-section ds-left-grow" data-testid="session-list">
      <div className="ds-sec-label">
        <span>
          {t('nav.chats')} <b>{sessions.length}</b>
        </span>
        <button
          type="button"
          className="ds-new-session"
          onClick={onNewSession}
          disabled={creating}
          title={t('newsession.advancedShortcut')}
          onContextMenu={(event) => {
            // 右键 = 高级新建：不额外做一个不可发现的菜单项，鼠标党也能找到。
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

      <div className="ds-session-list" role="list">
        {sessions.map((session) => (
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
