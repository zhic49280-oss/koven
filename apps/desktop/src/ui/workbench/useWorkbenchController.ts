import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { listApprovals, type ApprovalItem } from '@/api/approvals'
import {
  cancelSessionTurn,
  fetchProviders,
  fetchSessionUsage,
  sendTurn,
  type ProviderSummary,
  type SessionUsage,
  type TurnBody,
} from '@/api/chat'
import { fetchSessionSnapshot, listProjects, type MemberState } from '@/api/client'
import {
  buildQuickSessionInput,
  createSwarmSession,
  fetchProjectGitStatus,
  listSessions,
  sessionAgentMode,
  type SessionAgentMode,
} from '@/api/sidebar'
import { WsClient } from '@/api/wsClient'
import { afterUserTurn, reloadSnapshot, steerActiveRun, stopRun } from '@/lib/workspace/sessionActions'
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
import { useT } from '@/i18n'
import { canonicalToolName, type ProjectGitStatus, type SwarmSession, type WsEventEnvelope } from '@/types/swarm'
import { useToast } from '@/ui/primitives'
import type { OpenFileTarget, RightTabKind, TerminalCommandEntry } from './types'

export interface UseWorkbenchControllerResult {
  projects: ReturnType<typeof selectProjects>
  activeProjectId: string | null
  sessions: ReturnType<typeof selectSessions>
  defaultSessions: SwarmSession[]
  activeSessionId: string | null
  activeSession: ReturnType<typeof selectActiveSession>
  messages: ReturnType<typeof selectMessages>
  runs: ReturnType<typeof selectRuns>
  board: ReturnType<typeof selectBoard>
  members: MemberState[]
  providers: ProviderSummary[]
  selectedProviderId: string
  selectedModel: string
  usage: SessionUsage | null
  approvals: ApprovalItem[]
  gitStatusByProject: Record<string, ProjectGitStatus>
  showArchived: boolean
  setShowArchived: (next: boolean) => void
  streamingText: string
  streamingReasoning: string
  activeToolName: string | null
  pendingResponse: boolean
  optimisticUserMessage: { id: string; content: string; created_at: number } | null
  terminalEntries: TerminalCommandEntry[]
  sidebarCollapsed: boolean
  toggleSidebar: () => void
  rightDockOpen: boolean
  setRightDockOpen: (open: boolean) => void
  toggleRightDock: () => void
  rightTabs: RightTabKind[]
  activeRightTab: RightTabKind
  setActiveRightTab: (tab: RightTabKind) => void
  openRightTab: (tab: RightTabKind) => void
  closeRightTab: (tab: RightTabKind) => void
  rightMaximized: boolean
  toggleRightMaximized: () => void
  rightWidthPx: number
  setRightWidthPx: (w: number) => void
  requestedFile: OpenFileTarget | null
  requestedPreviewUrl: string | null
  refsOpen: boolean
  setRefsOpen: (open: boolean) => void
  activeWorkerCount: number | null
  totalCardCount: number | null
  leadModelLabel: string | null
  refreshProjects: () => Promise<void>
  refreshProviders: () => Promise<void>
  refreshSessions: () => Promise<void>
  refreshSnapshot: () => Promise<void>
  refreshUsage: () => Promise<void>
  refreshApprovals: () => Promise<void>
  refreshGitStatus: (projectId: string) => Promise<void>
  selectProject: (projectId: string) => Promise<void>
  selectSession: (projectId: string, sessionId: string) => Promise<void>
  createSessionInProject: (projectId: string) => Promise<void>
  setAgentModeLocal: (mode: SessionAgentMode) => void
  setModelOverride: (providerId: string, model: string) => void
  handleOpenFile: (path: string, line?: number) => void
  handleOpenPreview: (url: string) => void
  handleStopRun: (runId?: string) => Promise<void>
  handleCancelChat: () => Promise<void>
  handleSubmitTurn: (body: TurnBody) => Promise<void>
  handleSteerRun: (text: string, cardId?: string) => Promise<void>
  handleAfterTurn: () => Promise<void>
}

