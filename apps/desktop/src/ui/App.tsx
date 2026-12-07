import { useCallback, useEffect, useRef, useState } from 'react'
import type { DragEvent, JSX } from 'react'
import { ApiError, listProjects, resetRuntimeCache } from '@/api/client'
import { compactSession, fetchProviders } from '@/api/chat'
import { deleteProject } from '@/api/sidebar'
import { getPlatformCapabilities, restartEngine } from '@/lib/platform'
import { settingsStore, useSettings, type SettingsTab } from '@/stores/settingsStore'
import { useT } from '@/i18n'
import { ToastProvider } from '@/ui/primitives'
import {
  SettingsSidebarSlot,
  SettingsStageSlot,
  type SettingsSection,
} from '@/ui/settings'
import {
  AppShell,
  AttachDropOverlay,
  type EngineConnectivity,
  type ShellNavTarget,
} from '@/ui/shell'
import {
  OfflineStatusView,
  OnboardingModal,
  readFirstRunDone,
} from '@/ui/states'
import {
  useWorkbenchController,
  WorkbenchRightPaneSlot,
  WorkbenchSidebarSlot,
  WorkbenchStageSlot,
} from '@/ui/workbench'

const BOOT_RETRY_DELAYS_MS: readonly number[] = [800, 1600, 3200]

function settingsTabToNav(tab: SettingsTab): SettingsSection {
  switch (tab) {
    case 'roles':
      return 'team'
    case 'models':
    case 'providers':
    case 'account':
    case 'search':
    case 'tools':
      return 'compute'
    case 'extensions':
    case 'memory':
      return 'extensions'
    default:
      return 'settings'
  }
}

function errorMessageOf(err: unknown): string {
  if (err instanceof ApiError) {
    return err.message
  }
  if (err instanceof Error) {
    return err.message
  }
  return String(err)
}

