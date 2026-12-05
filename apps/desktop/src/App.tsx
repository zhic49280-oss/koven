/**
 * Application shell (UI redesign W3).
 *
 * Responsibilities, in order:
 * 1. boot: projects + model sources (`/providers`) + sessions for the active
 *    project + session snapshot + git status + one WS client that refetches the
 *    snapshot on `snapshot_required`. Every failure lands in
 *    `workspaceStore.lastError` (the banner below the title bar), never a blank
 *    screen;
 * 2. title bar: real project/branch/run/source data (see `shell/TitleBar`);
 * 3. two spaces: `SoloSpace` and `StudioSpace` are both mounted and toggled with
 *    `hidden`, so scroll position and composer drafts survive a switch. The
 *    preference lives in `workMode.ts` (`normal` = 日常, `dev` = 工作室);
 * 4. global wiring: fork (session / turn / wave), decision-card answers, stale
 *    context re-read, merge and stop confirmations, settings, first-run guide,
 *    toasts.
 *
 * `App` must stay inside `<ToastProvider>` (mounted once in `main.tsx`).
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import TitleBar from './components/shell/TitleBar'
import type { EngineConnectivity } from './components/shell/TitleBar'
import SoloSpace from './components/solo/SoloSpace'
import StudioSpace from './components/studio/StudioSpace'
import FirstRun, {
  readFirstRunDone,
  writeFirstRunDone,
} from './components/onboarding/FirstRun'
import { listProviders } from './components/onboarding/onboardingApi'
import type { ProviderSummary } from './components/onboarding/onboardingApi'
import { fetchProjectGitStatus, forkSwarmSession, listSessions } from './components/sidebar/sidebarApi'
import type { ForkOptions } from './components/sidebar/sidebarApi'
import { defaultProjectOf, readWorkMode, writeWorkMode } from './components/sidebar/workMode'
import { resolveProjectForMode } from './components/studio/studioProject'
import type { WorkMode } from './components/sidebar/workMode'
import { regroundSession } from './components/chat/chatApi'
import { locateCardInBoard } from './components/chat/locateCard'
import type { WaveCardData } from './components/chat/waves'
import { reloadSnapshot, stopRun } from './components/workspace/sessionActions'
import { ConfirmDialog, ErrorBanner, useToast } from './components/common'
import { ApiError, fetchSessionSnapshot, listProjects, mergeSession, steerSession } from './api/client'
import { WsClient } from './api/wsClient'
import { settingsStore, useSettings } from './stores/settingsStore'
import {
  selectActiveProjectId,
  selectActiveSessionId,
  selectAnchors,
  selectLastError,
  selectLoading,
  selectProjects,
  selectRuns,
  useWorkspace,
  workspaceStore,
} from './stores/workspaceStore'
import type { BoardMessage, ProjectGitStatus, SwarmSession } from './types/swarm'
import type { MessageKey } from './i18n/types'
import { useT } from './i18n'

type BootState = 'connecting' | 'ready' | 'offline'

/** Phases that mean "a run is live right now" (mirrors the W2 spaces). */
const ACTIVE_PHASES = ['planning', 'running', 'verifying']

interface PendingMerge {
  branchMessage: string
  sessionId: string
  runId: string
}

/** A stop the user asked for but has not confirmed yet. */
interface PendingStop {
  sessionId: string
  runId: string
}

function describeError(
  error: unknown,
  t: (key: MessageKey, vars?: Record<string, string | number>) => string
): string {
  if (error instanceof ApiError) {
    if (error.status === 0) {
      return t('app.connectFailed')
    }
    return error.message
  }
  if (error instanceof Error) {
    return error.message
  }
  return String(error)
}

function isTitlebarDebug(): boolean {
  return new URLSearchParams(window.location.search).has('titlebarDebug')
}

function connectivityOf(boot: BootState): EngineConnectivity {
  if (boot === 'connecting') {
    return 'connecting'
  }
  return boot === 'ready' ? 'connected' : 'offline'
}

