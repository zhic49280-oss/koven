/**
 * Application entry (new UI) — the shell's only job is data + routing.
 *
 * What it does (same data logic the old `src/App.tsx` had):
 * 1. boot: `GET /projects` + `GET /providers` (retried with backoff while the
 *    engine is still starting), then per project the real session list, the
 *    session snapshot, `git-status` and one WS client that refetches the snapshot
 *    on `snapshot_required`;
 * 2. render, and nothing else: `Workspace` (the design's shell),
 *    `SettingsScreen` (its own router, renders `null` when closed) and
 *    `FirstRun` (3 steps, only while no model source is configured).
 *
 * Every failure lands in `workspaceStore.lastError` and flips the title-bar
 * connectivity chip to 未连接 — no blank screen, no invented success. The
 * workspace shell owns the toast, so `reportError` is the single error channel
 * between shell and host.
 *
 * No old render component is imported: only stores, pure API adapters and the
 * new `ui/**` tree.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { themeStore } from '@/stores/themeStore'
import type { JSX } from 'react'
import { ApiError, fetchSessionSnapshot, listProjects } from '@/api/client'
import { WsClient } from '@/api/wsClient'
import { listProviders } from '@/ui/onboardingApi'
import type { ProviderSummary } from '@/ui/onboardingApi'
import { fetchProjectGitStatus, listSessions } from '@/components/sidebar/sidebarApi'
import { readWorkMode, writeWorkMode } from '@/components/sidebar/workMode'
import type { WorkMode } from '@/components/sidebar/workMode'
import { settingsStore, useSettings } from '@/stores/settingsStore'
import {
  selectActiveProjectId,
  selectActiveSessionId,
  selectProjects,
  useWorkspace,
  workspaceStore,
} from '@/stores/workspaceStore'
import type { ProjectGitStatus } from '@/types/swarm'
import type { MessageKey } from '@/i18n/types'
import { useT } from '@/i18n'
import { Workspace } from '@/ui/workspace'
import type { EngineConnectivity, TitlebarSource } from '@/ui/workspace'
import SettingsScreen from '@/ui/settings/SettingsScreen'
import FirstRun, { readFirstRunDone, writeFirstRunDone } from '@/ui/FirstRun'

type BootState = 'connecting' | 'ready' | 'offline'

/** Engine start-up is not instant: retry the boot a few times, then stay offline. */
const BOOT_RETRY_DELAYS_MS: readonly number[] = [1000, 2000, 4000]

type Translate = (key: MessageKey, vars?: Record<string, string | number>) => string

function describeError(error: unknown, t: Translate): string {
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

function connectivityOf(boot: BootState): EngineConnectivity {
  if (boot === 'connecting') {
    return 'connecting'
  }
  return boot === 'ready' ? 'connected' : 'offline'
}

export default function App(): JSX.Element {
  // 设计稿只有深色工坊；旧主题偏好（浅色/跟随系统）不再生效，避免出现浅色残缺界面。
  useEffect(() => {
    themeStore.setPreference('dark')
  }, [])

  const t = useT()
  const settings = useSettings()

  const projects = useWorkspace(selectProjects)
  const activeProjectId = useWorkspace(selectActiveProjectId)
  const activeSessionId = useWorkspace(selectActiveSessionId)

  const [boot, setBoot] = useState<BootState>('connecting')
  const [providers, setProviders] = useState<ProviderSummary[] | null>(null)
  const [gitStatus, setGitStatus] = useState<ProjectGitStatus | null>(null)
  const [workMode, setWorkMode] = useState<WorkMode>(() => readWorkMode())
  const [firstRunDone, setFirstRunDone] = useState<boolean>(() => readFirstRunDone())

  const snapshotAbort = useRef<AbortController | null>(null)
  const settingsWasOpen = useRef(false)
  /** Latest translator: boot/refresh errors must not re-run when the locale changes. */
  const tRef = useRef(t)
  tRef.current = t

  const describe = useCallback(
    (error: unknown): string => describeError(error, tRef.current),
    []
  )

  const reportError = useCallback((message: string): void => {
    workspaceStore.setError(message)
  }, [])

  /* ------------------------------- snapshot ------------------------------- */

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
        workspaceStore.setError(describe(error))
        workspaceStore.setLoading({ snapshot: false })
      }
    },
    [describe]
  )

  /* --------------------------------- boot --------------------------------- */

  /**
   * One boot pass: project list + model sources. The retry loop below owns the
   * cadence, so this never schedules anything itself.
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
        workspaceStore.setError(describe(error))
        workspaceStore.setLoading({ projects: false })
        setProviders(null)
        setBoot('offline')
        return false
      }
    },
    [describe]
  )

  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | null = null
    let attempt = 0
    const run = async (): Promise<void> => {
      const ok = await bootstrap(controller.signal)
      if (controller.signal.aborted || ok || attempt >= BOOT_RETRY_DELAYS_MS.length) {
        return
      }
      timer = setTimeout(() => {
        attempt += 1
        void run()
      }, BOOT_RETRY_DELAYS_MS[attempt])
    }
    void run()
    return () => {
      controller.abort()
      if (timer !== null) {
        clearTimeout(timer)
      }
    }
  }, [bootstrap])

  // Space preference is local-only: the server has no "mode" field.
  useEffect(() => {
    writeWorkMode(workMode)
  }, [workMode])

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
          workspaceStore.setError(describe(error))
        }
      }
    })()
    return () => {
      controller.abort()
    }
  }, [settings.open, describe])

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
        workspaceStore.setError(describe(error))
        workspaceStore.setLoading({ sessions: false })
      }
    })()
    return () => {
      controller.abort()
    }
  }, [activeProjectId, loadSnapshot, describe])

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

  /* -------------------------------- actions -------------------------------- */

  const openSettings = useCallback((): void => {
    settingsStore.open('general')
  }, [])

  const openModels = useCallback((): void => {
    settingsStore.open('models')
  }, [])

  const closeFirstRun = useCallback((): void => {
    writeFirstRunDone(true)
    setFirstRunDone(true)
  }, [])

  /* -------------------------------- render -------------------------------- */

  const activeProject = projects.find((project) => project.id === activeProjectId) ?? null
  const branch =
    gitStatus !== null && gitStatus.current_branch.length > 0
      ? gitStatus.current_branch
      : activeProject?.vcs_type === 'git'
        ? (activeProject.default_base_branch ?? null)
        : null
  const sources: readonly TitlebarSource[] | null =
    providers === null
      ? null
      : providers.map((provider) => ({
          id: provider.id,
          name: provider.name,
          hasKey: provider.has_key,
        }))
  const showFirstRun =
    boot === 'ready' && providers !== null && providers.length === 0 && !firstRunDone

  return (
    <>
      <Workspace
        // The chosen default space comes from the real preference; re-mounting on a
        // change is what applies it (the shell owns the live switch after that).
        key={workMode}
        initialSpace={workMode === 'dev' ? 'studio' : 'solo'}
        reportError={reportError}
        sources={sources}
        connectivity={connectivityOf(boot)}
        branch={branch}
        dirty={gitStatus?.is_dirty === true}
        onOpenSettings={openSettings}
        onManageSources={openModels}
      />
      <SettingsScreen />
      <FirstRun
        open={showFirstRun}
        providerCount={providers?.length ?? 0}
        mode={workMode}
        onModeChange={setWorkMode}
        onOpenModels={openModels}
        onClose={closeFirstRun}
      />
    </>
  )
}