export function useWorkbenchController(enabled = true): UseWorkbenchControllerResult {
  const t = useT()
  const { toast } = useToast()

  const projects = useWorkspace(selectProjects)
  const activeProjectId = useWorkspace(selectActiveProjectId)
  const sessions = useWorkspace(selectSessions)
  const activeSessionId = useWorkspace(selectActiveSessionId)
  const activeSession = useWorkspace(selectActiveSession)
  const messages = useWorkspace(selectMessages)
  const runs = useWorkspace(selectRuns)
  const board = useWorkspace(selectBoard)

  const [members, setMembers] = useState<MemberState[]>([])
  const [defaultSessions, setDefaultSessions] = useState<SwarmSession[]>([])
  const [providers, setProviders] = useState<ProviderSummary[]>([])
  const [selectedProviderId, setSelectedProviderId] = useState('')
  const [selectedModel, setSelectedModel] = useState('')
  const [usage, setUsage] = useState<SessionUsage | null>(null)
  const [approvals, setApprovals] = useState<ApprovalItem[]>([])
  const [gitStatusByProject, setGitStatusByProject] = useState<Record<string, ProjectGitStatus>>({})
  const [showArchived, setShowArchived] = useState(false)
  const [streamingText, setStreamingText] = useState('')
  const [streamingReasoning, setStreamingReasoning] = useState('')
  const [activeToolName, setActiveToolName] = useState<string | null>(null)
  const [pendingResponse, setPendingResponse] = useState(false)
  const [optimisticUserMessage, setOptimisticUserMessage] = useState<{
    id: string
    content: string
    created_at: number
  } | null>(null)
  const [liveTerminalEntries, setLiveTerminalEntries] = useState<TerminalCommandEntry[]>([])
  const chatAbortRef = useRef<AbortController | null>(null)

  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [rightDockOpen, setRightDockOpen] = useState(true)
  const [rightTabs, setRightTabs] = useState<RightTabKind[]>(['swarm', 'files', 'diff', 'merges'])
  const [activeRightTab, setActiveRightTab] = useState<RightTabKind>('swarm')
  const [rightMaximized, setRightMaximized] = useState(false)
  const [rightWidthPx, setRightWidthPx] = useState(520)
  const [requestedFile, setRequestedFile] = useState<OpenFileTarget | null>(null)
  const [requestedPreviewUrl, setRequestedPreviewUrl] = useState<string | null>(null)
  const [refsOpen, setRefsOpen] = useState(false)

  const refreshGitStatus = useCallback(async (projectId: string) => {
    try {
      const status = await fetchProjectGitStatus(projectId)
      setGitStatusByProject((prev) => ({ ...prev, [projectId]: status }))
    } catch {
      // Git status may not be ready if directory was removed
    }
  }, [])

  const refreshDefaultSessions = useCallback(async (includeArchivedFlag: boolean) => {
    try {
      const list = await listSessions('default', { includeArchived: includeArchivedFlag })
      setDefaultSessions(list)
    } catch {
      // Default workspace may not exist on older backends
    }
  }, [])

  const refreshSessionsFor = useCallback(
    async (projectId: string, includeArchivedFlag: boolean) => {
      workspaceStore.setLoading({ sessions: true })
      try {
        const list = await listSessions(projectId, { includeArchived: includeArchivedFlag })
        workspaceStore.setSessions(list)
        if (projectId === 'default') {
          setDefaultSessions(list)
        }
        if (!workspaceStore.getState().activeSessionId && list.length > 0) {
          workspaceStore.setActiveSession(list[0].id)
        }
      } finally {
        workspaceStore.setLoading({ sessions: false })
      }
    },
    []
  )

  const refreshProjects = useCallback(async () => {
    workspaceStore.setLoading({ projects: true })
    try {
      const list = await listProjects()
      workspaceStore.setProjects(list)
      const currentPid = workspaceStore.getState().activeProjectId
      const resolvedPid =
        currentPid && list.some((p) => p.id === currentPid) ? currentPid : list[0]?.id ?? null
      if (resolvedPid && resolvedPid !== currentPid) {
        workspaceStore.setActiveProject(resolvedPid)
      }
      if (resolvedPid) {
        void refreshGitStatus(resolvedPid)
        await refreshSessionsFor(resolvedPid, showArchived)
      }
      if (resolvedPid !== 'default') {
        if (list.some((p) => p.id === 'default')) {
          void refreshDefaultSessions(showArchived)
        } else {
          setDefaultSessions([])
        }
      }
    } finally {
      workspaceStore.setLoading({ projects: false })
    }
  }, [refreshDefaultSessions, refreshGitStatus, refreshSessionsFor, showArchived])

  const refreshSessions = useCallback(async () => {
    const state = workspaceStore.getState()
    const pid = state.activeProjectId
    if (pid) {
      await refreshSessionsFor(pid, showArchived)
    }
    if (pid !== 'default' && state.projects.some((p) => p.id === 'default')) {
      await refreshDefaultSessions(showArchived)
    }
  }, [refreshDefaultSessions, refreshSessionsFor, showArchived])

  const refreshProviders = useCallback(async () => {
    const list = await fetchProviders()
    setProviders(list)
  }, [])

  const refreshUsage = useCallback(async () => {
    const sid = workspaceStore.getState().activeSessionId
    if (!sid) {
      setUsage(null)
      return
    }
    try {
      const u = await fetchSessionUsage(sid)
      setUsage(u)
    } catch {
      // Usage unavailable before first model turn
    }
  }, [])

  const refreshApprovals = useCallback(async () => {
    const sid = workspaceStore.getState().activeSessionId
    if (!sid) {
      setApprovals([])
      return
    }
    try {
      const resp = await listApprovals({ sessionId: sid, limit: 25 })
      setApprovals(resp.items)
    } catch {
      setApprovals([])
    }
  }, [])

  const refreshSnapshot = useCallback(async () => {
    const sid = workspaceStore.getState().activeSessionId
    if (!sid) {
      setMembers([])
      return
    }
    try {
      const snap = await fetchSessionSnapshot(sid, 0)
      workspaceStore.hydrateSnapshot(snap)
      setMembers(Array.isArray(snap.members) ? snap.members : [])
    } catch {
      // Snapshot errors surface via workspaceStore / caller toast
    }
  }, [])

  useEffect(() => {
    if (!enabled) {
      setDefaultSessions([])
      return
    }
    void refreshProjects()
    void fetchProviders()
      .then((list) => setProviders(list))
      .catch(() => {})
  }, [enabled, refreshProjects])

  useEffect(() => {
    if (!enabled || !activeSessionId) {
      chatAbortRef.current?.abort()
      chatAbortRef.current = null
      setStreamingText('')
      setStreamingReasoning('')
      setActiveToolName(null)
      setPendingResponse(false)
      setOptimisticUserMessage(null)
      setLiveTerminalEntries([])
      setApprovals([])
      setUsage(null)
      setMembers([])
      return
    }
    chatAbortRef.current?.abort()
    chatAbortRef.current = null
    setStreamingText('')
    setStreamingReasoning('')
    setActiveToolName(null)
    setPendingResponse(false)
    setOptimisticUserMessage(null)
    setLiveTerminalEntries([])
    void refreshSnapshot()
    void refreshUsage()
    void refreshApprovals()
  }, [enabled, activeSessionId, refreshSnapshot, refreshUsage, refreshApprovals])

  useEffect(() => {
    if (!activeSession) {
      return
    }
    const pId = activeSession.provider_id ?? ''
    const mId = activeSession.model ?? ''
    if (pId) {
      setSelectedProviderId(pId)
      setSelectedModel(mId)
    } else if (!selectedProviderId && providers.length > 0) {
      const firstEnabled = providers.find((p) => p.enabled)
      if (firstEnabled) {
        setSelectedProviderId(firstEnabled.id)
        setSelectedModel(firstEnabled.default_model || firstEnabled.models[0] || '')
      }
    }
  }, [activeSession, providers, selectedProviderId])

  const wsRefreshTimer = useRef<number | null>(null)

  useEffect(() => {
    if (!enabled || !activeSessionId) {
      return
    }
    const scheduleRefresh = (): void => {
      if (wsRefreshTimer.current !== null) {
        return
      }
      wsRefreshTimer.current = window.setTimeout(() => {
        wsRefreshTimer.current = null
        void refreshSnapshot()
        void refreshUsage()
      }, 220)
    }

    const client = new WsClient({
      sessionId: activeSessionId,
      onEvent: (event: WsEventEnvelope) => {
        if (event.type === 'llm.delta') {
          const reasoning =
            typeof event.payload.reasoning === 'string' ? event.payload.reasoning : ''
          if (reasoning) {
            setStreamingReasoning((prev) => prev + reasoning)
          }
          const delta =
            typeof event.payload.delta === 'string'
              ? event.payload.delta
              : typeof event.payload.text === 'string'
                ? event.payload.text
                : ''
          if (delta) {
            setStreamingText((prev) => prev + delta)
            setActiveToolName(null)
          }
          return
        }
        if (event.type === 'llm.done') {
          setStreamingText('')
          setStreamingReasoning('')
          setActiveToolName(null)
          setPendingResponse(false)
          void reloadSnapshot(activeSessionId)
          void refreshUsage()
          return
        }
        if (event.type === 'approval.requested' || event.type === 'approval.decided') {
          void refreshApprovals()
          return
        }
        if (event.type === 'tool.started' || event.type === 'tool.completed') {
          const toolName =
            typeof event.payload.tool_name === 'string'
              ? event.payload.tool_name
              : typeof event.payload.tool === 'string'
                ? event.payload.tool
                : ''
          if (event.type === 'tool.started') {
            setActiveToolName(toolName || null)
          } else {
            setActiveToolName(null)
          }
          if (canonicalToolName(toolName) === 'run_command') {
            const cmd =
              typeof event.payload.command === 'string'
                ? event.payload.command
                : typeof event.payload.summary === 'string'
                  ? event.payload.summary
                  : 'run_command'
            const out = typeof event.payload.output === 'string' ? event.payload.output : ''
            const code = typeof event.payload.exit_code === 'number' ? event.payload.exit_code : null
            setLiveTerminalEntries((prev) => [
              ...prev.slice(-120),
              {
                id: `ws-${event.seq}`,
                role: event.actor || 'architect',
                command: cmd,
                output: out,
                exitCode: code,
                status: event.type === 'tool.completed' ? 'completed' : 'running',
                timestamp: event.ts,
              },
            ])
          }
          scheduleRefresh()
          return
        }
        if (event.type === 'git.status.changed' && activeProjectId) {
          void refreshGitStatus(activeProjectId)
          return
        }
        scheduleRefresh()
      },
      onSnapshotRequired: () => {
        void refreshSnapshot()
        void refreshUsage()
      },
    })

    client.connect()
    return () => {
      client.dispose()
      if (wsRefreshTimer.current !== null) {
        window.clearTimeout(wsRefreshTimer.current)
        wsRefreshTimer.current = null
      }
    }
  }, [
    enabled,
    activeSessionId,
    activeProjectId,
    refreshSnapshot,
    refreshUsage,
    refreshApprovals,
    refreshGitStatus,
  ])

  const terminalEntries = useMemo<TerminalCommandEntry[]>(() => {
    const derived: TerminalCommandEntry[] = []
    for (const turn of messages) {
      if (!Array.isArray(turn.tool_calls_json)) {
        continue
      }
      turn.tool_calls_json.forEach((tc, idx) => {
        const rawName =
          typeof tc.name === 'string'
            ? tc.name
            : typeof tc.tool_name === 'string'
              ? tc.tool_name
              : ''
        if (canonicalToolName(rawName) === 'run_command') {
          const args =
            typeof tc.args === 'object' && tc.args !== null
              ? (tc.args as Record<string, unknown>)
              : {}
          derived.push({
            id: `turn-${turn.id}-${idx}`,
            role: turn.role,
            command: typeof args.command === 'string' ? args.command : 'run_command',
            output: typeof tc.result === 'string' ? tc.result : '',
            exitCode: typeof tc.exit_code === 'number' ? tc.exit_code : null,
            status: 'completed',
            timestamp: turn.created_at,
          })
        }
      })
    }
    return [...derived, ...liveTerminalEntries]
  }, [messages, liveTerminalEntries])

  const openRightTab = useCallback((tab: RightTabKind) => {
    setRightDockOpen(true)
    setRightTabs((prev) => (prev.includes(tab) ? prev : [...prev, tab]))
    setActiveRightTab(tab)
  }, [])

  const closeRightTab = useCallback(
    (tab: RightTabKind) => {
      setRightTabs((prev) => {
        if (prev.length <= 1) {
          return prev
        }
        const next = prev.filter((item) => item !== tab)
        if (activeRightTab === tab && next.length > 0) {
          setActiveRightTab(next[0])
        }
        return next
      })
    },
    [activeRightTab]
  )

  const handleOpenFile = useCallback(
    (path: string, line?: number) => {
      setRequestedFile({ path, line })
      openRightTab('files')
    },
    [openRightTab]
  )

  const handleOpenPreview = useCallback(
    (url: string) => {
      setRequestedPreviewUrl(url)
      openRightTab('preview')
    },
    [openRightTab]
  )

  const selectProject = useCallback(
    async (projectId: string) => {
      workspaceStore.setActiveProject(projectId)
      void refreshGitStatus(projectId)
      await refreshSessionsFor(projectId, showArchived)
    },
    [refreshGitStatus, refreshSessionsFor, showArchived]
  )

  const selectSession = useCallback(
    async (projectId: string, sessionId: string) => {
      if (workspaceStore.getState().activeProjectId !== projectId) {
        workspaceStore.setActiveProject(projectId)
        await refreshSessionsFor(projectId, showArchived)
      }
      workspaceStore.setActiveSession(sessionId)
    },
    [refreshSessionsFor, showArchived]
  )

  const createSessionInProject = useCallback(
    async (projectId: string) => {
      const project = projects.find((p) => p.id === projectId)
      if (!project) {
        return
      }
      const mode: SessionAgentMode = activeSession ? sessionAgentMode(activeSession) : 'chat'
      const created = await createSwarmSession(
        projectId,
        buildQuickSessionInput(project, t('v5.ws.newSession'), mode)
      )
      if (workspaceStore.getState().activeProjectId !== projectId) {
        workspaceStore.setActiveProject(projectId)
      }
      await refreshSessionsFor(projectId, showArchived)
      workspaceStore.setActiveSession(created.id)
    },
    [projects, activeSession, refreshSessionsFor, showArchived, t]
  )

  const setAgentModeLocal = useCallback((mode: SessionAgentMode) => {
    const state = workspaceStore.getState()
    const current = state.activeSession
    if (!current) {
      return
    }
    workspaceStore.setSessions(
      state.sessions.map((s) => (s.id === current.id ? { ...s, agent_mode: mode } : s))
    )
  }, [])

  const handleStopRun = useCallback(
    async (runId?: string) => {
      const sid = workspaceStore.getState().activeSessionId
      const activeRun =
        runId ??
        workspaceStore
          .getState()
          .runs.find((r) => r.phase !== 'done' && r.phase !== 'failed' && r.phase !== 'interrupted')
          ?.id
      if (!sid || !activeRun) {
        return
      }
      await stopRun(sid, activeRun)
    },
    []
  )

  const handleSteerRun = useCallback(
    async (text: string, _cardId?: string) => {
      const sid = workspaceStore.getState().activeSessionId
      if (!sid) {
        return
      }
      const delivered = await steerActiveRun(sid, text)
      if (!delivered) {
        toast({ tone: 'warn', title: t('v5.chat.runSteer') })
      }
    },
    [toast, t]
  )

  const handleAfterTurn = useCallback(async () => {
    const sid = workspaceStore.getState().activeSessionId
    await afterUserTurn(sid)
    await refreshUsage()
    await refreshApprovals()
  }, [refreshUsage, refreshApprovals])

  const handleSubmitTurn = useCallback(
    async (body: TurnBody) => {
      const sid = workspaceStore.getState().activeSessionId
      if (!sid) {
        return
      }
      chatAbortRef.current?.abort()
      const abort = new AbortController()
      chatAbortRef.current = abort
      setStreamingText('')
      setStreamingReasoning('')
      setActiveToolName(null)
      setOptimisticUserMessage({
        id: `optimistic-${Date.now()}`,
        content: body.content,
        created_at: Math.floor(Date.now() / 1000),
      })
      setPendingResponse(true)
      try {
        await sendTurn(sid, body, undefined, abort.signal)
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') {
          return
        }
        throw err
      } finally {
        if (chatAbortRef.current === abort) {
          chatAbortRef.current = null
        }
        await afterUserTurn(sid)
        await refreshUsage()
        await refreshApprovals()
        setPendingResponse(false)
        setStreamingText('')
        setStreamingReasoning('')
        setActiveToolName(null)
        setOptimisticUserMessage(null)
      }
    },
    [refreshUsage, refreshApprovals]
  )

  const handleCancelChat = useCallback(async () => {
    const sid = workspaceStore.getState().activeSessionId
    if (!sid) {
      return
    }
    try {
      await cancelSessionTurn(sid)
    } finally {
      chatAbortRef.current?.abort()
      chatAbortRef.current = null
      setPendingResponse(false)
      setActiveToolName(null)
      setStreamingText('')
      setStreamingReasoning('')
    }
  }, [])

  const activeWorkerCount = useMemo(() => {
    if (runs.length === 0) {
      return null
    }
    let count = 0
    for (const run of runs) {
      for (const wave of run.waves) {
        for (const card of wave.cards) {
          if (card.status === 'developing' || card.status === 'review') {
            count += 1
          }
        }
      }
    }
    return count
  }, [runs])

  const totalCardCount = useMemo(() => {
    if (runs.length === 0) {
      return null
    }
    let count = 0
    for (const run of runs) {
      for (const wave of run.waves) {
        count += wave.cards.length
      }
    }
    return count
  }, [runs])

  const leadModelLabel = useMemo(() => {
    if (selectedProviderId && selectedModel) {
      return `${selectedProviderId} / ${selectedModel}`
    }
    return null
  }, [selectedProviderId, selectedModel])

  return {
    projects,
    activeProjectId,
    sessions,
    defaultSessions,
    activeSessionId,
    activeSession,
    messages,
    runs,
    board,
    members,
    providers,
    selectedProviderId,
    selectedModel,
    usage,
    approvals,
    gitStatusByProject,
    showArchived,
    setShowArchived: (next: boolean) => {
      setShowArchived(next)
      if (activeProjectId) {
        void refreshSessionsFor(activeProjectId, next)
      }
      if (activeProjectId !== 'default' && projects.some((p) => p.id === 'default')) {
        void refreshDefaultSessions(next)
      }
    },
    streamingText,
    streamingReasoning,
    activeToolName,
    pendingResponse,
    optimisticUserMessage,
    terminalEntries,
    sidebarCollapsed,
    toggleSidebar: () => setSidebarCollapsed((c) => !c),
    rightDockOpen,
    setRightDockOpen,
    toggleRightDock: () => setRightDockOpen((o) => !o),
    rightTabs,
    activeRightTab,
    setActiveRightTab,
    openRightTab,
    closeRightTab,
    rightMaximized,
    toggleRightMaximized: () => setRightMaximized((m) => !m),
    rightWidthPx,
    setRightWidthPx,
    requestedFile,
    requestedPreviewUrl,
    refsOpen,
    setRefsOpen,
    activeWorkerCount,
    totalCardCount,
    leadModelLabel,
    refreshProjects,
    refreshProviders,
    refreshSessions,
    refreshSnapshot,
    refreshUsage,
    refreshApprovals,
    refreshGitStatus,
    selectProject,
    selectSession,
    createSessionInProject,
    setAgentModeLocal,
    setModelOverride: (providerId, model) => {
      setSelectedProviderId(providerId)
      setSelectedModel(model)
    },
    handleOpenFile,
    handleOpenPreview,
    handleStopRun,
    handleCancelChat,
    handleSubmitTurn,
    handleSteerRun,
    handleAfterTurn,
  }
}
