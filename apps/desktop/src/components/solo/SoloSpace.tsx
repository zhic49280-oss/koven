/**
 * SoloSpace (W2) — the daily workspace: 64px rail, work-log mainline, 280px side card.
 *
 * Layout mirrors `docs/ui-redesign/koven-workspace.html#space-solo`:
 * rail → main column (date / greeting / suggestions / mainline / composer) → side card.
 *
 * Data comes from `workspaceStore` (snapshot slices) plus one real `/usage` read
 * for the summary. Every action goes through the existing APIs:
 * `sidebarApi.createSwarmSession`, `workspace/sessionActions`, `chatApi.patchMemory`
 * and `settingsStore.open`. Failures are handed to `reportError` — this component
 * never fakes a success state.
 *
 * The host (W3 `App`) owns global boot/projects/snapshot loading; this space only
 * re-reads the snapshot when *it* switches sessions.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { Folder, PanelRightOpen } from 'lucide-react'
import { useI18n } from '@/i18n'
import Mainline from '@/components/chat/Mainline'
import Composer from '@/components/chat/Composer'
import { fetchSessionUsage, patchMemory } from '@/components/chat/chatApi'
import type { SessionUsage } from '@/components/chat/chatApi'
import { draftOf, setDraft } from '@/components/chat/drafts'
import type { DraftMap } from '@/components/chat/drafts'
import type { SlashLine } from '@/components/chat/slash'
import { fillComposerInput } from '@/components/chat/turnModel'
import { buildQuickSessionInput, createSwarmSession, pickAndAddProject } from '@/components/sidebar/sidebarApi'
import { afterUserTurn, reloadSnapshot, steerActiveRun, stopRun } from '@/components/workspace/sessionActions'
import { settingsStore } from '@/stores/settingsStore'
import {
  selectActiveProjectId,
  selectActiveSession,
  selectActiveSessionId,
  selectAnchors,
  selectBoard,
  selectLoading,
  selectMemory,
  selectMessages,
  selectProjects,
  selectRejections,
  selectRuns,
  selectSessions,
  useWorkspace,
  workspaceStore,
} from '@/stores/workspaceStore'
import type { MemoryItem } from '@/stores/workspaceStore'
import type { BoardMessage } from '@/types/swarm'
import type { WaveCardData } from '@/components/chat/waves'
import SoloRail from './SoloRail'
import SoloSideCard from './SoloSideCard'
import SoloHistoryDrawer from './SoloHistory'
import { SOLO_SUGGESTION_KEYS, prefillSuggestion, summarizeSession, todayLabel } from './soloModel'
import './solo.css'

export interface SoloSpaceProps {
  /** Host error channel (App banner). Never passed a fabricated message. */
  reportError: (message: string) => void
  onForkTurn?: (turnId: string) => void
  onForkWave?: (wave: WaveCardData) => void
  onLocateCard?: (cardId: string) => void
  onAnswer?: (question: BoardMessage, answer: string) => void
  /**
   * Host-level stop confirmation. When provided the space only reports the
   * intent (session + run); the shell asks the user and calls the API. When
   * absent the space keeps the direct `stopRun` path (tests, isolated use).
   */
  onStopRequest?: (sessionId: string, runId: string) => void
}

const WIDE_QUERY = '(min-width: 1200px)'
const ACTIVE_PHASES = ['planning', 'running', 'verifying']

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

/** Wide layout by default (SSR/tests have no matchMedia); the effect corrects it. */
function initialWide(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return true
  }
  return window.matchMedia(WIDE_QUERY).matches
}

function useWideLayout(): boolean {
  const [wide, setWide] = useState(initialWide)
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return
    }
    const query = window.matchMedia(WIDE_QUERY)
    const onChange = (event: MediaQueryListEvent): void => {
      setWide(event.matches)
    }
    setWide(query.matches)
    query.addEventListener('change', onChange)
    return () => {
      query.removeEventListener('change', onChange)
    }
  }, [])
  return wide
}

function SoloEmpty({
  title,
  text,
  actions,
}: {
  title: string
  text: string
  actions?: ReactNode
}): JSX.Element {
  return (
    <div className="kv-solo-empty" data-testid="solo-empty">
      <span className="kv-solo-empty-title">{title}</span>
      <p className="kv-solo-empty-text">{text}</p>
      {actions === undefined ? null : <div className="kv-solo-empty-actions">{actions}</div>}
    </div>
  )
}

