/**
 * StudioSpace (W2 rewrite) — 248px project nav + mainline/board/timeline/merge
 * canvas + 320px live rail, all wired to the real stores.
 *
 * Data flow (no fabricated state anywhere):
 * - `workspaceStore` is the source for sessions, chat turns, board rows, runs and
 *   rejections; `teamStore` is the source for cards, live activities, tool logs,
 *   merge queue, run phase and the roster;
 * - entering or switching a session runs `fetchSessionSnapshot` → hydrate both
 *   stores; a dedicated `WsClient` only forwards the five event types this space
 *   renders (`tool.started` / `tool.completed` / `board.message.created` /
 *   `merge.updated` / `card.updated`) and debounces one snapshot refresh so new
 *   cards/rows still appear for events the backend never publishes;
 * - `dispose()` on unmount, `setSession` on switch, drawers reset with the store.
 *
 * Not implemented in this pass (deliberate): column drag-and-drop, card context
 * menu, and the diff reviewer — they live in later slices.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent, JSX } from 'react'
import {
  ArrowUpRight,
  Clock,
  Columns3,
  FolderPlus,
  GitMerge,
  LayoutList,
  MessageSquare,
  MoreHorizontal,
  Plus,
  Terminal,
  X,
} from 'lucide-react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { BoardMessage, CardRejection, ChatTurn, RoleId, SwarmSession } from '@/types/swarm'
import { ROLE_IDS } from '@/types/swarm'
import { fetchSessionSnapshot } from '@/api/client'
import type { SessionSnapshot, SnapshotRun } from '@/api/client'
import { WsClient } from '@/api/wsClient'
import Portrait, { ACTIVITY_LABEL_KEYS } from '@/components/sprites/Portrait'
import { useRelativeLabel } from '@/components/sidebar/format'
import { roleKey } from '@/components/chat/roles'
import Mainline from '@/components/chat/Mainline'
import Composer from '@/components/chat/Composer'
import {
  createSwarmSession,
  fetchProjectGitStatus,
  forkSwarmSession,
  pickAndAddProject,
} from '@/components/sidebar/sidebarApi'
import { DEFAULT_PROJECT_ID } from '@/components/sidebar/workMode'
import { fetchRoles } from '@/components/settings/settingsApi'
import { steerActiveRun, stopRun } from '@/components/workspace/sessionActions'
import { settingsStore } from '@/stores/settingsStore'
import {
  selectActiveProjectId,
  selectActiveSession,
  selectActiveSessionId,
  selectBoard,
  selectMessages,
  selectProjects,
  selectRejections,
  selectRuns,
  selectVisibleSessions,
  useWorkspace,
  workspaceStore,
} from '@/stores/workspaceStore'
import {
  formatDuration,
  selectConnection,
  selectLogsOpen,
  selectMergeQueue,
  selectSelectedCard,
  selectTeamActivities,
  selectTeamCards,
  selectTeamError,
  selectTeamLoading,
  selectTeamMembers,
  selectTeamRun,
  selectToolLogs,
  teamStore,
  useTeam,
} from '@/stores/teamStore'
import type { BoardColumn, MergeQueueView, ToolLogView } from '@/stores/teamStore'
import {
  STUDIO_VIEWS,
  branchLabel,
  buildTimeline,
  buildWorkingRows,
  canMergeRow,
  cardProgress,
  cardStatusLabel,
  clipText,
  currentCardOf,
  elapsedLabel,
  idleMembers,
  latestHandoff,
  mergeStatusKey,
  participantRoles,
  runActiveRun,
  shortId,
  studioColumns,
  studioSessionStatus,
  toolLogMeta,
  toolLogText,
} from './studioModel'
import type { StudioView } from './studioModel'
import { confirmAndMerge, deleteSwarmSession, sendMemberSteer } from './studioActions'
import './studio.css'

/** Events this space renders; everything else still triggers a snapshot refresh. */
const STUDIO_EVENTS: ReadonlySet<string> = new Set<string>([
  'tool.started',
  'tool.completed',
  'board.message.created',
  'merge.updated',
  'card.updated',
])

/** Fallback refresh: some backend slices (new cards, run start) have no event. */
const SNAPSHOT_POLL_MS = 5_000

const COLUMN_LABEL_KEYS: Record<BoardColumn, MessageKey> = {
  todo: 'studio.board.col.todo',
  doing: 'studio.board.col.doing',
  review: 'studio.board.col.review',
  blocked: 'studio.board.col.blocked',
  done: 'studio.board.col.done',
}

const CONNECTION_KEYS: Record<string, MessageKey> = {
  idle: 'team.conn.idle',
  connecting: 'titlebar.connecting',
  open: 'titlebar.connected',
  reconnecting: 'team.conn.reconnecting',
  closed: 'team.conn.closed',
}

const VIEW_LABEL_KEYS: Record<StudioView, MessageKey> = {
  mainline: 'studio.nav.view.mainline',
  board: 'studio.nav.view.board',
  timeline: 'studio.nav.view.timeline',
  merge: 'studio.nav.view.merge',
}

