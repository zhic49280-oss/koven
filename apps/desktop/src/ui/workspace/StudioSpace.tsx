/**
 * Studio space — `#space-studio` from `docs/ui-redesign/koven-workspace.html`.
 *
 * Three columns exactly as the mock: `.project-nav` (248px) · `.stream`
 * (mainline + composer) · `.live-rail` (现场, 320px), plus the four wide views
 * that replace the middle/rail columns when `data-view` is not `chat`.
 *
 * Data: `workspaceStore` for the session slices, `teamStore` for cards / members
 * / activity / tool logs / merge queue. This component re-reads the snapshot when
 * the active session changes and feeds both stores, because the studio is the
 * only place that needs the derived card tree.
 *
 * Writes go through the existing APIs only: `createSwarmSession`,
 * `sessionActions`, `steer` (decision answers) and `mergeSession` + confirmation.
 */

import { useCallback, useEffect, useMemo, useState } from 'react'
import Portrait from './Portrait'
import type { JSX } from 'react'
import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { fetchSessionSnapshot, mergeSession } from '@/api/client'
import { useModals } from '@/ui/states'
import { ContextMenu, buildContextMenu } from '@/ui/desktop'
import type { MenuItem } from '@/ui/desktop'
import { BulkSessionsBoundary } from '@/ui/boundary'
import type { BulkSessionItem } from '@/ui/boundary'
import { draftOf, setDraft } from '@/lib/chat/drafts'
import type { DraftMap } from '@/lib/chat/drafts'
import type { SlashLine } from '@/lib/chat/slash'
import { roleKey } from '@/lib/chat/roles'
import { buildQuickSessionInput, createSwarmSession } from '@/api/sidebar'
import { patchSessionModel } from '@/api/chat'
import { afterUserTurn, reloadSnapshot, steerActiveRun } from '@/lib/workspace/sessionActions'
import { settingsStore } from '@/stores/settingsStore'
import { composerModelStore } from '@/stores/composerModelStore'
import {
  selectMergeQueue,
  selectTeamActivities,
  selectTeamCards,
  selectTeamMembers,
  selectToolLogs,
  teamStore,
  useTeam,
} from '@/stores/teamStore'
import type { TeamMemberView } from '@/stores/teamStore'
import {
  selectActiveProjectId,
  selectActiveSession,
  selectActiveSessionId,
  selectBoard,
  selectMessages,
  selectProjects,
  selectRuns,
  selectSessions,
  useWorkspace,
  workspaceStore,
} from '@/stores/workspaceStore'
import type { BoardMessage, SwarmSession } from '@/types/swarm'
import Composer from './Composer'
import Mainline from './Mainline'
import { BoardView, DiffView, MergeView, TimelineView } from './WideViews'
import {
  activeRunOf,
  activityVerbKey,
  ageLabel,
  clockLabel,
  idleMembers,
  latestRunOf,
  lastHandoff,
  memberElapsed,
  phaseKey,
  presenceClass,
  shortId,
  summarizeTurns,
  workingMembers,
} from './model'

export type StudioView = 'chat' | 'board' | 'timeline' | 'merge' | 'diff'

export interface StudioSpaceProps {
  active: boolean
  reportError: (message: string) => void
  /** Palette asks for a specific view; changes only when the value changes. */
  requestedView?: StudioView | null
}

const VIEWS: ReadonlyArray<{ id: StudioView; labelKey: MessageKey; icon: JSX.Element }> = [
  {
    id: 'chat',
    labelKey: 'studio.nav.view.mainline',
    icon: (
      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
        <path d="M2.5 3.5h11v7h-6l-3 2.5v-2.5h-2z" />
      </svg>
    ),
  },
  {
    id: 'board',
    labelKey: 'studio.nav.view.board',
    icon: (
      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
        <rect x="2.5" y="3" width="3.4" height="10" rx="1" />
        <rect x="6.3" y="3" width="3.4" height="6.4" rx="1" />
        <rect x="10.1" y="3" width="3.4" height="8.4" rx="1" />
      </svg>
    ),
  },
  {
    id: 'timeline',
    labelKey: 'studio.nav.view.timeline',
    icon: (
      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
        <circle cx="8" cy="8" r="5.8" />
        <path d="M8 4.6V8l2.4 1.4" />
      </svg>
    ),
  },
  {
    id: 'merge',
    labelKey: 'studio.nav.view.merge',
    icon: (
      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
        <circle cx="4.6" cy="3.6" r="1.7" />
        <circle cx="4.6" cy="12.4" r="1.7" />
        <circle cx="11.4" cy="8" r="1.7" />
        <path d="M4.6 5.3v5.4M6.3 8h3.4" />
      </svg>
    ),
  },
]

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function sessionSub(session: SwarmSession, t: (key: MessageKey, vars?: Record<string, string | number>) => string): string {
  const cards = session.cards
  if (cards !== undefined && cards !== null) {
    return t('studio.session.progress', { done: cards.done, total: cards.total })
  }
  return clockLabel(session.updated_at)
}

