/**
 * Solo space — `#space-solo` from `docs/ui-redesign/koven-workspace.html`.
 *
 * Structure is the mock's, verbatim: `.rail` (64px) · `.solo-main` (scroll +
 * composer) · `.solo-side` (workspace card). Data comes from `workspaceStore`
 * and the real APIs:
 *
 * - 新对话 → `sidebarApi.createSwarmSession` + snapshot reload;
 * - 历史 → the real session list, read from the store (no fake entries);
 * - 记忆 → `snapshot.memory`, pin / supersede through `chatApi.patchMemory`;
 * - 最近文件 → `snapshot.anchors.items` (status is the backend's own);
 * - composer → `chat/drafts.ts` per session, `Composer` for send / stop / steer.
 *
 * Empty states are drawn with the mock's own blocks (`.msg` + `.sugg`); no row is
 * invented when the backend has nothing to send.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { JSX } from 'react'
import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { fetchSessionUsage, patchMemory } from '@/components/chat/chatApi'
import type { SessionUsage } from '@/components/chat/chatApi'
import { draftOf, setDraft } from '@/components/chat/drafts'
import type { DraftMap } from '@/components/chat/drafts'
import type { SlashLine } from '@/components/chat/slash'
import { buildQuickSessionInput, createSwarmSession, pickAndAddProject } from '@/components/sidebar/sidebarApi'
import { afterUserTurn, reloadSnapshot, steerActiveRun, stopRun } from '@/components/workspace/sessionActions'
import { settingsStore } from '@/stores/settingsStore'
import {
  selectActiveProjectId,
  selectActiveSession,
  selectActiveSessionId,
  selectAnchors,
  selectBoard,
  selectCost,
  selectMemory,
  selectMessages,
  selectProjects,
  selectSessions,
  selectRuns,
  useWorkspace,
  workspaceStore,
} from '@/stores/workspaceStore'
import type { MemoryItem } from '@/stores/workspaceStore'
import type { BoardMessage } from '@/types/swarm'
import Composer from './Composer'
import Mainline from './Mainline'
import {
  activeRunOf,
  clockLabel,
  compactCount,
  latestRunOf,
  shortId,
  summarizeTurns,
  todayLabel,
} from './model'

export interface SoloSpaceProps {
  active: boolean
  reportError: (message: string) => void
  /** Switch to the studio space (mainline CTA). */
  onOpenStudio: () => void
}

const SUGGESTION_KEYS: readonly MessageKey[] = ['solo.suggest.plan', 'solo.suggest.review', 'solo.suggest.report']

const MEMORY_PARTITIONS: readonly MessageKey[] = [
  'solo.mem.pinned_fact',
  'solo.mem.decision',
  'solo.mem.open_question',
  'solo.mem.evidence_ledger',
]

const PARTITION_IDS = ['pinned_fact', 'decision', 'open_question', 'evidence_ledger'] as const

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function anchorTone(status: string): MessageKey {
  switch (status) {
    case 'fresh':
      return 'solo.file.fresh'
    case 'stale':
      return 'solo.file.stale'
    case 'missing':
      return 'solo.file.missing'
    default:
      return 'solo.file.unknown'
  }
}