/** Latest run by `created_at` — the same rule `teamStore.hydrateSnapshot` uses. */
function latestRunOf(runs: ReturnType<typeof selectRuns>): string | null {
  let latest: { id: string; created_at: number } | null = null
  for (const run of runs) {
    if (latest === null || run.created_at > latest.created_at) {
      latest = { id: run.id, created_at: run.created_at }
    }
  }
  return latest?.id ?? null
}

export default function App(): JSX.Element {
  const t = useT()
  const toast = useToast()

  const projects = useWorkspace(selectProjects)
  const activeProjectId = useWorkspace(selectActiveProjectId)
  const activeSessionId = useWorkspace(selectActiveSessionId)
  const runs = useWorkspace(selectRuns)
  const anchors = useWorkspace(selectAnchors)
  const loading = useWorkspace(selectLoading)
  const lastError = useWorkspace(selectLastError)
  const settings = useSettings()

  const [boot, setBoot] = useState<BootState>('connecting')
  const [workMode, setWorkMode] = useState<WorkMode>(() => readWorkMode())
  const [providers, setProviders] = useState<ProviderSummary[] | null>(null)
  const [gitStatus, setGitStatus] = useState<ProjectGitStatus | null>(null)
  const [firstRunDone, setFirstRunDone] = useState<boolean>(() => readFirstRunDone())
  const [pendingMerge, setPendingMerge] = useState<PendingMerge | null>(null)
  const [pendingStop, setPendingStop] = useState<PendingStop | null>(null)
  const [merging, setMerging] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [regrounding, setRegrounding] = useState(false)

  const snapshotAbort = useRef<AbortController | null>(null)
  const settingsWasOpen = useRef(false)
  /** True while a user-requested boot retry is in flight (guards double clicks). */
  const retryPending = useRef(false)
  /** Latest translator: boot errors must not re-run boot when the locale changes. */
  const tRef = useRef(t)
  tRef.current = t
  const [retryNonce, setRetryNonce] = useState(0)
  const [retrying, setRetrying] = useState(false)

  const activeProject = projects.find((project) => project.id === activeProjectId) ?? null
  // Normal mode always renders the default workspace, even before the selection
  // effect has run; dev keeps whatever project the user picked.
  const workspaceProject = workMode === 'normal' ? defaultProjectOf(projects) : activeProject
  const activeRun = runs.find((run) => ACTIVE_PHASES.includes(String(run.phase ?? ''))) ?? null
  const staleCount = (anchors?.stale ?? 0) + (anchors?.missing ?? 0)
  const showFirstRun =
    boot === 'ready' && providers !== null && providers.length === 0 && !firstRunDone

  const reportError = useCallback((message: string): void => {
    workspaceStore.setError(message)
  }, [])

  const loadSnapshot = useCallback(
    async (sessionId: string): Promise<void> => {
      snapshotAbort.current?.abort()
      const controller = new AbortController()
      snapshotAbort.current = controller
      workspaceStore.setLoading({ snapshot: true })
      try {
        const snapshot = await fetchSessionSnapshot(sessionId, 0, controller.signal)
        if (!controller.signal.aborted) {
          workspaceStore.hydrateSnapshot(snapshot)
        }
      } catch (error) {
        if (controller.signal.aborted) {
          return
        }
        workspaceStore.setError(describeError(error, t))
        workspaceStore.setLoading({ snapshot: false })
      }
    },
    [t]
  )

  /* ------------------------------- boot -------------------------------- */

  /**
   * One boot pass: project list + model sources. Re-entrant on purpose — the
   * error banner's "retry" runs it again through `retryNonce`; nothing else
   * schedules it, so a failure cannot turn into a request storm.
   */
  const bootstrap = useCallback(
    async (signal: AbortSignal): Promise<boolean> => {
      workspaceStore.setLoading({ projects: true })
      try {
        const [list, providerList] = await Promise.all([
          listProjects(signal),
          listProviders(undefined, signal).catch(() => null),
        ])
        if (signal.aborted) {
          return false
        }
        workspaceStore.setProjects(list)
        workspaceStore.setLoading({ projects: false })
        setProviders(providerList)
        setBoot('ready')
        return true
      } catch (error) {
        if (signal.aborted) {
          return false
        }
        workspaceStore.setError(describeError(error, tRef.current))
        workspaceStore.setLoading({ projects: false })
        setBoot('offline')
        return false
      }
    },
    []
  )

  // First boot and every explicit retry share this effect: one run per nonce.
  useEffect(() => {
    const controller = new AbortController()
    void bootstrap(controller.signal).then((ok) => {
      if (controller.signal.aborted) {
        return
      }
      setRetrying(false)
      if (retryPending.current) {
        // One retry per click, success or not: a failed retry must stay retryable.
        retryPending.current = false
        if (ok) {
          // The retry worked: the failure that raised the banner is gone.
          workspaceStore.setError(null)
        }
      }
    })
    return () => {
      controller.abort()
    }
  }, [bootstrap, retryNonce])

  /** Error-banner action: re-run the boot once, guarded against double clicks. */
  const handleRetryBoot = useCallback((): void => {
    if (retryPending.current) {
      return
    }
    retryPending.current = true
    setRetrying(true)
    setBoot('connecting')
    setRetryNonce((nonce) => nonce + 1)
  }, [])

  // Space preference is local-only: the server has no "mode" field.
  useEffect(() => {
    writeWorkMode(workMode)
  }, [workMode])

  // Mode → project. Normal always lands on the default workspace; dev keeps the
  // user's pick but never treats `default` as a user project. The one exception
  // (see `studioProject.ts`): with no user project yet, the studio keeps the
  // default workspace so the session built in 日常 is still there.
  useEffect(() => {
    const target = resolveProjectForMode(projects, workMode, activeProjectId)
    if (target !== activeProjectId) {
      workspaceStore.setActiveProject(target)
    }
  }, [workMode, projects, activeProjectId])

  // Closing settings refreshes sources/projects: a provider added there must
  // clear the first-run guide immediately (no fake local state).
  useEffect(() => {
    if (settings.open) {
      settingsWasOpen.current = true
      return
    }
    if (!settingsWasOpen.current) {
      return
    }
    settingsWasOpen.current = false
    const controller = new AbortController()
    void (async () => {
      try {
        const [list, providerList] = await Promise.all([
          listProjects(controller.signal),
          listProviders(undefined, controller.signal).catch(() => null),
        ])
        if (controller.signal.aborted) {
          return
        }
        workspaceStore.setProjects(list)
        setProviders(providerList)
      } catch (error) {
        if (!controller.signal.aborted) {
          workspaceStore.setError(describeError(error, t))
        }
      }
    })()
    return () => {
      controller.abort()
    }
  }, [settings.open, t])

  // Switching project → that project's sessions only; no stale foreign list.
  useEffect(() => {
    if (activeProjectId === null) {
      if (workspaceStore.getState().sessions.length > 0) {
        workspaceStore.setSessions([])
      }
      workspaceStore.setLoading({ sessions: false })
      return
    }
    const controller = new AbortController()
    workspaceStore.setLoading({ sessions: true })
    void (async () => {
      try {
        const list = await listSessions(activeProjectId, {
          includeArchived: true,
          signal: controller.signal,
        })
        if (controller.signal.aborted) {
          return
        }
        workspaceStore.setSessions(list)
        workspaceStore.setLoading({ sessions: false })
        const current = workspaceStore.getState()
        if (current.activeSessionId === null && list.length > 0) {
          const first = list[0]
          workspaceStore.setActiveSession(first.id)
          void loadSnapshot(first.id)
        }
      } catch (error) {
        if (controller.signal.aborted) {
          return
        }
        workspaceStore.setError(describeError(error, t))
        workspaceStore.setLoading({ sessions: false })
      }
    })()
    return () => {
      controller.abort()
    }
  }, [activeProjectId, loadSnapshot, retryNonce, t])

  // Real branch / dirty flag for the crumbs; a git failure is not worth a banner.
  useEffect(() => {
    setGitStatus(null)
    if (activeProjectId === null) {
      return
    }
    const controller = new AbortController()
    void (async () => {
      try {
        const status = await fetchProjectGitStatus(activeProjectId, undefined, controller.signal)
        if (!controller.signal.aborted) {
          setGitStatus(status)
        }
      } catch {
        // Enhancement only: the crumb falls back to the registered base branch.
      }
    })()
    return () => {
      controller.abort()
    }
  }, [activeProjectId])

  // Active session → the app-level event stream. Spaces own their own sockets for
  // rendering; this one only refetches the snapshot the shell depends on.
  useEffect(() => {
    if (activeSessionId === null) {
      return
    }
    const client = new WsClient({
      sessionId: activeSessionId,
      sinceSeq: workspaceStore.getState().snapshotSeq,
      onEvent: () => undefined,
      onSnapshotRequired: () => loadSnapshot(activeSessionId),
    })
    client.connect()
    return () => {
      client.dispose()
    }
  }, [activeSessionId, loadSnapshot])

  useEffect(() => {
    return () => {
      snapshotAbort.current?.abort()
    }
  }, [])

  /* ----------------------------- shortcuts ------------------------------ */

  const switchMode = useCallback((mode: WorkMode): void => {
    setWorkMode(mode)
  }, [])

  useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      const target = event.target
      if (target instanceof HTMLElement) {
        const tag = target.tagName
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable) {
          // Typing must never be hijacked by a global shortcut.
          return
        }
      }
      if (settings.open) {
        return
      }
      if (!(event.metaKey || event.ctrlKey) || event.altKey || event.shiftKey) {
        return
      }
      if (event.key === '1') {
        event.preventDefault()
        switchMode('normal')
        return
      }
      if (event.key === '2') {
        event.preventDefault()
        switchMode('dev')
      }
    }
    if (typeof window === 'undefined') {
      return undefined
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
    }
  }, [settings.open, switchMode])

  /* ------------------------------ actions ------------------------------ */

  const adoptSession = useCallback(
    (session: SwarmSession): void => {
      const current = workspaceStore.getState()
      const without = current.sessions.filter((item) => item.id !== session.id)
      workspaceStore.setSessions([session, ...without])
      workspaceStore.setActiveSession(session.id)
      void loadSnapshot(session.id)
    },
    [loadSnapshot]
  )

  const handleFork = useCallback(
    (sessionId: string, options: ForkOptions = {}): void => {
      void (async () => {
        try {
          const created = await forkSwarmSession(sessionId, options)
          adoptSession(created)
          toast.push({ title: t('app.toast.fork.title'), description: t('app.toast.fork.desc'), tone: 'success' })
        } catch (error) {
          const message = describeError(error, t)
          reportError(message)
          toast.push({ title: t('app.toast.forkFailed.title'), description: message, tone: 'error' })
        }
      })()
    },
    [adoptSession, reportError, t, toast]
  )

  const handleForkTurn = useCallback(
    (turnId: string): void => {
      const sessionId = workspaceStore.getState().activeSessionId
      if (sessionId === null) {
        return
      }
      handleFork(sessionId, { fromTurnId: turnId })
    },
    [handleFork]
  )

  const handleForkWave = useCallback(
    (wave: WaveCardData): void => {
      const sessionId = workspaceStore.getState().activeSessionId
      if (sessionId === null) {
        return
      }
      handleFork(sessionId, { fromWave: wave.wave, title: t('chat.stage', { n: wave.wave }) })
    },
    [handleFork, t]
  )

  const handleLocateCard = useCallback((cardId: string): void => {
    // Opens the studio board drawer; the studio space owns the board store.
    locateCardInBoard(cardId)
    setWorkMode('dev')
  }, [])

  /**
   * A decision card answer is delivered through `steer`. `ok=false` means no
   * running member accepted it — the toast says so and never claims an answer.
   */
  const handleAnswer = useCallback(
    (question: BoardMessage, answer: string): void => {
      const sessionId = workspaceStore.getState().activeSessionId
      const text = answer.trim()
      if (sessionId === null || text.length === 0) {
        return
      }
      void (async () => {
        try {
          const result = await steerSession(sessionId, text, question.card_id ?? '')
          if (!result.ok) {
            toast.push({
              title: t('app.toast.notDelivered.title'),
              description: t('app.toast.notDelivered.desc'),
              tone: 'error',
            })
          }
          await reloadSnapshot(sessionId)
        } catch (error) {
          reportError(describeError(error, t))
        }
      })()
    },
    [reportError, t, toast]
  )

  const handleReground = useCallback((): void => {
    const sessionId = workspaceStore.getState().activeSessionId
    if (sessionId === null || regrounding) {
      return
    }
    setRegrounding(true)
    void (async () => {
      try {
        await regroundSession(sessionId)
        await reloadSnapshot(sessionId)
        toast.push({ title: t('app.stale.done'), tone: 'success' })
      } catch (error) {
        reportError(describeError(error, t))
      } finally {
        setRegrounding(false)
      }
    })()
  }, [regrounding, reportError, t, toast])

  /**
   * Studio's `confirm` prop is synchronous, so it cannot await a modal. Instead
   * it opens the real `ConfirmDialog` with the exact message and returns `false`
   * ("not merged yet"); confirming runs the same `mergeSession` call the studio
   * would have made. Nothing is merged without an explicit click.
   */
  const openConfirm = useCallback(
    (message: string): boolean => {
      const state = workspaceStore.getState()
      const sessionId = state.activeSessionId
      const runId = latestRunOf(state.runs)
      if (sessionId === null || runId === null) {
        reportError(t('studio.merge.noRun'))
        return false
      }
      setPendingMerge({ branchMessage: message, sessionId, runId })
      return false
    },
    [reportError, t]
  )

  const confirmMerge = useCallback((): void => {
    const target = pendingMerge
    if (target === null || merging) {
      return
    }
    setMerging(true)
    void (async () => {
      try {
        await mergeSession(target.sessionId, target.runId)
        await reloadSnapshot(target.sessionId)
        toast.push({ title: t('app.toast.mergeDone.title'), description: t('app.toast.mergeDone.desc'), tone: 'success' })
        setPendingMerge(null)
      } catch (error) {
        reportError(describeError(error, t))
      } finally {
        setMerging(false)
      }
    })()
  }, [merging, pendingMerge, reportError, t, toast])

  /**
   * Stopping interrupts the members of the round and cannot be undone, so the
   * spaces only report the intent here; nothing is interrupted before the user
   * confirms in the dialog (same rule as the merge confirmation).
   */
  const requestStop = useCallback((sessionId: string, runId: string): void => {
    setPendingStop({ sessionId, runId })
  }, [])

  const confirmStop = useCallback((): void => {
    const target = pendingStop
    if (target === null || stopping) {
      return
    }
    setStopping(true)
    void (async () => {
      try {
        await stopRun(target.sessionId, target.runId)
        toast.push({
          title: t('app.toast.stopRequested.title'),
          description: t('app.toast.stopRequested.desc'),
          tone: 'info',
        })
        setPendingStop(null)
      } catch (error) {
        reportError(describeError(error, t))
      } finally {
        setStopping(false)
      }
    })()
  }, [pendingStop, reportError, stopping, t, toast])

  const closeFirstRun = useCallback((): void => {
    writeFirstRunDone(true)
    setFirstRunDone(true)
  }, [])

  const handleModeChange = useCallback(
    (mode: WorkMode): void => {
      // No toast here: switching spaces is instant and obvious, and a toast on
      // every ⌘1/⌘2 would steal attention from the composer.
      switchMode(mode)
    },
    [switchMode]
  )

  /* ------------------------------- render ------------------------------- */

  const branch =
    gitStatus !== null && gitStatus.current_branch.length > 0
      ? gitStatus.current_branch
      : workspaceProject?.vcs_type === 'git'
        ? (workspaceProject.default_base_branch ?? null)
        : null
  const branchDirty = gitStatus?.is_dirty === true
  const sources =
    providers === null
      ? null
      : providers.map((provider) => ({
          id: provider.id,
          name: provider.name,
          hasKey: provider.has_key,
        }))
  const staleText =
    anchors !== null && anchors.stale > 0 && anchors.missing > 0
      ? t('app.stale.both', { count: staleCount })
      : anchors !== null && anchors.missing > 0
        ? t('app.stale.missing', { count: staleCount })
        : t('app.stale.text', { count: staleCount })

  return (
    <div className="kv-app" data-space={workMode}>
      <TitleBar
        mode={workMode}
        onModeChange={handleModeChange}
        projectName={workspaceProject?.name ?? ''}
        branch={branch}
        dirty={branchDirty}
        runPhase={activeRun !== null ? (activeRun.phase ?? null) : null}
        runId={activeRun?.id ?? null}
        connectivity={connectivityOf(boot)}
        sources={sources}
        onOpenSettings={() => {
          settingsStore.open('general')
        }}
        onManageSources={() => {
          settingsStore.open('models')
        }}
        debugReserved={isTitlebarDebug()}
      />

      {lastError !== null || staleCount > 0 ? (
        <div className="kv-app__status">
          {lastError !== null ? (
            <ErrorBanner
              tone="danger"
              title={t('app.error.title')}
              description={lastError}
              actionLabel={t('common.retry')}
              onAction={handleRetryBoot}
              busy={retrying}
              onDismiss={() => {
                workspaceStore.setError(null)
              }}
            />
          ) : null}
          {staleCount > 0 ? (
            <div className="kv-stale" role="status" aria-live="polite" data-testid="stale-strip">
              <span className="kv-stale__text">{staleText}</span>
              <button
                type="button"
                className="kv-btn kv-btn--quiet kv-btn--sm kv-stale__act"
                disabled={regrounding || activeSessionId === null}
                onClick={handleReground}
              >
                {regrounding ? t('app.stale.busy') : t('app.stale.action')}
              </button>
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="kv-app__spaces">
        {/* Both spaces stay mounted: `hidden` keeps scroll position and drafts. */}
        <div className="kv-app__space" data-space="solo" hidden={workMode !== 'normal'}>
          <SoloSpace
            reportError={reportError}
            onForkTurn={handleForkTurn}
            onForkWave={handleForkWave}
            onLocateCard={handleLocateCard}
            onAnswer={handleAnswer}
            onStopRequest={requestStop}
          />
        </div>
        <div
          className="kv-app__space"
          data-space="studio"
          data-testid="studio-space-host"
          /* Marks the studio space while it owns the visible navigation. */
          data-studio-nav={workMode === 'dev' ? 'true' : undefined}
          hidden={workMode !== 'dev'}
        >
          <StudioSpace onError={reportError} confirm={openConfirm} onStopRequest={requestStop} />
        </div>
      </div>

      <ConfirmDialog
        open={pendingMerge !== null}
        tone="warn"
        title={t('app.confirm.merge.title')}
        description={pendingMerge?.branchMessage ?? ''}
        impact={[t('app.confirm.merge.impact')]}
        confirmLabel={t('app.confirm.merge.confirm')}
        busy={merging}
        onConfirm={confirmMerge}
        onClose={() => {
          setPendingMerge(null)
        }}
      />

      <ConfirmDialog
        open={pendingStop !== null}
        tone="warn"
        title={t('app.confirm.stop.title')}
        description={t('app.confirm.stop.desc')}
        impact={[t('app.confirm.stop.impact')]}
        confirmLabel={t('app.confirm.stop.confirm')}
        busy={stopping}
        onConfirm={confirmStop}
        onClose={() => {
          setPendingStop(null)
        }}
      />

      <FirstRun
        open={showFirstRun}
        providerCount={providers?.length ?? 0}
        mode={workMode}
        onModeChange={switchMode}
        onOpenModels={() => {
          settingsStore.open('models')
        }}
        onClose={closeFirstRun}
      />

      {loading.snapshot ? <span className="kv-app__sr" aria-live="polite">{t('common.loading')}</span> : null}
    </div>
  )
}