export interface StudioSpaceProps {
  /** Host-level error sink (the app banner / toast). */
  onError: (message: string) => void
  /** Injection point: which view opens first (defaults to the mainline). */
  initialView?: StudioView
  /** Injection point for the destructive merge confirmation (defaults to `window.confirm`). */
  confirm?: (message: string) => boolean
  /**
   * Host-level stop confirmation. When provided the space only reports the
   * intent (session + run); the shell asks the user and calls the API.
   */
  onStopRequest?: (sessionId: string, runId: string) => void
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function defaultConfirm(message: string): boolean {
  if (typeof window === 'undefined' || typeof window.confirm !== 'function') {
    return false
  }
  return window.confirm(message)
}

function ViewIcon({ view }: { view: StudioView }): JSX.Element {
  switch (view) {
    case 'board':
      return <Columns3 size={15} aria-hidden="true" />
    case 'timeline':
      return <Clock size={15} aria-hidden="true" />
    case 'merge':
      return <GitMerge size={15} aria-hidden="true" />
    case 'mainline':
    default:
      return <MessageSquare size={15} aria-hidden="true" />
  }
}

export default function StudioSpace({
  onError,
  initialView = 'mainline',
  confirm = defaultConfirm,
  onStopRequest,
}: StudioSpaceProps): JSX.Element {
  const t = useT()
  const relativeLabel = useRelativeLabel()

  /* ------------------------------ workspace ------------------------------ */
  const projects = useWorkspace(selectProjects)
  const activeProjectId = useWorkspace(selectActiveProjectId)
  const sessions = useWorkspace(selectVisibleSessions)
  const activeSessionId = useWorkspace(selectActiveSessionId)
  const activeSession = useWorkspace(selectActiveSession)
  const messages = useWorkspace(selectMessages)
  const board = useWorkspace(selectBoard)
  const runs = useWorkspace(selectRuns)
  const rejections = useWorkspace(selectRejections)

  /* -------------------------------- team --------------------------------- */
  const cards = useTeam(selectTeamCards)
  const members = useTeam(selectTeamMembers)
  const activities = useTeam(selectTeamActivities)
  const toolLogs = useTeam(selectToolLogs)
  const mergeQueue = useTeam(selectMergeQueue)
  const run = useTeam(selectTeamRun)
  const selectedCard = useTeam(selectSelectedCard)
  const logsOpen = useTeam(selectLogsOpen)
  const connection = useTeam(selectConnection)
  const teamError = useTeam(selectTeamError)
  const teamLoading = useTeam(selectTeamLoading)

  /* -------------------------------- state -------------------------------- */
  const [view, setView] = useState<StudioView>(initialView)
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [pendingText, setPendingText] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [railOpen, setRailOpen] = useState(false)
  const [memberRole, setMemberRole] = useState<RoleId | null>(null)
  const [steerText, setSteerText] = useState('')
  const [steerBusy, setSteerBusy] = useState(false)
  const [steerError, setSteerError] = useState<string | null>(null)
  const [steerNotice, setSteerNotice] = useState<string | null>(null)
  const [merging, setMerging] = useState<number | null>(null)
  const [logsErrorOnly, setLogsErrorOnly] = useState(false)
  const [roleModels, setRoleModels] = useState<Record<string, string>>({})
  const [projectMenuOpen, setProjectMenuOpen] = useState(false)
  const [branchStatus, setBranchStatus] = useState<string | null>(null)
  const [branchBusy, setBranchBusy] = useState(false)
  const [addingProject, setAddingProject] = useState(false)
  const [sessionMenu, setSessionMenu] = useState<{ id: string; top: number; right: number } | null>(null)
  const [forkingId, setForkingId] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<SwarmSession | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [now, setNow] = useState(() => Date.now())

  // Parent callbacks must not re-open the websocket: keep the newest one in a ref.
  const onErrorRef = useRef(onError)
  onErrorRef.current = onError

  /* ------------------------------- fetching ------------------------------ */
  const reload = useCallback(async (sessionId: string): Promise<void> => {
    const snapshot: SessionSnapshot = await fetchSessionSnapshot(sessionId, 0)
    workspaceStore.hydrateSnapshot(snapshot)
    teamStore.hydrateSnapshot(snapshot)
  }, [])

  useEffect(() => {
    const current = activeSessionId
    teamStore.setSession(current)
    if (current === null) {
      return undefined
    }

    let alive = true
    teamStore.setLoading(true)
    void reload(current).catch((error: unknown) => {
      if (!alive) {
        return
      }
      const message = errorMessage(error)
      teamStore.setLoading(false)
      teamStore.setError(message)
      onErrorRef.current(message)
    })

    let refreshTimer: ReturnType<typeof setTimeout> | null = null
    const scheduleRefresh = (): void => {
      if (refreshTimer !== null) {
        return
      }
      refreshTimer = setTimeout(() => {
        refreshTimer = null
        void reload(current).catch(() => undefined)
      }, 400)
    }

    let polling = false
    const pollTimer = setInterval(() => {
      if (polling) {
        return
      }
      polling = true
      void reload(current)
        .catch(() => undefined)
        .finally(() => {
          polling = false
        })
    }, SNAPSHOT_POLL_MS)

    const client = new WsClient({
      sessionId: current,
      sinceSeq: teamStore.getState().lastSeq,
      onEvent: (event) => {
        if (STUDIO_EVENTS.has(event.type)) {
          teamStore.ingestEvent(event)
        }
        scheduleRefresh()
      },
      onSnapshotRequired: async () => {
        await reload(current).catch(() => undefined)
      },
      onStateChange: (state) => {
        teamStore.setConnection(state)
      },
      onError: (cause) => {
        teamStore.setError(errorMessage(cause))
      },
    })
    client.connect()

    return () => {
      alive = false
      if (refreshTimer !== null) {
        clearTimeout(refreshTimer)
        refreshTimer = null
      }
      clearInterval(pollTimer)
      client.dispose()
    }
  }, [activeSessionId, reload])

  // Elapsed labels need a clock but the data does not: tick once a second.
  useEffect(() => {
    if (members.length === 0) {
      return undefined
    }
    const timer = setInterval(() => {
      setNow(Date.now())
    }, 1_000)
    return () => {
      clearInterval(timer)
    }
  }, [members.length])

  // Role → model is real data from the roles endpoint; failures leave it unknown.
  useEffect(() => {
    let alive = true
    void fetchRoles()
      .then((rows) => {
        if (!alive) {
          return
        }
        const next: Record<string, string> = {}
        for (const row of rows) {
          if (row.model.length > 0) {
            next[row.role] = row.model
          }
        }
        setRoleModels(next)
      })
      .catch(() => undefined)
    return () => {
      alive = false
    }
  }, [])

  // Optimistic bubble disappears as soon as the snapshot records the turn.
  useEffect(() => {
    if (pendingText !== null) {
      setPendingText(null)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messages.length])

  useEffect(() => {
    const anyOpen =
      memberRole !== null ||
      selectedCard !== null ||
      logsOpen ||
      projectMenuOpen ||
      sessionMenu !== null ||
      deleteTarget !== null
    if (!anyOpen) {
      return undefined
    }
    if (typeof window === 'undefined') {
      return undefined
    }
    const onKey = (event: KeyboardEvent): void => {
      if (event.key !== 'Escape') {
        return
      }
      setMemberRole(null)
      setSteerError(null)
      setProjectMenuOpen(false)
      setSessionMenu(null)
      setDeleteTarget(null)
      teamStore.closeCard()
      teamStore.closeLogs()
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
    }
  }, [memberRole, selectedCard, logsOpen, projectMenuOpen, sessionMenu, deleteTarget])

  // Menus close on any click that lands outside themselves and their trigger.
  useEffect(() => {
    if (!projectMenuOpen && sessionMenu === null) {
      return undefined
    }
    if (typeof document === 'undefined') {
      return undefined
    }
    const onPointerDown = (event: MouseEvent): void => {
      const target = event.target
      if (
        target instanceof Element &&
        target.closest('.kv-studio__menu, .kv-studio__proj-more, .kv-studio__sess-more') !== null
      ) {
        return
      }
      setProjectMenuOpen(false)
      setSessionMenu(null)
    }
    document.addEventListener('mousedown', onPointerDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
    }
  }, [projectMenuOpen, sessionMenu])

  /* ------------------------------- derived ------------------------------- */
  const activeProject = projects.find((project) => project.id === activeProjectId) ?? null
  const columns = useMemo(() => studioColumns(cards), [cards])
  const progress = useMemo(() => cardProgress(cards), [cards])
  const currentCard = useMemo(() => currentCardOf(cards), [cards])
  const working = useMemo(() => buildWorkingRows(members, activities), [members, activities])
  const idle = useMemo(() => idleMembers(members), [members])
  const handoff = useMemo(() => latestHandoff(board), [board])
  const timeline = useMemo(
    () => buildTimeline(activities, toolLogs, t),
    [activities, toolLogs, t]
  )
  const participantList = useMemo(() => participantRoles(cards), [cards])
  const activeRun = useMemo(() => runActiveRun(runs), [runs])
  const teammateCount = members.length
  const status = studioSessionStatus(activeSession?.status)
  const branch = branchStatus ?? branchLabel(activeSession, activeProject?.default_base_branch)
  // The project header must never say "未知" for a session that lives in the
  // default workspace (no project row yet): the name is a real, localized one.
  const headerProjectId = activeProject?.id ?? activeSession?.project_id ?? activeProjectId ?? null
  const projectName =
    activeProject?.name ??
    (headerProjectId === DEFAULT_PROJECT_ID
      ? t('studio.nav.defaultWorkspace')
      : (headerProjectId ?? t('studio.common.unknown')))
  const noProjects = projects.length === 0
  const addProjectLabel = addingProject ? t('common.loading') : t('studio.nav.addProject')
  const projectMeta =
    branch !== null && branch.length > 0
      ? t('studio.nav.projectMeta', { branch, count: sessions.length })
      : t('studio.nav.sessionCount', { count: sessions.length })
  const modeLine = [
    activeSession?.agent_mode === 'collab' ? t('studio.nav.mode.collab') : t('studio.nav.mode.chat'),
    run !== null ? t('studio.nav.run', { id: shortId(run.id, 8) }) : null,
  ]
    .filter((part): part is string => part !== null && part.length > 0)
    .join(' · ')
  const kickerParts: string[] = []
  if (activeSession !== null) {
    kickerParts.push(t('studio.head.session', { id: shortId(activeSession.id, 6) }))
  }
  if (run !== null) {
    kickerParts.push(t('studio.nav.run', { id: shortId(run.id, 8) }))
  }
  if (run !== null && run.currentWave !== null) {
    kickerParts.push(t('studio.head.wave', { n: run.currentWave }))
  }
  const kicker = kickerParts.join(' · ')

  const draftKey = activeSessionId ?? '__studio_none__'
  const draft = drafts[draftKey] ?? ''
  const filteredLogs = logsErrorOnly
    ? toolLogs.filter((log) => log.status === 'error' || log.status === 'blocked')
    : toolLogs
  const member = memberRole === null ? null : (members.find((item) => item.role === memberRole) ?? null)
  const liveLabel = connection === 'open' ? t('studio.rail.live') : t(CONNECTION_KEYS[connection] ?? 'studio.rail.live')

  /* ------------------------------ callbacks ------------------------------ */
  const handleSelectSession = useCallback((sessionId: string): void => {
    if (sessionId === activeSessionId) {
      return
    }
    setMemberRole(null)
    setSteerError(null)
    setSteerNotice(null)
    workspaceStore.setActiveSession(sessionId)
  }, [activeSessionId])

  const handleCreateSession = useCallback(async (): Promise<void> => {
    const projectId = activeSession?.project_id ?? activeProjectId
    if (projectId === null) {
      onErrorRef.current(t('studio.head.emptyNoProject'))
      return
    }
    setCreating(true)
    try {
      const created = await createSwarmSession(projectId, {
        title: t('studio.session.newTitle'),
        agentMode: 'collab',
      })
      workspaceStore.setSessions([created, ...workspaceStore.getState().sessions])
      workspaceStore.setActiveSession(created.id)
    } catch (error) {
      onErrorRef.current(t('studio.session.createFailed', { message: errorMessage(error) }))
    } finally {
      setCreating(false)
    }
  }, [activeProjectId, activeSession, t])

  const handleAddProject = useCallback(async (): Promise<void> => {
    setProjectMenuOpen(false)
    setAddingProject(true)
    try {
      const added = await pickAndAddProject()
      // Cancelled picker: nothing to report, nothing to select.
      if (added !== null) {
        workspaceStore.setProjects([...workspaceStore.getState().projects.filter((item) => item.id !== added.id), added])
        workspaceStore.setActiveProject(added.id)
        setBranchStatus(null)
      }
    } catch (error) {
      onErrorRef.current(t('studio.nav.addProjectFailed', { message: errorMessage(error) }))
    } finally {
      setAddingProject(false)
    }
  }, [t])

  const handleRefreshBranch = useCallback(async (): Promise<void> => {
    setProjectMenuOpen(false)
    const projectId = activeProject?.id ?? activeSession?.project_id ?? null
    if (projectId === null) {
      return
    }
    setBranchBusy(true)
    try {
      const git = await fetchProjectGitStatus(projectId)
      setBranchStatus(git.current_branch.length > 0 ? git.current_branch : null)
    } catch (error) {
      onErrorRef.current(t('studio.nav.branchFailed', { message: errorMessage(error) }))
    } finally {
      setBranchBusy(false)
    }
  }, [activeProject, activeSession, t])

  const handleForkSession = useCallback(
    async (sessionId: string): Promise<void> => {
      setSessionMenu(null)
      setForkingId(sessionId)
      try {
        const forked = await forkSwarmSession(sessionId, { inheritMemory: true })
        workspaceStore.setSessions([forked, ...workspaceStore.getState().sessions])
        workspaceStore.setActiveSession(forked.id)
      } catch (error) {
        onErrorRef.current(t('studio.session.forkFailed', { message: errorMessage(error) }))
      } finally {
        setForkingId(null)
      }
    },
    [t]
  )

  const handleDeleteSession = useCallback(async (): Promise<void> => {
    const target = deleteTarget
    if (target === null) {
      return
    }
    setDeleting(true)
    try {
      await deleteSwarmSession(target.id)
      const remaining = workspaceStore.getState().sessions.filter((session) => session.id !== target.id)
      const wasActive = workspaceStore.getState().activeSessionId === target.id
      workspaceStore.setSessions(remaining)
      if (wasActive) {
        // Move to the next visible session, otherwise fall back to the empty state.
        const next =
          remaining.find((session) => session.archived_at === null || session.archived_at === undefined) ?? null
        workspaceStore.setActiveSession(next?.id ?? null)
      }
      setDeleteTarget(null)
    } catch (error) {
      onErrorRef.current(t('studio.session.deleteFailed', { message: errorMessage(error) }))
    } finally {
      setDeleting(false)
    }
  }, [deleteTarget, t])

  const handleStop = useCallback(async (): Promise<void> => {
    if (activeSessionId === null || activeRun === null) {
      return
    }
    // The shell owns the confirmation; without it, keep the direct path.
    if (onStopRequest !== undefined) {
      onStopRequest(activeSessionId, activeRun.id)
      return
    }
    try {
      await stopRun(activeSessionId, activeRun.id)
      await reload(activeSessionId)
    } catch (error) {
      onErrorRef.current(errorMessage(error))
    }
  }, [activeRun, activeSessionId, onStopRequest, reload])

  const handleComposerSteer = useCallback(
    async (text: string): Promise<void> => {
      if (activeSessionId === null) {
        return
      }
      try {
        const ok = await steerActiveRun(activeSessionId, text)
        if (!ok) {
          onErrorRef.current(t('chat.steerNoActive'))
        }
      } catch (error) {
        onErrorRef.current(errorMessage(error))
      }
    },
    [activeSessionId, t]
  )

  const handleMerge = useCallback(
    async (row: MergeQueueView): Promise<void> => {
      if (activeSessionId === null) {
        return
      }
      setMerging(row.id)
      try {
        const outcome = await confirmAndMerge({
          sessionId: activeSessionId,
          runId: run?.id ?? null,
          message: t('studio.merge.confirm', { branch: row.branch, target: row.targetBranch }),
          confirm,
          reload: () => reload(activeSessionId),
        })
        if (outcome === 'no-run') {
          onErrorRef.current(t('studio.merge.noRun'))
        }
      } catch (error) {
        onErrorRef.current(errorMessage(error))
      } finally {
        setMerging(null)
      }
    },
    [activeSessionId, confirm, reload, run, t]
  )

  const handleMemberSteer = useCallback(
    async (event: FormEvent<HTMLFormElement>): Promise<void> => {
      event.preventDefault()
      if (activeSessionId === null) {
        return
      }
      setSteerError(null)
      setSteerNotice(null)
      setSteerBusy(true)
      try {
        const ok = await sendMemberSteer({
          text: steerText,
          steer: (text) => steerActiveRun(activeSessionId, text),
        })
        if (!ok) {
          const reason = steerText.trim().length === 0 ? t('studio.member.steerEmpty') : t('chat.steerNoActive')
          setSteerError(t('studio.member.steerFailed', { message: reason }))
          onErrorRef.current(reason)
          return
        }
        setSteerNotice(t('studio.member.steerSent'))
        setSteerText('')
        await reload(activeSessionId)
      } catch (error) {
        const message = errorMessage(error)
        setSteerError(t('studio.member.steerFailed', { message }))
        onErrorRef.current(message)
      } finally {
        setSteerBusy(false)
      }
    },
    [activeSessionId, reload, steerText, t]
  )

  const openMember = useCallback((role: RoleId): void => {
    setMemberRole(role)
    setSteerError(null)
    setSteerNotice(null)
    setSteerText('')
  }, [])

  const closeContentDrawers = useCallback((): void => {
    setMemberRole(null)
    teamStore.closeCard()
    teamStore.closeLogs()
  }, [])

  /* -------------------------------- render ------------------------------- */
  const navViewCount = (target: StudioView): number => {
    if (target === 'mainline') {
      return messages.length
    }
    if (target === 'board') {
      return cards.length
    }
    if (target === 'merge') {
      return mergeQueue.length
    }
    return 0
  }

  return (
    <div className="kv-studio" data-view={view} data-session-id={activeSessionId ?? ''}>
      <nav className="kv-studio__nav" aria-label={t('studio.nav.aria')}>
        <div className="kv-studio__proj">
          <Portrait role="architect" size={28} />
          <span className="kv-studio__proj-txt">
            <span className="kv-studio__proj-name" title={projectName}>
              {projectName}
            </span>
            <span className="kv-studio__proj-path" title={activeProject?.root_path ?? ''}>
              {projectMeta}
            </span>
          </span>
          <span className="kv-studio__menu-anchor">
            <button
              type="button"
              className="kv-icon-btn kv-studio__proj-more"
              aria-label={t('studio.nav.projectMenu')}
              aria-expanded={projectMenuOpen}
              onClick={() => {
                setProjectMenuOpen((open) => !open)
                setSessionMenu(null)
              }}
            >
              <MoreHorizontal size={15} aria-hidden="true" />
            </button>
            {projectMenuOpen ? (
              <div className="kv-studio__menu" role="menu" aria-label={t('studio.nav.projectMenu')}>
                <button
                  type="button"
                  role="menuitem"
                  className="kv-studio__menu-item"
                  disabled={addingProject}
                  onClick={() => {
                    void handleAddProject()
                  }}
                >
                  <Plus size={13} aria-hidden="true" />
                  <span>{t('studio.nav.addProject')}</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  className="kv-studio__menu-item"
                  disabled={branchBusy || (activeProject === null && activeSession === null)}
                  onClick={() => {
                    void handleRefreshBranch()
                  }}
                >
                  <GitMerge size={13} aria-hidden="true" />
                  <span>{branchBusy ? t('studio.nav.branchRefreshing') : t('studio.nav.refreshBranch')}</span>
                </button>
              </div>
            ) : null}
          </span>
        </div>

        <div className="kv-studio__nav-label">
          <span>{t('studio.nav.sessions')}</span>
          <button
            type="button"
            className="kv-studio__nav-add"
            onClick={() => {
              void handleCreateSession()
            }}
            disabled={creating || (activeProjectId === null && activeSession === null)}
            aria-label={t('studio.nav.newSession')}
          >
            <Plus size={13} aria-hidden="true" />
          </button>
        </div>

        <div className="kv-studio__sessions">
          {sessions.map((session) => {
            const rowStatus = studioSessionStatus(session.status)
            const sessionCards = session.cards ?? null
            const menuOpen = sessionMenu?.id === session.id
            return (
              <div className="kv-studio__sess-row" key={session.id}>
                <button
                  type="button"
                  className={session.id === activeSessionId ? 'kv-studio__sess is-active' : 'kv-studio__sess'}
                  aria-current={session.id === activeSessionId ? 'true' : undefined}
                  onClick={() => {
                    handleSelectSession(session.id)
                  }}
                >
                  <span className="kv-studio__sess-title" title={session.title}>
                    {session.title.length > 0 ? session.title : t('studio.session.untitled')}
                  </span>
                  <span className="kv-studio__sess-id">{shortId(session.id, 4)}</span>
                  <span className="kv-studio__sess-sub">
                    <i className="kv-studio__dot" data-status={rowStatus.tone} aria-hidden="true" />
                    <span>{t(rowStatus.key)}</span>
                    {sessionCards !== null && sessionCards.total > 0 ? (
                      <span className="kv-studio__sess-progress">
                        {t('studio.session.progress', {
                          done: sessionCards.done,
                          total: sessionCards.total,
                        })}
                      </span>
                    ) : null}
                  </span>
                </button>
                <span className="kv-studio__menu-anchor">
                  <button
                    type="button"
                    className="kv-icon-btn kv-studio__sess-more"
                    aria-label={t('studio.session.menu')}
                    aria-expanded={menuOpen}
                    disabled={forkingId === session.id}
                    onClick={(event) => {
                      setProjectMenuOpen(false)
                      if (menuOpen) {
                        setSessionMenu(null)
                        return
                      }
                      // Fixed positioning: the session list scrolls, so an
                      // absolutely positioned menu would be clipped by it.
                      const rect = event.currentTarget.getBoundingClientRect()
                      setSessionMenu({
                        id: session.id,
                        top: Math.round(rect.bottom + 4),
                        right: Math.round(Math.max(8, window.innerWidth - rect.right)),
                      })
                    }}
                  >
                    <MoreHorizontal size={14} aria-hidden="true" />
                  </button>
                </span>
              </div>
            )
          })}
          {sessions.length === 0 ? (
            <p className="kv-studio__nav-empty">{t('studio.head.empty')}</p>
          ) : null}
        </div>

        <button
          type="button"
          className="kv-studio__new"
          onClick={() => {
            void handleCreateSession()
          }}
          disabled={creating || (activeProjectId === null && activeSession === null)}
        >
          <Plus size={13} aria-hidden="true" />
          <span>{t('studio.nav.newSession')}</span>
        </button>

        {/* Empty workspace: the next step is one click away, not only inside
            the project three-dot menu. */}
        {noProjects ? (
          <button
            type="button"
            className="kv-studio__add-proj"
            data-testid="studio-add-project-nav"
            disabled={addingProject}
            onClick={() => {
              void handleAddProject()
            }}
          >
            <FolderPlus size={13} aria-hidden="true" />
            <span>{addProjectLabel}</span>
          </button>
        ) : null}

        <div className="kv-studio__group">
          <div className="kv-studio__nav-label">
            <span>{t('studio.nav.views')}</span>
          </div>
          {STUDIO_VIEWS.map((target) => {
            const count = navViewCount(target)
            const hot = target === 'merge' && count > 0
            return (
              <button
                type="button"
                key={target}
                className="kv-studio__item"
                aria-current={view === target ? 'page' : undefined}
                onClick={() => {
                  setView(target)
                }}
              >
                <ViewIcon view={target} />
                <span>{t(VIEW_LABEL_KEYS[target])}</span>
                {count > 0 ? (
                  <span className={hot ? 'kv-studio__count kv-studio__count--hot' : 'kv-studio__count'}>
                    {count}
                  </span>
                ) : null}
              </button>
            )
          })}
        </div>

        <div className="kv-studio__group">
          <div className="kv-studio__nav-label">
            <span>{t('studio.nav.team')}</span>
          </div>
          {activeSession !== null && teammateCount > 0 ? (
            <div className="kv-studio__team">
              <span className="kv-studio__stack">
                {members.slice(0, 4).map((item) => (
                  <button
                    type="button"
                    key={item.role}
                    className="kv-studio__stack-item"
                    onClick={() => {
                      openMember(item.role)
                    }}
                    aria-label={t(roleKey(item.role))}
                  >
                    <Portrait role={item.role} size={24} offline={item.presence === 'offline'} />
                  </button>
                ))}
              </span>
              <span className="kv-studio__team-meta">
                <b>{t('studio.nav.members', { count: teammateCount })}</b>
                <span>{t('studio.nav.idle', { count: idle.length })}</span>
              </span>
            </div>
          ) : (
            <p className="kv-studio__nav-empty">{t('studio.rail.noSession')}</p>
          )}
        </div>

        <div className="kv-studio__foot">
          <button
            type="button"
            className="kv-studio__captain"
            onClick={() => {
              openMember('architect')
            }}
          >
            <Portrait role="architect" size={28} />
            <span className="kv-studio__captain-txt">
              <span className="kv-studio__captain-name">{t('studio.nav.captain')}</span>
              <span className="kv-studio__captain-plan">{modeLine}</span>
            </span>
          </button>
        </div>
      </nav>

      {sessionMenu !== null ? (
        <div
          className="kv-studio__menu kv-studio__menu--fixed"
          role="menu"
          aria-label={t('studio.session.menu')}
          style={{ top: sessionMenu.top, right: sessionMenu.right }}
        >
          <button
            type="button"
            role="menuitem"
            className="kv-studio__menu-item"
            onClick={() => {
              void handleForkSession(sessionMenu.id)
            }}
          >
            <ArrowUpRight size={13} aria-hidden="true" />
            <span>{t('studio.session.fork')}</span>
          </button>
          <button
            type="button"
            role="menuitem"
            className="kv-studio__menu-item kv-studio__menu-item--danger"
            onClick={() => {
              const target = sessions.find((session) => session.id === sessionMenu.id) ?? null
              setSessionMenu(null)
              if (target !== null) {
                setDeleteTarget(target)
              }
            }}
          >
            <X size={13} aria-hidden="true" />
            <span>{t('studio.session.delete')}</span>
          </button>
        </div>
      ) : null}

      <div className="kv-studio__canvas" data-view={view}>
        {view === 'mainline' ? (
          <section className="kv-studio__stream" aria-label={t('studio.nav.view.mainline')}>
            {activeSession === null ? (
              <div className="kv-empty">
                <h2 className="kv-studio__empty-title">{t('studio.head.noSession')}</h2>
                <p>{noProjects ? t('studio.head.emptyNoProject') : t('studio.head.empty')}</p>
                {noProjects ? (
                  <button
                    type="button"
                    className="kv-btn kv-btn--primary kv-btn--sm"
                    data-testid="studio-add-project-empty"
                    disabled={addingProject}
                    onClick={() => {
                      void handleAddProject()
                    }}
                  >
                    <FolderPlus size={13} aria-hidden="true" />
                    {addProjectLabel}
                  </button>
                ) : null}
              </div>
            ) : (
              <>
                <header className="kv-studio__head">
                  <div className="kv-studio__head-main">
                    <div className="kv-studio__kicker">{kicker}</div>
                    <h1 className="kv-studio__title">{activeSession.title}</h1>
                    <div className="kv-studio__meta">
                      <span className="kv-studio__chip" data-status={status.tone}>
                        <i className="kv-studio__dot" data-status={status.tone} aria-hidden="true" />
                        {t(status.key)}
                      </span>
                      {progress.total > 0 ? (
                        <span className="kv-studio__progress">
                          {t('studio.session.progress', { done: progress.done, total: progress.total })}
                        </span>
                      ) : null}
                    </div>
                  </div>
                  <div className="kv-studio__who" aria-label={t('studio.head.members')}>
                    {participantList.map((role) => (
                      <span key={role} className="kv-studio__who-item">
                        <Portrait role={role} size={28} />
                      </span>
                    ))}
                  </div>
                  <button
                    type="button"
                    className="kv-btn kv-btn--sm kv-studio__rail-toggle"
                    aria-pressed={railOpen}
                    onClick={() => {
                      setRailOpen((open) => !open)
                    }}
                  >
                    {t('studio.head.rail')}
                  </button>
                </header>
                <div className="kv-studio__mainline kv-scroll">
                  <Mainline
                    sessionId={activeSessionId}
                    messages={messages as ChatTurn[]}
                    board={board as BoardMessage[]}
                    runs={runs as SnapshotRun[]}
                    rejections={rejections as CardRejection[]}
                    pendingText={pendingText}
                    mode="studio"
                    onLocateCard={(cardId) => {
                      teamStore.openCard(cardId)
                    }}
                  />
                </div>
                <div className="kv-studio__composer">
                  <Composer
                    projectId={activeSession.project_id ?? activeProjectId}
                    sessionId={activeSessionId}
                    value={draft}
                    onChange={(text) => {
                      setDrafts((current) => ({ ...current, [draftKey]: text }))
                    }}
                    runActive={activeRun !== null}
                    onOptimistic={(text) => {
                      setPendingText(text)
                    }}
                    onSent={() => {
                      if (activeSessionId !== null) {
                        void reload(activeSessionId).catch(() => undefined)
                      }
                    }}
                    onSnapshotStale={() => {
                      if (activeSessionId !== null) {
                        void reload(activeSessionId).catch(() => undefined)
                      }
                    }}
                    onStop={() => {
                      void handleStop()
                    }}
                    onSteer={handleComposerSteer}
                    onNewChat={() => {
                      void handleCreateSession()
                    }}
                    onManageModels={() => {
                      settingsStore.open('models')
                    }}
                    onError={onError}
                  />
                </div>
              </>
            )}
          </section>
        ) : null}

        {view === 'board' ? (
          <section className="kv-studio__view" aria-label={t('studio.board.aria')}>
            <header className="kv-studio__view-head">
              <div>
                <div className="kv-studio__kicker">{t('studio.board.kicker', { count: cards.length })}</div>
                <h1 className="kv-studio__view-title">{t('studio.nav.view.board')}</h1>
              </div>
            </header>
            <div className="kv-studio__board kv-scroll">
              {columns.map((column) => (
                <div className="kv-studio__col" key={column.column} data-column={column.column}>
                  <div className="kv-studio__col-head">
                    <span>{t(COLUMN_LABEL_KEYS[column.column])}</span>
                    <span className="kv-studio__col-n">{column.count}</span>
                  </div>
                  <div className="kv-studio__cards">
                    {column.cards.length === 0 ? (
                      <p className="kv-studio__col-empty">{t('studio.board.empty')}</p>
                    ) : (
                      column.cards.map((card) => (
                        <button
                          type="button"
                          className="kv-studio__kcard"
                          key={card.id}
                          data-column={card.column}
                          aria-label={t('studio.card.aria', { id: card.id })}
                          onClick={() => {
                            teamStore.openCard(card.id)
                          }}
                        >
                          <span className="kv-studio__kcard-id">
                            <i className="kv-studio__role-dot" data-role={card.role} aria-hidden="true" />
                            {card.id}
                          </span>
                          <span className="kv-studio__kcard-title">{card.title}</span>
                          <span className="kv-studio__kcard-foot">
                            <Portrait role={card.role} size={18} />
                            <span>{t(roleKey(card.role))}</span>
                            <span className="kv-studio__kcard-sep">{t(cardStatusLabel(card))}</span>
                          </span>
                        </button>
                      ))
                    )}
                  </div>
                </div>
              ))}
            </div>
          </section>
        ) : null}

        {view === 'timeline' ? (
          <section className="kv-studio__view" aria-label={t('studio.timeline.aria')}>
            <header className="kv-studio__view-head">
              <div>
                <div className="kv-studio__kicker">
                  {t('studio.timeline.kicker', { count: activities.length + toolLogs.length })}
                </div>
                <h1 className="kv-studio__view-title">{t('studio.nav.view.timeline')}</h1>
              </div>
            </header>
            {timeline.length === 0 ? (
              <div className="kv-empty">{t('studio.timeline.empty')}</div>
            ) : (
              <div className="kv-studio__timeline">
                {timeline.map((group) => (
                  <div className="kv-studio__tl-group" key={group.minute}>
                    <div className="kv-studio__tl-minute">{group.minute}</div>
                    <div className="kv-studio__tl-rows">
                      {group.entries.map((entry) => (
                        <div
                          className="kv-studio__tl-row"
                          key={entry.id}
                          data-ok={entry.ok ? 'true' : 'false'}
                        >
                          {entry.role !== null ? (
                            <Portrait role={entry.role} size={26} />
                          ) : (
                            <span className="kv-studio__tl-dot" aria-hidden="true" />
                          )}
                          <div className="kv-studio__tl-body">
                            <span className="kv-studio__tl-text">{entry.text}</span>
                            {entry.meta !== null && entry.meta.length > 0 ? (
                              <span className="kv-studio__tl-meta">{entry.meta}</span>
                            ) : null}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        ) : null}

        {view === 'merge' ? (
          <section className="kv-studio__view" aria-label={t('studio.merge.aria')}>
            <header className="kv-studio__view-head">
              <div>
                <div className="kv-studio__kicker">{t('studio.merge.kicker', { count: mergeQueue.length })}</div>
                <h1 className="kv-studio__view-title">{t('studio.nav.view.merge')}</h1>
              </div>
            </header>
            {mergeQueue.length === 0 ? (
              <div className="kv-empty">{t('studio.merge.empty')}</div>
            ) : (
              <div className="kv-studio__merge">
                {mergeQueue.map((row) => {
                  const statusKey = mergeStatusKey(row.status)
                  const mergeable = canMergeRow(row.status)
                  return (
                    <div className="kv-studio__merge-row" key={row.id} data-status={row.status}>
                      <div className="kv-studio__merge-br">
                        <span className="kv-mono">{row.branch}</span>
                        <small>{t('studio.merge.target', { branch: row.targetBranch })}</small>
                      </div>
                      <div className="kv-studio__merge-what">
                        <span>{row.detail.length > 0 ? clipText(row.detail, 120) : t('studio.common.none')}</span>
                        {row.conflictFiles.length > 0 ? (
                          <small>{t('studio.merge.conflictFiles', { count: row.conflictFiles.length })}</small>
                        ) : null}
                      </div>
                      <div className="kv-studio__merge-act">
                        <span className="kv-studio__chip" data-merge-status={row.status}>
                          {statusKey !== null ? t(statusKey) : t('studio.common.unknown')}
                        </span>
                        <button
                          type="button"
                          className="kv-btn kv-btn--sm"
                          disabled={!mergeable || run === null || merging === row.id}
                          title={run === null ? t('studio.merge.noRun') : undefined}
                          onClick={() => {
                            void handleMerge(row)
                          }}
                        >
                          {merging === row.id ? t('studio.merge.merging') : t('studio.merge.button')}
                        </button>
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </section>
        ) : null}

        {view === 'mainline' ? (
          <aside
            className="kv-studio__rail"
            data-open={railOpen ? 'true' : 'false'}
            aria-label={t('studio.rail.aria')}
          >
            <div className="kv-studio__rail-head">
              <h2>{t('studio.rail.title')}</h2>
              {/* No session = no stream, so don't report "已断开/尚未连接" as a fault. */}
              {activeSessionId !== null ? (
                <span className="kv-studio__live">
                  <i
                    className="kv-studio__dot"
                    data-status={working.length > 0 ? 'live' : 'idle'}
                    aria-hidden="true"
                  />
                  {liveLabel}
                </span>
              ) : null}
              <button
                type="button"
                className="kv-icon-btn kv-studio__rail-close"
                onClick={() => {
                  setRailOpen(false)
                }}
                aria-label={t('studio.common.close')}
              >
                <X size={14} aria-hidden="true" />
              </button>
            </div>
            <div className="kv-studio__rail-body kv-scroll">
              <section className="kv-studio__sec">
                <div className="kv-studio__sec-title">
                  <span>{t('studio.rail.working')}</span>
                  <span className="kv-studio__count">{working.length}</span>
                </div>
                {activeSession === null ? (
                  <p className="kv-studio__rail-empty">{t('studio.rail.noSession')}</p>
                ) : working.length === 0 ? (
                  <p className="kv-studio__rail-empty">
                    {teamLoading ? t('team.loading') : t('studio.rail.workingEmpty')}
                  </p>
                ) : (
                  working.map((row) => {
                    const elapsed = elapsedLabel(row.sinceTs, now)
                    return (
                      <button
                        type="button"
                        className="kv-studio__work"
                        key={row.role}
                        onClick={() => {
                          openMember(row.role)
                        }}
                      >
                        <Portrait role={row.role} size={32} activity={row.activity} />
                        <span className="kv-studio__work-meta">
                          <span className="kv-studio__work-top">
                            <b>{t(roleKey(row.role))}</b>
                            <span className="kv-studio__work-verb">{t(ACTIVITY_LABEL_KEYS[row.activity])}</span>
                          </span>
                          <span className="kv-studio__work-what">{row.target.length > 0 ? clipText(row.target, 46) : t('studio.common.none')}</span>
                        </span>
                        {elapsed.length > 0 ? <span className="kv-studio__elapsed">{elapsed}</span> : null}
                      </button>
                    )
                  })
                )}
                {idle.length > 0 ? (
                  <div className="kv-studio__idle">
                    <i className="kv-studio__dot" data-status="idle" aria-hidden="true" />
                    <span>
                      {t('studio.rail.idle', {
                        names: idle
                          .slice(0, 4)
                          .map((item) => t(roleKey(item.role)))
                          .join(' · '),
                        count: idle.length,
                      })}
                    </span>
                  </div>
                ) : null}
              </section>

              <section className="kv-studio__handoff">
                <div className="kv-studio__sec-title">
                  <span>{t('studio.rail.handoff')}</span>
                </div>
                {handoff === null ? (
                  <p className="kv-studio__rail-empty">{t('studio.rail.handoffEmpty')}</p>
                ) : (
                  <>
                    <div className="kv-studio__handoff-line">
                      <HandoffAvatar actor={handoff.from} />
                      <span className="kv-studio__wire" aria-hidden="true" />
                      <HandoffAvatar actor={handoff.to} />
                    </div>
                    <p className="kv-studio__handoff-text">
                      <b>
                        {t('studio.rail.handoffLine', {
                          from: handoffName(handoff.from, t),
                          to: handoff.to !== null ? handoffName(handoff.to, t) : t('studio.common.unknown'),
                          time: relativeLabel(handoff.at),
                        })}
                      </b>
                    </p>
                    <p className="kv-studio__handoff-body">{handoff.body}</p>
                  </>
                )}
              </section>

              <section className="kv-studio__rail-card">
                <div className="kv-studio__rail-card-head">
                  <span>{t('studio.rail.currentTask')}</span>
                  {currentCard !== null ? <span className="kv-mono">{currentCard.id}</span> : null}
                </div>
                {currentCard === null ? (
                  <p className="kv-studio__rail-empty">{t('studio.rail.noTask')}</p>
                ) : (
                  <>
                    <strong>{currentCard.title}</strong>
                    <div className="kv-studio__segments" aria-hidden="true">
                      {Array.from({ length: progress.total }, (_, index) => (
                        <i
                          key={index}
                          className={
                            index < progress.done
                              ? 'is-done'
                              : index === progress.done
                                ? 'is-now'
                                : ''
                          }
                        />
                      ))}
                    </div>
                    <div className="kv-studio__stat">
                      <span>{t('studio.rail.progress', { done: progress.done, total: progress.total })}</span>
                      {currentCard.worktreeBranch !== null ? (
                        <span className="kv-mono">{clipText(currentCard.worktreeBranch, 22)}</span>
                      ) : null}
                    </div>
                  </>
                )}
              </section>

              <div className="kv-studio__links">
                <button
                  type="button"
                  className="kv-studio__link"
                  onClick={() => {
                    teamStore.openLogs()
                  }}
                >
                  <Terminal size={14} aria-hidden="true" />
                  <span>{t('studio.rail.logs')}</span>
                  <span className="kv-studio__count">{toolLogs.length}</span>
                </button>
                <button
                  type="button"
                  className="kv-studio__link"
                  onClick={() => {
                    setView('merge')
                  }}
                >
                  <GitMerge size={14} aria-hidden="true" />
                  <span>{t('studio.rail.mergeQueue')}</span>
                  {mergeQueue.length > 0 ? (
                    <span className="kv-studio__count kv-studio__count--hot">{mergeQueue.length}</span>
                  ) : null}
                </button>
                <button
                  type="button"
                  className="kv-studio__link"
                  onClick={() => {
                    setView('board')
                  }}
                >
                  <LayoutList size={14} aria-hidden="true" />
                  <span>{t('studio.rail.openBoard')}</span>
                  <ArrowUpRight size={12} aria-hidden="true" />
                </button>
              </div>
            </div>
          </aside>
        ) : null}

        {teamError !== null ? (
          <div className="kv-studio__banner" role="status">
            <span>{teamError}</span>
            <button
              type="button"
              className="kv-icon-btn"
              onClick={() => {
                teamStore.setError(null)
              }}
              aria-label={t('studio.common.close')}
            >
              <X size={13} aria-hidden="true" />
            </button>
          </div>
        ) : null}
      </div>

      {selectedCard !== null ? (
        <div className="kv-studio__drawer" role="dialog" aria-modal="true" aria-label={t('studio.card.aria', { id: selectedCard.id })}>
          <div className="kv-studio__drawer-head">
            <h2>{t('studio.nav.view.board')}</h2>
            <span className="kv-mono">{selectedCard.id}</span>
            <button type="button" className="kv-icon-btn" onClick={closeContentDrawers} aria-label={t('studio.common.close')}>
              <X size={14} aria-hidden="true" />
            </button>
          </div>
          <div className="kv-studio__drawer-body kv-scroll">
            <h3 className="kv-studio__drawer-title">{selectedCard.title}</h3>
            {selectedCard.summary.length > 0 ? (
              <p className="kv-studio__drawer-text">{selectedCard.summary}</p>
            ) : null}
            <dl className="kv-studio__kv">
              <dt>{t('studio.card.status')}</dt>
              <dd>{t(cardStatusLabel(selectedCard))}</dd>
              <dt>{t('studio.card.owner')}</dt>
              <dd>{t(roleKey(selectedCard.role))}</dd>
              <dt>{t('studio.card.evidence')}</dt>
              <dd>{selectedCard.evidenceCount}</dd>
              <dt>{t('studio.card.branch')}</dt>
              <dd>{selectedCard.worktreeBranch ?? t('studio.common.unknown')}</dd>
              <dt>{t('studio.card.files')}</dt>
              <dd>
                {selectedCard.ownership.length > 0
                  ? selectedCard.ownership.join(' · ')
                  : t('studio.common.none')}
              </dd>
              {selectedCard.blockedReason !== null ? (
                <>
                  <dt>{t('studio.card.blocked')}</dt>
                  <dd>{selectedCard.blockedReason}</dd>
                </>
              ) : null}
              {selectedCard.lastRejectionReason !== null ? (
                <>
                  <dt>{t('studio.card.rejected')}</dt>
                  <dd>{selectedCard.lastRejectionReason}</dd>
                </>
              ) : null}
            </dl>
          </div>
        </div>
      ) : null}

      {member !== null ? (
        <div className="kv-studio__drawer" role="dialog" aria-modal="true" aria-label={t('studio.member.aria')}>
          <div className="kv-studio__drawer-head">
            <h2>{t(roleKey(member.role))}</h2>
            <button type="button" className="kv-icon-btn" onClick={closeContentDrawers} aria-label={t('studio.common.close')}>
              <X size={14} aria-hidden="true" />
            </button>
          </div>
          <div className="kv-studio__drawer-body kv-scroll">
            <div className="kv-studio__member-top">
              <Portrait
                role={member.role}
                size={64}
                activity={member.activity}
                offline={member.presence === 'offline'}
              />
              <span className="kv-studio__chip" data-status={member.activity === 'idle' ? 'idle' : 'live'}>
                {t(ACTIVITY_LABEL_KEYS[member.activity])}
              </span>
            </div>
            <dl className="kv-studio__kv">
              <dt>{t('studio.member.status')}</dt>
              <dd>{t(ACTIVITY_LABEL_KEYS[member.activity])}</dd>
              <dt>{t('studio.member.currentCard')}</dt>
              <dd>{member.cardId !== null ? (cards.find((card) => card.id === member.cardId)?.title ?? t('studio.common.unknown')) : t('studio.member.noCard')}</dd>
              <dt>{t('studio.member.lastAction')}</dt>
              <dd>
                {member.actionKey !== undefined
                  ? t(member.actionKey)
                  : member.action.length > 0
                    ? clipText(member.action, 60)
                    : t('studio.common.none')}
              </dd>
              <dt>{t('studio.member.model')}</dt>
              <dd>{roleModels[member.role] ?? t('studio.common.unknown')}</dd>
            </dl>
            <form className="kv-studio__steer" onSubmit={(event) => void handleMemberSteer(event)}>
              <label className="kv-studio__steer-label" htmlFor="kv-studio-steer-input">
                {t('studio.member.steer')}
              </label>
              <div className="kv-studio__steer-row">
                <input
                  id="kv-studio-steer-input"
                  className="kv-studio__steer-input"
                  value={steerText}
                  onChange={(event) => {
                    setSteerText(event.target.value)
                  }}
                  placeholder={t('studio.member.steerPlaceholder')}
                />
                <button className="kv-btn kv-btn--primary kv-btn--sm" type="submit" disabled={steerBusy}>
                  {t('studio.member.steerSend')}
                </button>
              </div>
              {steerError !== null ? (
                <p className="kv-studio__error" role="status">
                  {steerError}
                </p>
              ) : null}
              {steerNotice !== null ? (
                <p className="kv-studio__ok" role="status">
                  {steerNotice}
                </p>
              ) : null}
            </form>
          </div>
        </div>
      ) : null}

      {logsOpen ? (
        <div className="kv-studio__drawer" role="dialog" aria-modal="true" aria-label={t('studio.logs.aria')}>
          <div className="kv-studio__drawer-head">
            <h2>{t('studio.rail.logs')}</h2>
            <span className="kv-mono">{t('studio.logs.kicker', { count: toolLogs.length })}</span>
            <button type="button" className="kv-icon-btn" onClick={closeContentDrawers} aria-label={t('studio.common.close')}>
              <X size={14} aria-hidden="true" />
            </button>
          </div>
          <div className="kv-studio__drawer-body kv-scroll">
            <div className="kv-studio__seg kv-seg" role="group">
              <button
                type="button"
                className="kv-seg__item"
                aria-pressed={!logsErrorOnly}
                onClick={() => {
                  setLogsErrorOnly(false)
                }}
              >
                {t('studio.logs.filter.all')}
              </button>
              <button
                type="button"
                className="kv-seg__item"
                aria-pressed={logsErrorOnly}
                onClick={() => {
                  setLogsErrorOnly(true)
                }}
              >
                {t('studio.logs.filter.error')}
              </button>
            </div>
            {filteredLogs.length === 0 ? (
              <p className="kv-studio__rail-empty">{t('studio.logs.empty')}</p>
            ) : (
              filteredLogs.map((log) => <LogRow key={log.id} log={log} />)
            )}
          </div>
        </div>
      ) : null}

      {deleteTarget !== null ? (
        <div
          className="kv-studio__modal"
          role="dialog"
          aria-modal="true"
          aria-label={t('studio.session.deleteTitle')}
        >
          <div className="kv-studio__modal-box">
            <h2>{t('studio.session.deleteTitle')}</h2>
            <p>
              {t('studio.session.deleteBody', {
                title:
                  deleteTarget.title.length > 0 ? deleteTarget.title : t('studio.session.untitled'),
              })}
            </p>
            <div className="kv-studio__modal-acts">
              <button
                type="button"
                className="kv-btn kv-btn--ghost"
                disabled={deleting}
                onClick={() => {
                  setDeleteTarget(null)
                }}
              >
                {t('common.cancel')}
              </button>
              <button
                type="button"
                className="kv-btn kv-btn--danger"
                disabled={deleting}
                onClick={() => {
                  void handleDeleteSession()
                }}
              >
                {deleting ? t('common.loading') : t('studio.session.deleteConfirm')}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  )
}

/* ------------------------------ sub-components ----------------------------- */

function HandoffAvatar({ actor }: { actor: string | null }): JSX.Element {
  if (actor === null || !ROLE_IDS.includes(actor as RoleId)) {
    return <span className="kv-studio__handoff-unknown" aria-hidden="true" />
  }
  return <Portrait role={actor as RoleId} size={28} />
}

function handoffName(actor: string, t: (key: MessageKey) => string): string {
  return ROLE_IDS.includes(actor as RoleId) ? t(roleKey(actor)) : actor
}

function LogRow({ log }: { log: ToolLogView }): JSX.Element {
  const t = useT()
  return (
    <div className="kv-studio__log-row" data-status={log.status}>
      <span className="kv-studio__log-time">{formatDuration(log.durationMs ?? null) || '—'}</span>
      <span className="kv-studio__log-tool">{log.tool}</span>
      <span className="kv-studio__log-target" title={toolLogText(log)}>
        {toolLogMeta(log, t)} · {toolLogText(log)}
      </span>
    </div>
  )
}