export default function SoloSpace({ active, reportError, onOpenStudio }: SoloSpaceProps): JSX.Element {
  const { locale, t } = useI18n()

  const projects = useWorkspace(selectProjects)
  const activeProjectId = useWorkspace(selectActiveProjectId)
  const sessions = useWorkspace(selectSessions)
  const activeSessionId = useWorkspace(selectActiveSessionId)
  const activeSession = useWorkspace(selectActiveSession)
  const messages = useWorkspace(selectMessages)
  const board = useWorkspace(selectBoard)
  const runs = useWorkspace(selectRuns)
  const anchors = useWorkspace(selectAnchors)
  const memory = useWorkspace(selectMemory)
  const cost = useWorkspace(selectCost)

  const [drafts, setDrafts] = useState<DraftMap>({})
  const [pendingText, setPendingText] = useState<string | null>(null)
  const [commandLines, setCommandLines] = useState<Record<string, SlashLine[]>>({})
  const [historyOpen, setHistoryOpen] = useState(false)
  const [creating, setCreating] = useState(false)
  const [addingProject, setAddingProject] = useState(false)
  const [memoryBusyId, setMemoryBusyId] = useState<string | null>(null)
  const [usage, setUsage] = useState<SessionUsage | null>(null)
  const memoryRef = useRef<HTMLElement | null>(null)

  const project = projects.find((item) => item.id === activeProjectId) ?? null
  const activeRun = activeRunOf(runs)
  const latestRun = latestRunOf(runs)
  const summary = useMemo(() => summarizeTurns(messages, usage), [messages, usage])
  const localLines = commandLines[activeSessionId ?? '__none__'] ?? []

  // Context usage is an enhancement: a failed read only hides the tile.
  useEffect(() => {
    setUsage(null)
    if (activeSessionId === null) {
      return
    }
    let alive = true
    void fetchSessionUsage(activeSessionId)
      .then((next) => {
        if (alive) {
          setUsage(next)
        }
      })
      .catch(() => {
        // No banner: the tile simply stays hidden.
      })
    return () => {
      alive = false
    }
  }, [activeSessionId])

  // The snapshot is the truth: once the turn lands, the optimistic bubble goes.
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
    if (creating) {
      return
    }
    if (project === null) {
      reportError(t('solo.new.noProject'))
      return
    }
    setCreating(true)
    void (async () => {
      try {
        const created = await createSwarmSession(
          project.id,
          buildQuickSessionInput(project, t('chat.untitled'), 'chat')
        )
        const current = workspaceStore.getState()
        workspaceStore.setSessions([created, ...current.sessions.filter((item) => item.id !== created.id)])
        workspaceStore.setActiveSession(created.id)
        setHistoryOpen(false)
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
      setHistoryOpen(false)
      if (sessionId === activeSessionId) {
        return
      }
      workspaceStore.setActiveSession(sessionId)
      void reloadSnapshot(sessionId).catch(report)
    },
    [activeSessionId, report]
  )

  const handleAddProject = useCallback((): void => {
    if (addingProject) {
      return
    }
    setAddingProject(true)
    void (async () => {
      try {
        const added = await pickAndAddProject()
        if (added === null) {
          return
        }
        const current = workspaceStore.getState()
        workspaceStore.setProjects([added, ...current.projects.filter((item) => item.id !== added.id)])
        workspaceStore.setActiveProject(added.id)
      } catch (error) {
        report(error)
      } finally {
        setAddingProject(false)
      }
    })()
  }, [addingProject, report])

  const handleStop = useCallback((): void => {
    if (activeSessionId === null || activeRun === null) {
      return
    }
    void stopRun(activeSessionId, activeRun.id).catch(report)
  }, [activeRun, activeSessionId, report])

  const handleSteer = useCallback(
    async (text: string): Promise<void> => {
      if (activeSessionId === null) {
        return
      }
      try {
        const delivered = await steerActiveRun(activeSessionId, text)
        if (!delivered) {
          // No worker accepted it: say so instead of pretending it was delivered.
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

  const handleMemoryPatch = useCallback(
    (item: MemoryItem, patch: { status?: 'active' | 'superseded'; pinned_by_user?: boolean }): void => {
      if (activeSessionId === null) {
        return
      }
      setMemoryBusyId(item.id)
      void (async () => {
        try {
          await patchMemory(activeSessionId, item.id, patch)
          await reloadSnapshot(activeSessionId)
        } catch (error) {
          report(error)
        } finally {
          setMemoryBusyId(null)
        }
      })()
    },
    [activeSessionId, report]
  )

  const prefill = useCallback(
    (text: string): void => {
      setDrafts((current) => setDraft(current, activeSessionId, text))
    },
    [activeSessionId]
  )

  const memoryRows = useMemo(() => {
    const rows: Array<{ id: string; item: MemoryItem; label: MessageKey }> = []
    PARTITION_IDS.forEach((partition, index) => {
      const items = memory[partition] ?? []
      for (const item of items) {
        if (item.status === 'superseded') {
          continue
        }
        rows.push({ id: `${partition}:${item.id}`, item, label: MEMORY_PARTITIONS[index] })
      }
    })
    return rows
  }, [memory])

  const hasStream = messages.length > 0 || board.length > 0 || pendingText !== null
  const cardsTotal =
    latestRun === null
      ? null
      : latestRun.waves.reduce((sum, wave) => sum + wave.cards.length, 0)

  return (
    <section
      className={`space${active ? ' is-active' : ''}`}
      id="space-solo"
      aria-label={t('solo.rail.aria')}
      data-space="solo"
      data-testid="workspace-solo"
    >
      <nav className="rail" aria-label={t('solo.rail.aria')}>
        <button
          type="button"
          className="rail-btn"
          aria-label={t('solo.rail.new')}
          title={t('solo.rail.new')}
          data-testid="workspace-solo-new"
          disabled={creating}
          onClick={handleNewSession}
        >
          <svg viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.5">
            <path d="M9 3.5v11M3.5 9h11" />
          </svg>
        </button>

        <span className="tb-wrap">
          <button
            type="button"
            className="rail-btn"
            aria-label={t('solo.rail.history')}
            title={t('solo.rail.history')}
            aria-expanded={historyOpen}
            data-testid="workspace-solo-history"
            onClick={() => {
              setHistoryOpen((open) => !open)
            }}
          >
            <svg viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.4">
              <circle cx="9" cy="9" r="6.2" />
              <path d="M9 5.4V9l2.6 1.6" />
            </svg>
          </button>
          <div
            className={`tb-pop${historyOpen ? ' on' : ''}`}
            aria-label={t('solo.history.title')}
            data-testid="workspace-solo-history-pop"
          >
            <div className="hd">{t('solo.history.title')}</div>
            {sessions.length === 0 ? (
              <div className="tb-note">{t('solo.history.empty')}</div>
            ) : (
              sessions.map((session) => (
                <button
                  type="button"
                  key={session.id}
                  className="sess"
                  aria-current={session.id === activeSessionId ? 'true' : undefined}
                  onClick={() => {
                    handleSelectSession(session.id)
                  }}
                >
                  <span className="t">{session.title.length > 0 ? session.title : t('chat.untitled')}</span>
                  <span className="id">{shortId(session.id)}</span>
                  <span className="sub">
                    <i className="dot" aria-hidden="true" />
                    {clockLabel(session.updated_at)}
                  </span>
                </button>
              ))
            )}
          </div>
        </span>

        <button
          type="button"
          className="rail-btn"
          aria-label={t('solo.rail.memory')}
          title={t('solo.rail.memory')}
          data-testid="workspace-solo-memory"
          onClick={() => {
            const element = memoryRef.current
            if (element !== null && typeof element.scrollIntoView === 'function') {
              element.scrollIntoView({ block: 'start' })
            }
          }}
        >
          {memoryRows.length > 0 ? <span className="badge" aria-hidden="true" /> : null}
          <svg viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.4">
            <path d="M9 2.8c2 0 3 .9 3 2.2 1.4.3 2.2 1.3 2.2 2.6 0 .9-.4 1.6-1 2 .7.5 1 1.2 1 2.1 0 1.6-1.2 2.5-3 2.6-.3 1-1.1 1.5-2.2 1.5" />
            <path d="M9 2.8c-2 0-3 .9-3 2.2-1.4.3-2.2 1.3-2.2 2.6 0 .9.4 1.6 1 2-.7.5-1 1.2-1 2.1 0 1.6 1.2 2.5 3 2.6.3 1 1.1 1.5 2.2 1.5" />
            <path d="M9 2.8v12.9" />
          </svg>
        </button>

        <span className="rail-sep" />

        <button
          type="button"
          className="rail-btn"
          aria-label={t('solo.rail.settings')}
          title={t('solo.rail.settings')}
          onClick={() => {
            settingsStore.open('general')
          }}
        >
          <svg viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.4">
            <circle cx="9" cy="9" r="2.4" />
            <path d="M9 2.2v1.7M9 14.1v1.7M2.2 9h1.7M14.1 9h1.7M4.3 4.3l1.2 1.2M12.5 12.5l1.2 1.2M13.7 4.3l-1.2 1.2M5.5 12.5l-1.2 1.2" />
          </svg>
        </button>

        <button
          type="button"
          className="rail-btn me"
          aria-label={t('solo.rail.account')}
          title={t('solo.rail.account')}
          onClick={() => {
            settingsStore.open('account')
          }}
        >
          <span className="pt-frame s32" data-role="architect">
            <svg className="pt" viewBox="0 0 96 96" aria-hidden="true" />
          </span>
        </button>
      </nav>

      <div className="solo-main">
        <div className="solo-scroll">
          <div className="solo-inner">
            <div className="today">{todayLabel(locale)}</div>
            <h1 data-testid="workspace-solo-heading">{t('solo.hero.title')}</h1>
            <p className="lede">{t('solo.hero.lede')}</p>
            <div className="sugg">
              {SUGGESTION_KEYS.map((key) => {
                const text = t(key)
                return (
                  <button
                    type="button"
                    key={key}
                    data-prompt={text}
                    onClick={() => {
                      prefill(text)
                    }}
                  >
                    {text}
                  </button>
                )
              })}
            </div>

            {project === null ? (
              <article className="msg" data-wired="false" data-testid="workspace-solo-empty">
                <div className="pt-frame s32" data-role="architect">
                  <svg className="pt" viewBox="0 0 96 96" aria-hidden="true" />
                </div>
                <div>
                  <div className="msg-head">
                    <b>{t('solo.empty.noProject')}</b>
                  </div>
                  <div className="msg-body">
                    <p>{t('solo.empty.noProjectHint')}</p>
                    <div className="sugg">
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={addingProject}
                        data-testid="workspace-solo-add-project"
                        onClick={handleAddProject}
                      >
                        {t('solo.empty.addProject')}
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost"
                        onClick={() => {
                          settingsStore.open('general')
                        }}
                      >
                        {t('solo.empty.openSettings')}
                      </button>
                    </div>
                  </div>
                </div>
              </article>
            ) : activeSessionId === null ? (
              <article className="msg" data-testid="workspace-solo-empty">
                <div className="pt-frame s32" data-role="architect">
                  <svg className="pt" viewBox="0 0 96 96" aria-hidden="true" />
                </div>
                <div>
                  <div className="msg-head">
                    <b>{t('solo.empty.noSession')}</b>
                  </div>
                  <div className="msg-body">
                    <p>{t('solo.empty.noSessionHint')}</p>
                    <div className="sugg">
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={creating}
                        data-testid="workspace-solo-new-session"
                        onClick={handleNewSession}
                      >
                        {t('solo.rail.new')}
                      </button>
                    </div>
                  </div>
                </div>
              </article>
            ) : hasStream ? (
              <Mainline
                messages={messages}
                board={board}
                pendingText={pendingText}
                localLines={localLines}
                onAnswer={handleAnswer}
                onOpenBoard={onOpenStudio}
                calls={summary.calls}
                files={summary.files}
              />
            ) : (
              <article className="msg" data-testid="workspace-solo-firstrun">
                <div className="pt-frame s32" data-role="architect">
                  <svg className="pt" viewBox="0 0 96 96" aria-hidden="true" />
                </div>
                <div>
                  <div className="msg-head">
                    <b>{t('chat.mainline.identity.captain')}</b>
                  </div>
                  <div className="msg-body">
                    <p>{t('solo.firstRun')}</p>
                    <p>{t('chat.mainline.starterHint')}</p>
                  </div>
                </div>
              </article>
            )}
          </div>
        </div>

        <Composer
          projectId={project?.id ?? null}
          sessionId={activeSessionId}
          value={draftOf(drafts, activeSessionId)}
          onChange={(text) => {
            setDrafts((current) => setDraft(current, activeSessionId, text))
          }}
          placeholderKey="ws.composer.soloPlaceholder"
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
      </div>

      <aside className="solo-side" aria-label={t('solo.side.aria')}>
        <div className="side-head">{t('solo.side.workspace')}</div>
        <div className="ws-path">
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4">
            <path d="M2.5 5.5h11v7h-11z" />
            <path d="M2.5 5.5 4 3.5h4l1.4 2" />
          </svg>
          {activeSession?.workspace_path ?? project?.root_path ?? t('solo.side.noWorkspace')}
        </div>

        <div>
          <div className="side-head">{t('solo.side.files')}</div>
          {anchors === null || anchors.items.length === 0 ? (
            <div className="file-row dim">{t('solo.side.noFiles')}</div>
          ) : (
            anchors.items.slice(0, 6).map((item) => (
              <div className="file-row" key={`${item.workspace_key}-${item.target_path}`}>
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3">
                  <path d="M4 2.5h5l3 3v8H4z" />
                  <path d="M9 2.5v3h3" />
                </svg>
                {item.target_path}
                <span className="mono" title={t(anchorTone(item.status))}>
                  {t(anchorTone(item.status))}
                </span>
              </div>
            ))
          )}
        </div>

        <div>
          <div className="side-head">{t('ws.side.summary')}</div>
          <div className="sum-grid">
            <div className="sum">
              <b>{summary.calls}</b>
              <span>{t('solo.side.calls')}</span>
            </div>
            {summary.files === null ? null : (
              <div className="sum">
                <b>{summary.files}</b>
                <span>{t('solo.side.fileCount')}</span>
              </div>
            )}
            {cardsTotal === null ? null : (
              <div className="sum">
                <b>{cardsTotal}</b>
                <span>{t('ws.side.tasks')}</span>
              </div>
            )}
            {summary.tokens === null ? null : (
              <div className="sum">
                <b>{compactCount(summary.tokens)}</b>
                <span>{t('solo.side.tokens')}</span>
              </div>
            )}
            {cost.budgetUsd === null ? null : (
              <div className="sum">
                <b>{`$${cost.usedUsd.toFixed(2)}`}</b>
                <span>{t('ws.side.cost')}</span>
              </div>
            )}
          </div>
        </div>

        <section ref={memoryRef} data-testid="workspace-solo-memory-list">
          <div className="side-head">{t('solo.side.memory')}</div>
          {memoryRows.length === 0 ? (
            <div className="mem dim">{t('solo.side.noMemory')}</div>
          ) : (
            memoryRows.slice(0, 8).map((row) => (
              <div className="mem" key={row.id}>
                {row.item.content}
                <time>
                  {clockLabel(row.item.created_at)} · {t(row.label)}
                </time>
                <span className="acts">
                  <button
                    type="button"
                    className="linkbtn"
                    disabled={memoryBusyId === row.item.id || row.item.pinned_by_user}
                    onClick={() => {
                      handleMemoryPatch(row.item, { pinned_by_user: true })
                    }}
                  >
                    {row.item.pinned_by_user ? t('solo.mem.pinned') : t('solo.mem.pin')}
                  </button>
                  <button
                    type="button"
                    className="linkbtn"
                    disabled={memoryBusyId === row.item.id}
                    onClick={() => {
                      handleMemoryPatch(row.item, { status: 'superseded' })
                    }}
                  >
                    {t('solo.mem.supersede')}
                  </button>
                </span>
              </div>
            ))
          )}
        </section>
      </aside>
    </section>
  )
}