export default function StudioSpace({
  active,
  reportError,
  requestedView = null,
}: StudioSpaceProps): JSX.Element {
  const { t } = useI18n()

  const projects = useWorkspace(selectProjects)
  const activeProjectId = useWorkspace(selectActiveProjectId)
  const sessions = useWorkspace(selectSessions)
  const activeSessionId = useWorkspace(selectActiveSessionId)
  const activeSession = useWorkspace(selectActiveSession)
  const messages = useWorkspace(selectMessages)
  const board = useWorkspace(selectBoard)
  const runs = useWorkspace(selectRuns)

  const cards = useTeam(selectTeamCards)
  const members = useTeam(selectTeamMembers)
  const activities = useTeam(selectTeamActivities)
  const toolLogs = useTeam(selectToolLogs)
  const mergeQueue = useTeam(selectMergeQueue)

  const [view, setView] = useState<StudioView>('chat')

  useEffect(() => {
    if (requestedView !== null) {
      setView(requestedView)
    }
  }, [requestedView])
  const [railOpen, setRailOpen] = useState(false)
  const [roleFilter, setRoleFilter] = useState<string>('all')
  const [logsOpen, setLogsOpen] = useState(false)
  const [drafts, setDrafts] = useState<DraftMap>({})
  const [pendingText, setPendingText] = useState<string | null>(null)
  const [commandLines, setCommandLines] = useState<Record<string, SlashLine[]>>({})
  const [creating, setCreating] = useState(false)
  const [bulkMode, setBulkMode] = useState(false)
  const modals = useModals()
  const [sessionMenu, setSessionMenu] = useState<{ x: number; y: number; id: string; name: string } | null>(null)

  const project = projects.find((item) => item.id === activeProjectId) ?? null
  const activeRun = activeRunOf(runs)
  const latestRun = latestRunOf(runs)
  const streamRun = activeRun ?? latestRun
  const summary = useMemo(() => summarizeTurns(messages, null), [messages])
  const localLines = commandLines[activeSessionId ?? '__none__'] ?? []
  const handoff = useMemo(() => lastHandoff(activities), [activities])
  const working = workingMembers(members)
  const idle = idleMembers(members)
  const canMerge = activeSessionId !== null && streamRun !== null

  // Studio is the only consumer of the derived card tree: re-read the snapshot
  // when the session changes and hand it to both stores.
  useEffect(() => {
    if (activeSessionId === null) {
      return
    }
    let alive = true
    void fetchSessionSnapshot(activeSessionId, 0)
      .then((snapshot) => {
        if (!alive) {
          return
        }
        workspaceStore.hydrateSnapshot(snapshot)
        teamStore.hydrateSnapshot(snapshot)
      })
      .catch((error: unknown) => {
        if (alive) {
          reportError(t('ws.studio.loadFailed', { message: errorText(error) }))
        }
      })
    return () => {
      alive = false
    }
  }, [activeSessionId, reportError, t])

  useEffect(() => {
    setPendingText(null)
  }, [messages.length])

  const report = useCallback(
    (error: unknown): void => {
      reportError(t('solo.error', { message: errorText(error) }))
    },
    [reportError, t]
  )

  const handleNewSession = useCallback((): void => {
    if (creating || project === null) {
      if (project === null) {
        reportError(t('solo.new.noProject'))
      }
      return
    }
    setCreating(true)
    void (async () => {
      try {
        const created = await createSwarmSession(
          project.id,
          buildQuickSessionInput(project, t('chat.untitled'), 'collab')
        )
        const current = workspaceStore.getState()
        workspaceStore.setSessions([created, ...current.sessions.filter((item) => item.id !== created.id)])
        workspaceStore.setActiveSession(created.id)
        // 新会话没有模型：把输入区里先选的模型写进刚建好的会话，再拉快照回显。
        const pendingModel = composerModelStore.getSnapshot().choice
        if (pendingModel !== null) {
          try {
            await patchSessionModel(created.id, pendingModel.providerId, pendingModel.model)
          } catch (error) {
            report(error)
          }
        }
        await reloadSnapshot(created.id)
      } catch (error) {
        report(error)
      } finally {
        setCreating(false)
      }
    })()
  }, [creating, project, report, reportError, t])

  const handleSelectSession = useCallback(
    (sessionId: string): void => {
      if (sessionId === activeSessionId) {
        return
      }
      workspaceStore.setActiveSession(sessionId)
      setView('chat')
      void reloadSnapshot(sessionId).catch(report)
    },
    [activeSessionId, report]
  )

  const bulkItems = useMemo<BulkSessionItem[]>(
    () =>
      sessions.map((session) => ({
        id: session.id,
        title: session.title.length > 0 ? session.title : t('chat.untitled'),
        meta: shortId(session.id),
        // Only the session that is actually running cannot be selected.
        running: activeRun !== null && session.id === activeSessionId,
      })),
    [activeRun, activeSessionId, sessions, t]
  )

  // A bulk request only finished for real for this id: drop it from the store
  // (the boundary own row is already gone; a failed row stays in both).
  const handleBulkProcessed = useCallback((id: string): void => {
    const current = workspaceStore.getState()
    const next = current.sessions.filter((session) => session.id !== id)
    workspaceStore.setSessions(next)
    if (current.activeSessionId === id) {
      workspaceStore.setActiveSession(next[0]?.id ?? null)
    }
  }, [])

  const handleStop = useCallback((): void => {
    if (activeSessionId === null || activeRun === null) {
      return
    }
    modals.openInterrupt({
      sessionId: activeSessionId,
      runId: activeRun.id,
      runningCount: 1,
      onStopped: () => {
        void reloadSnapshot(activeSessionId).catch(report)
      },
    })
  }, [activeRun, activeSessionId, modals, report])

  const handleSteer = useCallback(
    async (text: string): Promise<void> => {
      if (activeSessionId === null) {
        return
      }
      try {
        const delivered = await steerActiveRun(activeSessionId, text)
        if (!delivered) {
          reportError(t('chat.steerNoActive'))
        }
      } catch (error) {
        report(error)
      }
    },
    [activeSessionId, report, reportError, t]
  )

  const handleAnswer = useCallback(
    (_question: BoardMessage, answer: string): void => {
      const sessionId = workspaceStore.getState().activeSessionId
      const text = answer.trim()
      if (sessionId === null || text.length === 0) {
        return
      }
      void (async () => {
        try {
          const delivered = await steerActiveRun(sessionId, text)
          if (!delivered) {
            reportError(t('chat.steerNoActive'))
          }
          await reloadSnapshot(sessionId)
        } catch (error) {
          report(error)
        }
      })()
    },
    [report, reportError, t]
  )

  const runMerge = useCallback(
    async (): Promise<void> => {
      if (activeSessionId === null || streamRun === null) {
        return
      }
      await mergeSession(activeSessionId, streamRun.id)
      await reloadSnapshot(activeSessionId)
      setView('merge')
    },
    [activeSessionId, report, streamRun]
  )

  const viewCount = (id: StudioView): number | null => {
    if (id === 'chat') {
      return messages.length
    }
    if (id === 'board') {
      return cards.length
    }
    if (id === 'merge') {
      return mergeQueue.length
    }
    return null
  }

  return (
    <section
      className={`space${active ? ' is-active' : ''}`}
      id="space-studio"
      aria-label={t('studio.nav.aria')}
      data-space="studio"
      data-studio-nav="true"
      data-testid="workspace-studio"
    >
      <nav className="project-nav" aria-label={t('studio.nav.aria')}>
        <div className="proj-head">
          <Portrait role="architect" size="s28" />
          <button type="button" className="txt" style={{ textAlign: 'left' }}>
            <span className="name">{project?.name ?? t('app.noProject')}</span>
            <span className="path">
              {t('studio.nav.projectMeta', {
                branch: project?.default_base_branch ?? t('studio.nav.defaultWorkspace'),
                count: sessions.length,
              })}
            </span>
          </button>
          <button
            type="button"
            className="more"
            aria-label={t('studio.nav.projectMenu')}
            data-wired="false"
            disabled
          >
            <svg width="14" height="14" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
              <circle cx="3" cy="8" r="1.2" />
              <circle cx="8" cy="8" r="1.2" />
              <circle cx="13" cy="8" r="1.2" />
            </svg>
          </button>
        </div>

        <div className="nav-label">
          <span>{t('studio.nav.sessions')}</span>
          <button
            type="button"
            aria-label={t('studio.nav.bulk')}
            title={t('studio.nav.bulk')}
            data-testid="workspace-session-bulk"
            onClick={() => {
              setBulkMode(true)
            }}
          >
            {t('studio.nav.bulk')}
          </button>
          <button type="button" aria-label={t('studio.nav.newSession')} onClick={handleNewSession}>
            ＋
          </button>
        </div>
        {bulkMode ? (
          <BulkSessionsBoundary
            variant="nav"
            initialSelecting
            items={bulkItems}
            onExit={() => {
              setBulkMode(false)
            }}
            onProcessed={handleBulkProcessed}
          />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 1 }} data-testid="workspace-session-list">
            {sessions.map((session) => (
              <button
                type="button"
                key={session.id}
                className="sess"
                aria-current={session.id === activeSessionId ? 'true' : undefined}
                onClick={() => {
                  handleSelectSession(session.id)
                }}
                onContextMenu={(event) => {
                  event.preventDefault()
                  setSessionMenu({
                    x: event.clientX,
                    y: event.clientY,
                    id: session.id,
                    name: session.title.length > 0 ? session.title : t('chat.untitled'),
                  })
                }}
              >
                <span className="t">{session.title.length > 0 ? session.title : t('chat.untitled')}</span>
                <span className="id">{shortId(session.id)}</span>
                <span className="sub">
                  <i className="dot" aria-hidden="true" />
                  {sessionSub(session, t)}
                </span>
              </button>
            ))}
          </div>
        )}
        <ContextMenu
          open={sessionMenu !== null}
          x={sessionMenu?.x ?? 0}
          y={sessionMenu?.y ?? 0}
          menu={sessionMenu === null ? null : buildContextMenu('session', sessionMenu.name)}
          onClose={() => {
            setSessionMenu(null)
          }}
          onSelect={(item: MenuItem) => {
            const target = sessionMenu
            setSessionMenu(null)
            if (target === null || item.kind !== 'item') {
              return
            }
            if (item.id === 'session.copyId') {
              void navigator.clipboard?.writeText(target.id)
            }
            if (item.id === 'session.delete') {
              modals.openDeleteSession({
                sessionId: target.id,
                name: target.name,
                onDeleted: (deletedId) => {
                  const next = sessions.filter((session) => session.id !== deletedId)
                  workspaceStore.setSessions(next)
                  if (activeSessionId === deletedId) {
                    workspaceStore.setActiveSession(next[0]?.id ?? null)
                  }
                },
              })
            }
          }}
        />
        <button type="button" className="new-sess" disabled={creating} onClick={handleNewSession}>
          <span>＋</span>
          <span>{t('studio.nav.newSession')}</span>
        </button>

        <div className="nav-group">
          <div className="nav-label">
            <span>{t('studio.nav.views')}</span>
          </div>
          {VIEWS.map((item) => {
            const count = viewCount(item.id)
            return (
              <button
                type="button"
                key={item.id}
                className="nav-item"
                aria-current={view === item.id ? 'page' : undefined}
                data-view-target={item.id}
                onClick={() => {
                  setView(item.id)
                  if (item.id !== 'chat') {
                    setRailOpen(false)
                  }
                }}
              >
                {item.icon}
                <span>{t(item.labelKey)}</span>
                {count === null ? null : (
                  <span className={`count${item.id === 'merge' && count > 0 ? ' hot' : ''}`}>{count}</span>
                )}
              </button>
            )
          })}
        </div>

        <div className="nav-group">
          <div className="nav-label">
            <span>{t('studio.nav.team')}</span>
            <button
              type="button"
              onClick={() => {
                settingsStore.open('roles')
              }}
            >
              {t('app.sources.manage')}
            </button>
          </div>
          <div className="team-row">
            <div className="stack">
              {members.slice(0, 4).map((member) => (
                <Portrait key={member.role} role={member.role} size="s24" />
              ))}
            </div>
            <div className="meta">
              <b>{t('studio.nav.members', { count: members.length })}</b>
              {t('studio.nav.idle', { count: idle.length })}
            </div>
          </div>
        </div>

        <div className="nav-foot">
          {streamRun !== null ? (
            <button
              type="button"
              className="run-strip"
              aria-expanded={logsOpen}
              aria-label={t('studio.nav.runStrip.aria', {
                id: shortId(streamRun.id),
                phase: t(phaseKey(streamRun.phase) ?? 'studio.status.live'),
                working: working.length,
                idle: idle.length,
              })}
              onClick={() => {
                setLogsOpen((open) => !open)
              }}
            >
              <span className="pulse" aria-hidden="true" />
              <span className="txt">
                <span className="name">
                  {t('studio.nav.runStrip.name', {
                    id: shortId(streamRun.id),
                    phase: t(phaseKey(streamRun.phase) ?? 'studio.status.live'),
                  })}
                </span>
                <span className="plan">
                  {t('studio.nav.runStrip.plan', { working: working.length, idle: idle.length })}
                </span>
              </span>
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
                <path d="m6 4 4 4-4 4" />
              </svg>
            </button>
          ) : null}
        </div>
      </nav>

      <div className={`studio-canvas${railOpen ? ' rail-open' : ''}`} data-view={view} data-testid="workspace-canvas">
        <main className="stream" aria-label={t('studio.nav.view.mainline')}>
          <div className="stream-scroll">
            <div className="stream-inner">
              <header className="stream-head">
                <div>
                  <div className="kicker">
                    {activeSession === null
                      ? t('studio.head.noSession')
                      : t('studio.head.session', { id: shortId(activeSession.id) })}
                    {streamRun === null
                      ? ''
                      : ` · ${t('studio.nav.run', { id: shortId(streamRun.id) })}${
                          streamRun.current_wave === undefined || streamRun.current_wave === null
                            ? ''
                            : ` · ${t('studio.head.wave', { n: streamRun.current_wave })}`
                        }`}
                  </div>
                  <h1 data-testid="workspace-session-title">
                    {activeSession?.title !== undefined && activeSession.title.length > 0
                      ? activeSession.title
                      : t('studio.head.noSession')}
                  </h1>
                  <div className="meta">
                    <span className={`chip ${activeRun === null ? '' : 'chip-run'}`}>
                      <i className={`dot${activeRun === null ? '' : ' live'}`} aria-hidden="true" />
                      {activeRun === null
                        ? t('studio.status.idle')
                        : t(phaseKey(activeRun.phase) ?? 'studio.status.live')}
                    </span>
                    <span>{t('studio.head.members')}</span>
                  </div>
                </div>
                <div className="who" aria-label={t('studio.head.members')}>
                  {members.slice(0, 5).map((member) => (
                    <Portrait key={member.role} role={member.role} size="s28" />
                  ))}
                  {members.length > 5 ? <span className="mono dim">+{members.length - 5}</span> : null}
                </div>
                <button
                  type="button"
                  className="ghost rail-toggle"
                  onClick={() => {
                    setRailOpen((open) => !open)
                  }}
                >
                  {t('studio.head.rail')}
                </button>
              </header>

              {activeSessionId === null ? (
                <p className="dim" data-testid="workspace-studio-empty">
                  {project === null ? t('studio.head.emptyNoProject') : t('studio.head.empty')}
                </p>
              ) : (
                <Mainline
                  messages={messages}
                  board={board}
                  pendingText={pendingText}
                  localLines={localLines}
                  onAnswer={handleAnswer}
                  onOpenBoard={() => {
                    setView('board')
                  }}
                  calls={summary.calls}
                  files={summary.files}
                />
              )}
            </div>
          </div>
          <Composer
            projectId={project?.id ?? null}
            sessionId={activeSessionId}
            sessionModel={activeSession}
            value={draftOf(drafts, activeSessionId)}
            onChange={(text) => {
              setDrafts((current) => setDraft(current, activeSessionId, text))
            }}
            placeholderKey="ws.composer.studioPlaceholder"
            runActive={activeRun !== null}
            onOptimistic={(text) => {
              setPendingText(text)
            }}
            onStop={handleStop}
            onSteer={handleSteer}
            onSent={() => {
              void afterUserTurn(activeSessionId).catch(report)
            }}
            onSnapshotStale={() => {
              void reloadSnapshot(activeSessionId).catch(report)
            }}
            onNewChat={handleNewSession}
            onManageModels={() => {
              settingsStore.open('models')
            }}
            onLocalLine={(line) => {
              const key = activeSessionId ?? '__none__'
              setCommandLines((current) => ({
                ...current,
                [key]: [...(current[key] ?? []), line].slice(-20),
              }))
            }}
            onError={reportError}
          />
        </main>

        <aside className="live-rail" aria-label={t('studio.rail.aria')} data-testid="workspace-live-rail">
          <div className="rail-head">
            <h2>{t('studio.rail.title')}</h2>
            <div className="live">
              <i className={`dot${activeRun === null ? '' : ' live'}`} aria-hidden="true" />
              {activeRun === null ? t('studio.status.idle') : t('studio.rail.live')}
            </div>
            <button
              type="button"
              className="icon-btn"
              style={{ padding: '0 4px' }}
              aria-label={t('ws.rail.collapse')}
              onClick={() => {
                setRailOpen(false)
              }}
            >
              <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.5">
                <path d="m6 4 4 4-4 4" />
              </svg>
            </button>
          </div>

          <div className="rail-body">
            <div>
              <div className="rail-sec-title">
                {t('studio.rail.working')} <span className="count">{working.length}</span>
              </div>
              {working.length === 0 ? (
                <div className="idle-row">
                  <i className="dot" aria-hidden="true" />
                  {t('studio.rail.workingEmpty')}
                </div>
              ) : (
                working.map((member) => <WorkRow key={member.role} member={member} />)
              )}
              {idle.length > 0 ? (
                <div className="idle-row">
                  <i className="dot" aria-hidden="true" />
                  {idle.map((member) => t(roleKey(member.role))).join(' · ')}
                  {` ${t('studio.nav.idle', { count: idle.length })}`}
                </div>
              ) : null}
            </div>

            {handoff === null ? null : (
              <div className="handoff">
                <div className="rail-sec-title" style={{ marginBottom: 4 }}>
                  {t('studio.rail.handoff')}
                </div>
                <div className="handoff-line">
                  <Portrait role={handoff.from ?? 'neutral'} />
                  <span className="wire">
                    <i />
                  </span>
                  <Portrait role={handoff.to ?? 'neutral'} />
                </div>
                <p>
                  <b>
                    {handoff.from === null ? handoff.actor : t(roleKey(handoff.from))} →{' '}
                    {handoff.to === null ? '—' : t(roleKey(handoff.to))}
                  </b>{' '}
                  · {ageLabel(handoff.at)}
                </p>
              </div>
            )}

            <div className="rail-card">
              <div className="rail-card-head">
                {t('studio.rail.currentTask')}
                <span className="mono">{streamRun === null ? '' : shortId(streamRun.id)}</span>
              </div>
              <strong>{streamRun?.title ?? t('studio.rail.noTask')}</strong>
              {cards.length === 0 ? null : (
                <>
                  <div className="segments" aria-hidden="true">
                    {cards.slice(0, 6).map((card) => (
                      <i
                        key={card.id}
                        className={card.column === 'done' ? 'on' : card.column === 'doing' ? 'now' : ''}
                      />
                    ))}
                  </div>
                  <div className="stat-row">
                    <span>
                      <b>
                        {cards.filter((card) => card.column === 'done').length} / {cards.length}
                      </b>{' '}
                      {t('studio.status.done')}
                    </span>
                    <span>{latestRun === null ? '' : ageLabel(latestRun.created_at)}</span>
                  </div>
                  <ul className="todo">
                    {cards.slice(0, 4).map((card) => (
                      <li
                        key={card.id}
                        className={card.column === 'done' ? 'done' : card.column === 'doing' ? 'now' : ''}
                      >
                        {card.title}
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </div>

            <div className="rail-links">
              <button
                type="button"
                className="rail-link"
                aria-expanded={logsOpen}
                onClick={() => {
                  setLogsOpen((open) => !open)
                }}
              >
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4">
                  <path d="m3 4 4 4-4 4M8 12h5" />
                </svg>
                {t('studio.rail.logs')}
                <span className="count">{toolLogs.length}</span>
              </button>
              <button
                type="button"
                className="rail-link"
                onClick={() => {
                  setView('merge')
                  setRailOpen(false)
                }}
              >
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4">
                  <circle cx="4.6" cy="3.6" r="1.5" />
                  <circle cx="4.6" cy="12.4" r="1.5" />
                  <circle cx="11.4" cy="8" r="1.5" />
                  <path d="M4.6 5.1v5.8M6.1 8h3.8" />
                </svg>
                {t('studio.rail.mergeQueue')}
                <span className={`count${mergeQueue.length > 0 ? ' warn' : ''}`}>{mergeQueue.length}</span>
              </button>
              <button
                type="button"
                className="rail-link"
                onClick={() => {
                  setView('board')
                  setRailOpen(false)
                }}
              >
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4">
                  <rect x="2.5" y="3" width="3.4" height="10" rx="1" />
                  <rect x="6.3" y="3" width="3.4" height="6.4" rx="1" />
                  <rect x="10.1" y="3" width="3.4" height="8.4" rx="1" />
                </svg>
                {t('studio.rail.openBoard')}
              </button>
            </div>

            {logsOpen ? (
              <div className="rail-card" data-testid="workspace-tool-logs">
                <div className="rail-card-head">{t('studio.logs.aria')}</div>
                {toolLogs.length === 0 ? (
                  <p className="dim">{t('studio.logs.empty')}</p>
                ) : (
                  toolLogs.slice(0, 12).map((log) => (
                    <div className={`log-row${log.status === 'error' ? ' err' : ''}`} key={log.id}>
                      <span className="t">{clockLabel(log.ts)}</span>
                      <span className="tool">{log.tool}</span>
                      <span className="arg">{log.target ?? log.cardId ?? '—'}</span>
                    </div>
                  ))
                )}
              </div>
            ) : null}
          </div>
        </aside>

        <BoardView
          cards={cards}
          filter={roleFilter}
          onFilter={setRoleFilter}
          projectName={project?.name ?? ''}
        />
        <TimelineView activities={activities} />
        <MergeView
          merges={mergeQueue}
          onReview={() => {
            setView('diff')
          }}
          onMerge={(merge) => {
            modals.openMergeGate({
              target: merge.targetBranch,
              branch: merge.branch,
              // Only the conflict check is real data; typecheck/tests are not exposed
              // by the API, so they are not invented here.
              checks: [
                {
                  id: 'conflicts',
                  label: t('studio.merge.conflictCheck'),
                  state: merge.conflictFiles.length > 0 ? 'fail' : 'pass',
                  meta: String(merge.conflictFiles.length),
                },
              ],
              conflictFiles: merge.conflictFiles,
              onMerge: runMerge,
            })
          }}
          mergeDisabled={!canMerge}
        />
        <DiffView
          kicker={mergeQueue.length > 0 ? mergeQueue[0].branch : t('studio.merge.empty')}
          onBack={() => {
            setView('merge')
          }}
        />
      </div>

    </section>
  )
}

function WorkRow({ member }: { member: TeamMemberView }): JSX.Element {
  const t = useI18n().t
  const elapsed = memberElapsed(member)
  return (
    <div className="work" data-member={member.role}>
      <span className="pt-frame s32" data-role={member.role}>
        <svg className="pt" viewBox="0 0 96 96" aria-hidden="true" />
        <i className={`presence ${presenceClass(member)}`} />
      </span>
      <div className="work-meta">
        <div className="top">
          <b>{t(roleKey(member.role))}</b>
          <span className="verb">{t(activityVerbKey(member.activity))}</span>
        </div>
        <div className="what">{member.action.length > 0 ? member.action : member.cardId ?? '—'}</div>
      </div>
      {elapsed === null ? null : <span className="elapsed">{elapsed}</span>}
    </div>
  )
}