export default function SoloSpace({
  reportError,
  onForkTurn,
  onForkWave,
  onLocateCard,
  onAnswer,
  onStopRequest,
}: SoloSpaceProps): JSX.Element {
  const { locale, t } = useI18n()
  const wide = useWideLayout()

  const projects = useWorkspace(selectProjects)
  const activeProjectId = useWorkspace(selectActiveProjectId)
  const sessions = useWorkspace(selectSessions)
  const activeSessionId = useWorkspace(selectActiveSessionId)
  const activeSession = useWorkspace(selectActiveSession)
  const messages = useWorkspace(selectMessages)
  const board = useWorkspace(selectBoard)
  const runs = useWorkspace(selectRuns)
  const rejections = useWorkspace(selectRejections)
  const anchors = useWorkspace(selectAnchors)
  const memory = useWorkspace(selectMemory)
  const loading = useWorkspace(selectLoading)

  const [sideOpen, setSideOpen] = useState(initialWide)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [creating, setCreating] = useState(false)
  const [addingProject, setAddingProject] = useState(false)
  const [memoryBusyId, setMemoryBusyId] = useState<string | null>(null)
  const [pendingText, setPendingText] = useState<string | null>(null)
  const [commandLines, setCommandLines] = useState<Record<string, SlashLine[]>>({})
  const [drafts, setDrafts] = useState<DraftMap>({})
  const [usage, setUsage] = useState<SessionUsage | null>(null)
  const [memoryRequest, setMemoryRequest] = useState(0)

  const memoryRef = useRef<HTMLElement | null>(null)

  const project = projects.find((item) => item.id === activeProjectId) ?? null
  const activeRun = runs.find((run) => ACTIVE_PHASES.includes(String(run.phase ?? ''))) ?? null
  const localLines = commandLines[activeSessionId ?? '__none__'] ?? []
  const summary = useMemo(() => summarizeSession(messages, usage), [messages, usage])

  const hasStream =
    messages.length > 0 ||
    board.length > 0 ||
    rejections.length > 0 ||
    localLines.length > 0 ||
    pendingText !== null

  // Side card follows the breakpoint: full column on wide screens, off-canvas
  // (opened on demand) below 1200px.
  useEffect(() => {
    setSideOpen(wide)
  }, [wide])

  // Snapshot owns the truth: once a new turn is persisted the optimistic bubble goes.
  useEffect(() => {
    if (pendingText !== null) {
      setPendingText(null)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messages.length])

  // Real context usage for the summary tile; a missing read just hides the tile.
  useEffect(() => {
    setUsage(null)
    if (activeSessionId === null) {
      return
    }
    const controller = new AbortController()
    void fetchSessionUsage(activeSessionId, undefined, controller.signal)
      .then((next) => {
        if (!controller.signal.aborted) {
          setUsage(next)
        }
      })
      .catch(() => {
        // Usage is an enhancement (no error banner); the tile stays hidden.
      })
    return () => {
      controller.abort()
    }
  }, [activeSessionId])

  useEffect(() => {
    if (memoryRequest === 0) {
      return
    }
    const element = memoryRef.current
    if (element !== null && typeof element.scrollIntoView === 'function') {
      element.scrollIntoView({ block: 'start' })
    }
  }, [memoryRequest])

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

  const handleStop = useCallback((): void => {
    if (activeSessionId === null || activeRun === null) {
      return
    }
    // The shell owns the confirmation; without it, keep the direct path.
    if (onStopRequest !== undefined) {
      onStopRequest(activeSessionId, activeRun.id)
      return
    }
    void stopRun(activeSessionId, activeRun.id).catch(report)
  }, [activeRun, activeSessionId, onStopRequest, report])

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

  const prefillComposer = useCallback(
    (text: string): void => {
      setDrafts((current) => prefillSuggestion(current, activeSessionId, text))
      fillComposerInput(text)
    },
    [activeSessionId]
  )

  const openMemory = useCallback((): void => {
    setSideOpen(true)
    setMemoryRequest((value) => value + 1)
  }, [])

  const heading = t('solo.hero.title')

  return (
    <div
      className="kv-solo"
      data-side={sideOpen ? 'open' : 'closed'}
      data-testid="solo-space"
      aria-label={t('solo.rail.aria')}
    >
      <SoloRail
        creating={creating}
        historyOpen={historyOpen}
        onNewSession={handleNewSession}
        onToggleHistory={() => {
          setHistoryOpen((open) => !open)
        }}
        onMemory={openMemory}
        onSettings={() => {
          settingsStore.open('general')
        }}
        onAccount={() => {
          settingsStore.open('account')
        }}
      />

      <section className="kv-solo-main">
        {sideOpen ? null : (
          <button
            type="button"
            className="kv-icon-btn kv-solo-reopen"
            data-testid="solo-side-open"
            aria-label={t('solo.side.expand')}
            title={t('solo.side.expand')}
            onClick={() => {
              setSideOpen(true)
            }}
          >
            <PanelRightOpen aria-hidden="true" />
          </button>
        )}

        <div className="kv-solo-scroll kv-scroll">
          <div className="kv-solo-inner">
            <div className="kv-solo-today">{todayLabel(locale)}</div>
            <h1 className="kv-solo-title" data-testid="solo-heading">
              {heading}
            </h1>
            <p className="kv-solo-lede">{t('solo.hero.lede')}</p>

            <div className="kv-solo-sugg">
              {SOLO_SUGGESTION_KEYS.map((key) => {
                const text = t(key)
                return (
                  <button
                    type="button"
                    key={key}
                    className="kv-solo-suggbtn"
                    data-testid="solo-suggestion"
                    data-prompt={text}
                    onClick={() => {
                      prefillComposer(text)
                    }}
                  >
                    {text}
                  </button>
                )
              })}
            </div>
            <p className="kv-solo-sugghint">{t('solo.suggest.hint')}</p>

            {project === null ? (
              <SoloEmpty
                title={t('solo.empty.noProject')}
                text={t('solo.empty.noProjectHint')}
                actions={
                  <>
                    <button
                      type="button"
                      className="kv-btn kv-btn--primary"
                      data-testid="solo-add-project"
                      disabled={addingProject}
                      onClick={handleAddProject}
                    >
                      <Folder aria-hidden="true" />
                      {t('solo.empty.addProject')}
                    </button>
                    <button
                      type="button"
                      className="kv-btn kv-btn--ghost"
                      data-testid="solo-open-settings"
                      onClick={() => {
                        settingsStore.open('general')
                      }}
                    >
                      {t('solo.empty.openSettings')}
                    </button>
                  </>
                }
              />
            ) : activeSessionId === null ? (
              <SoloEmpty
                title={t('solo.empty.noSession')}
                text={t('solo.empty.noSessionHint')}
                actions={
                  <button
                    type="button"
                    className="kv-btn kv-btn--primary"
                    data-testid="solo-empty-new"
                    disabled={creating}
                    onClick={handleNewSession}
                  >
                    {t('solo.rail.new')}
                  </button>
                }
              />
            ) : hasStream ? (
              <Mainline
                sessionId={activeSessionId}
                messages={messages}
                board={board}
                runs={runs}
                rejections={rejections}
                pendingText={pendingText}
                localLines={localLines}
                mode="solo"
                onForkTurn={onForkTurn}
                onForkWave={onForkWave}
                onLocateCard={onLocateCard}
                onAnswer={onAnswer}
              />
            ) : (
              <p className="kv-solo-firstrun" data-testid="solo-first-run">
                {t('solo.firstRun')}
              </p>
            )}
          </div>
        </div>

        <div className="kv-solo-dock">
          <Composer
            projectId={project?.id ?? null}
            sessionId={activeSessionId}
            value={draftOf(drafts, activeSessionId)}
            onChange={(text) => {
              setDrafts((current) => setDraft(current, activeSessionId, text))
            }}
            onNewChat={handleNewSession}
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
      </section>

      {sideOpen ? (
        <SoloSideCard
          workspacePath={activeSession?.workspace_path ?? null}
          anchors={anchors}
          summary={summary}
          memory={memory}
          memoryBusyId={memoryBusyId}
          memoryRef={memoryRef}
          onCollapse={() => {
            setSideOpen(false)
          }}
          onPin={(item) => {
            handleMemoryPatch(item, { pinned_by_user: true })
          }}
          onSupersede={(item) => {
            handleMemoryPatch(item, { status: 'superseded' })
          }}
        />
      ) : null}

      {historyOpen ? (
        <SoloHistoryDrawer
          sessions={sessions}
          activeSessionId={activeSessionId}
          loading={loading.sessions}
          onSelect={handleSelectSession}
          onClose={() => {
            setHistoryOpen(false)
          }}
        />
      ) : null}
    </div>
  )
}
