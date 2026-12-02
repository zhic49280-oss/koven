/**
 * 应用外壳（P4-04）：36px TitleBar + 三栏工作台（左栏 / 中栏 / 右栏占位）。
 *
 * 本阶段接线：
 * - 左栏 `components/sidebar/*`：项目切换 / 多会话 / 新建 / Fork / 设置入口；
 * - 中栏 `components/chat/*`：健康条 / 陈旧横幅 / 记忆抽屉 / 对话流 / 贴图输入；
 * - `projects.length === 0 || providers.length === 0` → `EmptyOnboarding`（OD-06）；
 * - 所有网络失败只写 `workspaceStore.lastError`（顶部错误条），不抛白屏；
 * - 右栏仍为 P4-03 占位（P4-05 接手 `components/team/**`，本卡不触碰）。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import TitleBar from './components/shell/TitleBar'
import type { EngineConnectivity } from './components/shell/TitleBar'
import { useT } from './i18n'
import type { MessageKey } from './i18n/types'
import RoleAvatar from './components/sprites/RoleAvatar'
import { SPRITE_ROLE_ORDER } from './components/sprites/spriteData'
import Composer from './components/chat/Composer'
import ContextHealthBar from './components/chat/ContextHealthBar'
import MemoryInspectorDrawer from './components/chat/MemoryInspectorDrawer'
import StaleContextBanner from './components/chat/StaleContextBanner'
import TranscriptFeed from './components/chat/TranscriptFeed'
import { deriveContextHealth } from './components/chat/contextHealth'
import { roleKey } from './components/chat/roles'
import { extractWaveCards } from './components/chat/waves'
import type { WaveCardData } from './components/chat/waves'
import { patchMemory, regroundSession } from './components/chat/chatApi'
import EmptyOnboarding from './components/onboarding/EmptyOnboarding'
import { listProviders } from './components/onboarding/onboardingApi'
import type { ProviderSummary } from './components/onboarding/onboardingApi'
import Sidebar from './components/sidebar/Sidebar'
import { fetchProjectGitStatus, forkSwarmSession, pickAndAddProject } from './components/sidebar/sidebarApi'
import type { ForkOptions } from './components/sidebar/sidebarApi'
import { ApiError, fetchSessionSnapshot, listProjects, listSessions } from './api/client'
import { WsClient } from './api/wsClient'
import type { WsConnectionState } from './api/wsClient'
import {
  selectActiveProjectId,
  selectActiveSession,
  selectActiveSessionId,
  selectAnchors,
  selectArchivedSessions,
  selectLastError,
  selectLoading,
  selectMemory,
  selectMessages,
  selectProjects,
  selectRuns,
  selectVisibleSessions,
  useWorkspace,
  workspaceStore,
} from './stores/workspaceStore'
import type { MemoryItem } from './stores/workspaceStore'
import type { ProjectGitStatus, SwarmSession } from './types/swarm'

type BootState = 'connecting' | 'ready' | 'offline'

function describeError(error: unknown, t: (key: MessageKey, vars?: Record<string, string | number>) => string): string {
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

function engineLabelOf(
  boot: BootState,
  t: (key: MessageKey, vars?: Record<string, string | number>) => string
): string {
  if (boot === 'ready') {
    return t('titlebar.connected')
  }
  return boot === 'connecting' ? t('titlebar.connecting') : t('titlebar.offline')
}

function EmptyFeed({ title, text }: { title: string; text: string }): JSX.Element {
  return (
    <div className="ds-empty ds-empty-lg">
      <RoleAvatar role="architect" size={48} activity="idle" />
      <span className="ds-empty-title">{title}</span>
      <span className="ds-empty-text">{text}</span>
    </div>
  )
}

export default function App(): JSX.Element {
  const t = useT()
  const projects = useWorkspace(selectProjects)
  const activeProjectId = useWorkspace(selectActiveProjectId)
  const visibleSessions = useWorkspace(selectVisibleSessions)
  const archivedSessions = useWorkspace(selectArchivedSessions)
  const activeSessionId = useWorkspace(selectActiveSessionId)
  const activeSession = useWorkspace(selectActiveSession)
  const messages = useWorkspace(selectMessages)
  const anchors = useWorkspace(selectAnchors)
  const runs = useWorkspace(selectRuns)
  const memory = useWorkspace(selectMemory)
  const loading = useWorkspace(selectLoading)
  const lastError = useWorkspace(selectLastError)

  const [boot, setBoot] = useState<BootState>('connecting')
  const [providers, setProviders] = useState<ProviderSummary[] | null>(null)
  const [wsState, setWsState] = useState<WsConnectionState>('idle')
  const [gitStatus, setGitStatus] = useState<ProjectGitStatus | null>(null)
  const [addingProject, setAddingProject] = useState(false)
  const [memoryOpen, setMemoryOpen] = useState(false)
  const [regrounding, setRegrounding] = useState(false)
  const [memoryBusyId, setMemoryBusyId] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const snapshotAbort = useRef<AbortController | null>(null)

  const activeProject = projects.find((project) => project.id === activeProjectId) ?? null
  const health = deriveContextHealth(anchors)
  const waves = extractWaveCards(runs)

  const loadSnapshot = useCallback(async (sessionId: string): Promise<void> => {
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
  }, [])

  // 首次启动：项目 + Provider 列表是空态判定与 OD-06 引导的唯一依据。
  useEffect(() => {
    const controller = new AbortController()
    workspaceStore.setLoading({ projects: true })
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
        workspaceStore.setLoading({ projects: false })
        setProviders(providerList)
        setBoot('ready')
      } catch (error) {
        if (controller.signal.aborted) {
          return
        }
        workspaceStore.setError(describeError(error, t))
        workspaceStore.setLoading({ projects: false })
        setBoot('offline')
      }
    })()
    return () => {
      controller.abort()
    }
  }, [])

  // 切换项目 → 拉会话；首个会话自动选中（空列表保持空态）。
  useEffect(() => {
    if (activeProjectId === null) {
      return
    }
    const controller = new AbortController()
    workspaceStore.setLoading({ sessions: true })
    void (async () => {
      try {
        const list = await listSessions(activeProjectId, { includeArchived: true, signal: controller.signal })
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
  }, [activeProjectId, loadSnapshot])

  // 当前项目的实时 Git 分支 / 脏点（只探测激活项目，其余显示注册默认分支）。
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
        // Git 状态是增强信息：失败不打断主流程（项目卡仍显示默认分支）。
      }
    })()
    return () => {
      controller.abort()
    }
  }, [activeProjectId])

  // 活跃会话 → 事件流；切换即重连、离开即清定时器。
  useEffect(() => {
    if (activeSessionId === null) {
      setWsState('idle')
      return
    }
    const client = new WsClient({
      sessionId: activeSessionId,
      sinceSeq: workspaceStore.getState().snapshotSeq,
      onEvent: () => {
        // P4-05：tool/board/card 事件在此写入环形缓冲并驱动右栏。
      },
      onSnapshotRequired: () => loadSnapshot(activeSessionId),
      onStateChange: (state) => {
        setWsState(state)
      },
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

  const reportError = useCallback((message: string): void => {
    workspaceStore.setError(message)
  }, [])

  const openSession = (sessionId: string): void => {
    if (sessionId === activeSessionId) {
      return
    }
    workspaceStore.setActiveSession(sessionId)
    setMemoryOpen(false)
    setNotice(null)
    void loadSnapshot(sessionId)
  }

  const adoptSession = (session: SwarmSession): void => {
    const current = workspaceStore.getState()
    const without = current.sessions.filter((item) => item.id !== session.id)
    workspaceStore.setSessions([session, ...without])
    workspaceStore.setActiveSession(session.id)
    setMemoryOpen(false)
    void loadSnapshot(session.id)
  }

  const handleAddProject = (): void => {
    setAddingProject(true)
    void (async () => {
      try {
        const project = await pickAndAddProject()
        if (project === null) {
          return
        }
        const current = workspaceStore.getState().projects
        workspaceStore.setProjects([project, ...current.filter((item) => item.id !== project.id)])
        workspaceStore.setActiveProject(project.id)
        setNotice(t('app.projectAdded', { name: project.name }))
      } catch (error) {
        reportError(describeError(error, t))
      } finally {
        setAddingProject(false)
      }
    })()
  }

  const handleFork = (sessionId: string, options: ForkOptions = {}): void => {
    void (async () => {
      try {
        const created = await forkSwarmSession(sessionId, options)
        adoptSession(created)
      } catch (error) {
        reportError(describeError(error, t))
      }
    })()
  }

  const handleReground = (): void => {
    if (activeSessionId === null) {
      return
    }
    setRegrounding(true)
    void (async () => {
      try {
        await regroundSession(activeSessionId)
        await loadSnapshot(activeSessionId)
      } catch (error) {
        reportError(describeError(error, t))
      } finally {
        setRegrounding(false)
      }
    })()
  }

  const handleMemoryPatch = (item: MemoryItem, patch: { status?: 'active' | 'superseded'; pinned_by_user?: boolean }): void => {
    if (activeSessionId === null) {
      return
    }
    setMemoryBusyId(item.id)
    void (async () => {
      try {
        await patchMemory(activeSessionId, item.id, patch)
        await loadSnapshot(activeSessionId)
      } catch (error) {
        reportError(describeError(error, t))
      } finally {
        setMemoryBusyId(null)
      }
    })()
  }

  const handleWaveFork = (wave: WaveCardData): void => {
    if (activeSessionId === null) {
      return
    }
    handleFork(activeSessionId, {
      fromWave: wave.wave,
      title: t('chat.stage', { n: wave.wave }),
    })
  }

  const showOnboarding =
    boot === 'ready' && (projects.length === 0 || (providers !== null && providers.length === 0))

  const titleBarProject = activeProject?.name ?? t('app.noProject')
  const titleBarSession = activeSession?.title ?? t('chat.untitled')

  const feedEmpty =
    activeSession === null ? (
      <EmptyFeed title={t('empty.noMessages')} text={t('empty.noMessagesHint')} />
    ) : messages.length === 0 ? (
      <EmptyFeed title={t('empty.noMessages')} text={t('empty.noMessagesHint')} />
    ) : undefined

  const titleBarBranch =
    activeProject === null || activeProject.vcs_type !== 'git'
      ? t('titlebar.folder')
      : (activeProject.default_base_branch ?? 'main')

  return (
    <div className="ds-app-shell">
      <TitleBar
        projectName={titleBarProject}
        branch={titleBarBranch}
        sessionTitle={titleBarSession}
        connectivity={connectivityOf(boot)}
        tokensUsed={0}
        tokenBudget={null}
        debugReserved={isTitlebarDebug()}
      />

      {showOnboarding ? (
        <EmptyOnboarding
          projectCount={projects.length}
          providerCount={providers?.length ?? 0}
          addingProject={addingProject}
          onAddProject={handleAddProject}
          onOpenSettings={() => {
            setNotice(t('app.settingsSoon'))
          }}
        />
      ) : (
        <div className="ds-workbench">
          <Sidebar
            projects={projects}
            activeProjectId={activeProjectId}
            gitStatus={gitStatus}
            sessions={visibleSessions}
            archivedSessions={archivedSessions}
            activeSessionId={activeSessionId}
            loadingProjects={loading.projects}
            loadingSessions={loading.sessions}
            addingProject={addingProject}
            engineLabel={engineLabelOf(boot, t)}
            engineState={connectivityOf(boot) === 'connected' ? 'connected' : boot === 'connecting' ? 'connecting' : 'offline'}
            onSelectProject={(projectId) => {
              workspaceStore.setActiveProject(projectId)
              setMemoryOpen(false)
            }}
            onAddProject={handleAddProject}
            onSelectSession={openSession}
            onForkSession={(sessionId) => {
              handleFork(sessionId)
            }}
            onSessionCreated={adoptSession}
            onOpenSettings={() => {
              setNotice(t('app.settingsSoon'))
            }}
            onError={reportError}
          />

          <section className="ds-pane ds-pane-center" aria-label={t('nav.chats')}>
            <ContextHealthBar
              session={activeSession}
              health={health}
              messageCount={messages.length}
              syncing={loading.snapshot}
              regrounding={regrounding}
              onOpenMemory={() => {
                setMemoryOpen((open) => !open)
              }}
              onReground={handleReground}
              onFork={() => {
                if (activeSessionId !== null) {
                  handleFork(activeSessionId)
                }
              }}
            />

            <StaleContextBanner
              anchors={anchors}
              regrounding={regrounding}
              onReground={handleReground}
              onFork={() => {
                if (activeSessionId !== null) {
                  handleFork(activeSessionId)
                }
              }}
            />

            {lastError !== null ? (
              <div className="ds-banner" role="status">
                <span className="ds-banner-icon" aria-hidden="true">
                  !
                </span>
                <span className="ds-banner-text">{lastError}</span>
                <button
                  type="button"
                  className="ds-icon-btn"
                  onClick={() => {
                    workspaceStore.setError(null)
                  }}
                  aria-label={t('app.closeError')}
                >
                  ×
                </button>
              </div>
            ) : null}

            {notice !== null ? (
              <div className="ds-banner ds-banner-info" role="status">
                <span className="ds-banner-icon" aria-hidden="true">
                  i
                </span>
                <span className="ds-banner-text">{notice}</span>
                <button
                  type="button"
                  className="ds-icon-btn"
                  onClick={() => {
                    setNotice(null)
                  }}
                  aria-label={t('app.closeNotice')}
                >
                  ×
                </button>
              </div>
            ) : null}

            <TranscriptFeed
              messages={messages}
              waves={waves}
              empty={feedEmpty}
              onForkTurn={(turnId) => {
                if (activeSessionId !== null) {
                  handleFork(activeSessionId, { fromTurnId: turnId })
                }
              }}
              onForkWave={handleWaveFork}
            />

            <Composer
              projectId={activeProjectId}
              sessionId={activeSessionId}
              onSent={() => {
                if (activeSessionId !== null) {
                  void loadSnapshot(activeSessionId)
                }
              }}
              onError={reportError}
            />

            <MemoryInspectorDrawer
              open={memoryOpen}
              session={activeSession}
              memory={memory}
              busyId={memoryBusyId}
              onClose={() => {
                setMemoryOpen(false)
              }}
              onSupersede={(item) => {
                handleMemoryPatch(item, { status: 'superseded' })
              }}
              onPin={(item) => {
                handleMemoryPatch(item, { pinned_by_user: true })
              }}
            />
          </section>

          <aside className="ds-pane ds-pane-right" aria-label={t('nav.team')}>
            <div className="ds-right-head">
              <span className="ds-badge">{t('nav.team')}</span>
              <span className="ds-muted">{t('team.roles', { count: SPRITE_ROLE_ORDER.length - 1 })}</span>
            </div>
            <div className="ds-section">
              <div className="ds-sec-label">
                {t('team.headcount')} <b>{SPRITE_ROLE_ORDER.length - 1}</b>
              </div>
              <div className="ds-roster">
                {SPRITE_ROLE_ORDER.map((role) => (
                  <div className="ds-roster-tile" key={role}>
                    <RoleAvatar role={role} size={32} activity="idle" />
                    <span className="ds-roster-name">{t(roleKey(role))}</span>
                  </div>
                ))}
              </div>
            </div>
            <div className="ds-section ds-right-fill">
              <div className="ds-sec-label">{t('team.liveActivity')}</div>
              <p className="ds-muted">
                {wsState === 'open' ? t('team.ready') : t('team.idle')}
              </p>
            </div>
          </aside>
        </div>
      )}
    </div>
  )
}