function AppContent(): JSX.Element {
  const t = useT()
  const settingsState = useSettings()

  const [activeNav, setActiveNav] = useState<ShellNavTarget>(() =>
    settingsState.open ? settingsTabToNav(settingsState.tab) : 'workspace'
  )
  const [connectivity, setConnectivity] = useState<EngineConnectivity>('connecting')
  const [bootError, setBootError] = useState<string | null>(null)
  const [bootNonce, setBootNonce] = useState(0)
  const [retrying, setRetrying] = useState(false)
  const [mountTrigger, setMountTrigger] = useState(0)
  const [gatewayTrigger, setGatewayTrigger] = useState(0)

  const [firstRunDone, setFirstRunDone] = useState<boolean>(() => readFirstRunDone())
  const [providerCount, setProviderCount] = useState<number | null>(null)
  const [dragActive, setDragActive] = useState(false)
  const [droppedFiles, setDroppedFiles] = useState<File[]>([])
  const dragDepthRef = useRef(0)

  useEffect(() => {
    if (settingsState.open) {
      setActiveNav(settingsTabToNav(settingsState.tab))
    }
  }, [settingsState.open, settingsState.tab])

  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | null = null

    const attempt = async (retryIdx: number): Promise<void> => {
      if (cancelled) {
        return
      }
      setConnectivity('connecting')
      try {
        const [, provList] = await Promise.all([listProjects(), fetchProviders()])
        if (cancelled) {
          return
        }
        setProviderCount(provList.filter((p) => p.enabled).length)
        setBootError(null)
        setConnectivity('connected')
      } catch (err) {
        if (cancelled) {
          return
        }
        if (retryIdx < BOOT_RETRY_DELAYS_MS.length) {
          timer = setTimeout(() => void attempt(retryIdx + 1), BOOT_RETRY_DELAYS_MS[retryIdx])
        } else {
          setBootError(errorMessageOf(err))
          setConnectivity('offline')
        }
      }
    }

    void attempt(0)
    return () => {
      cancelled = true
      if (timer !== null) {
        clearTimeout(timer)
      }
    }
  }, [bootNonce])

  const controller = useWorkbenchController(connectivity === 'connected')

  const handleNavigate = useCallback((target: ShellNavTarget) => {
    setActiveNav(target)
    if (target === 'workspace' && settingsStore.getSnapshot().open) {
      settingsStore.close()
    }
  }, [])

  const handleRetryConnect = useCallback(async () => {
    setRetrying(true)
    try {
      const caps = getPlatformCapabilities()
      if (caps.canManageLocalEngine) {
        await restartEngine()
      }
      resetRuntimeCache()
      setBootNonce((n) => n + 1)
    } catch (err) {
      setBootError(errorMessageOf(err))
    } finally {
      setRetrying(false)
    }
  }, [])

  const handleDragEnter = (e: DragEvent<HTMLDivElement>): void => {
    if (!e.dataTransfer.types.includes('Files')) {
      return
    }
    e.preventDefault()
    dragDepthRef.current += 1
    setDragActive(true)
  }

  const handleDragLeave = (e: DragEvent<HTMLDivElement>): void => {
    if (!e.dataTransfer.types.includes('Files')) {
      return
    }
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1)
    if (dragDepthRef.current === 0) {
      setDragActive(false)
    }
  }

  const handleDrop = (e: DragEvent<HTMLDivElement>): void => {
    if (!e.dataTransfer.types.includes('Files')) {
      return
    }
    e.preventDefault()
    dragDepthRef.current = 0
    setDragActive(false)
    const files = Array.from(e.dataTransfer.files ?? [])
    if (files.length > 0 && activeNav === 'workspace') {
      setDroppedFiles(files)
    }
  }

  const isWorkspace = activeNav === 'workspace'
  const showOnboarding =
    connectivity === 'connected' &&
    !firstRunDone &&
    providerCount === 0 &&
    isWorkspace

  const activeGitStatus = controller.activeProjectId
    ? controller.gitStatusByProject[controller.activeProjectId] ?? null
    : null

  const sidebarSlot = isWorkspace ? (
    <WorkbenchSidebarSlot
      controller={controller}
      onOpenMountProject={() => setMountTrigger((n) => n + 1)}
    />
  ) : (
    <SettingsSidebarSlot
      section={activeNav}
      onSelectSection={(sec) => handleNavigate(sec)}
      onBackToWorkspace={() => handleNavigate('workspace')}
    />
  )

  const rightPaneSlot = isWorkspace && connectivity === 'connected' ? (
    <WorkbenchRightPaneSlot controller={controller} />
  ) : undefined

  return (
    <div
      style={{ height: '100%', width: '100%' }}
      onDragEnter={handleDragEnter}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes('Files')) {
          e.preventDefault()
        }
      }}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
    >
      <AppShell
        activeNav={activeNav}
        onNavigate={handleNavigate}
        projects={controller.projects}
        activeProjectId={controller.activeProjectId}
        activeSessionId={controller.activeSessionId}
        onSelectProject={(pid) => void controller.selectProject(pid)}
        onDeleteProject={async (pid) => {
          await deleteProject(pid)
          await controller.refreshProjects()
        }}
        onCompactSession={async (sid) => {
          await compactSession(sid)
          await controller.refreshSnapshot()
          await controller.refreshUsage()
        }}
        onProjectCreated={(proj) => {
          void controller.refreshProjects().then(() => controller.selectProject(proj.id))
        }}
        gitStatus={activeGitStatus}
        connectivity={connectivity}
        usage={controller.usage}
        leadModelLabel={controller.leadModelLabel}
        swarmActiveWorkers={controller.activeWorkerCount}
        swarmTotalCards={controller.totalCardCount}
        sidebar={sidebarSlot}
        sidebarCollapsed={isWorkspace ? controller.sidebarCollapsed : false}
        onToggleSidebar={isWorkspace ? controller.toggleSidebar : undefined}
        rightPane={rightPaneSlot}
        onToggleRightPane={isWorkspace ? controller.toggleRightDock : undefined}
        onOpenSwarm={() => {
          handleNavigate('workspace')
          controller.openRightTab('swarm')
        }}
        onGatewayApplied={() => setBootNonce((n) => n + 1)}
        mountTrigger={mountTrigger}
        gatewayTrigger={gatewayTrigger}
      >
        {connectivity === 'offline' && isWorkspace ? (
          <OfflineStatusView
            errorMessage={bootError}
            retrying={retrying}
            onRetry={() => void handleRetryConnect()}
            onOpenGateway={() => setGatewayTrigger((n) => n + 1)}
          />
        ) : isWorkspace ? (
          connectivity === 'connecting' && controller.projects.length === 0 ? (
            <div className="ws-empty-state">{t('common.loading')}</div>
          ) : (
            <WorkbenchStageSlot
              controller={controller}
              pendingFiles={droppedFiles}
              onConsumedPendingFiles={() => setDroppedFiles([])}
            />
          )
        ) : (
          <SettingsStageSlot section={activeNav} />
        )}
      </AppShell>

      <OnboardingModal
        open={showOnboarding}
        providerCount={providerCount ?? 0}
        onOpenCompute={() => handleNavigate('compute')}
        onClose={() => setFirstRunDone(true)}
      />

      <AttachDropOverlay visible={dragActive} />
    </div>
  )
}

export default function App(): JSX.Element {
  return (
    <ToastProvider>
      <AppContent />
    </ToastProvider>
  )
}
