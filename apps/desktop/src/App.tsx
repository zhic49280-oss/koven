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
import Composer from './components/chat/Composer'
import ContextHealthBar from './components/chat/ContextHealthBar'
import MemoryInspectorDrawer from './components/chat/MemoryInspectorDrawer'
import StaleContextBanner from './components/chat/StaleContextBanner'
import TranscriptFeed from './components/chat/TranscriptFeed'
import RunSummary, { selectFinishedRun } from './components/chat/RunSummary'
import { deriveContextHealth } from './components/chat/contextHealth'
import { extractWaveCards } from './components/chat/waves'
import type { WaveCardData } from './components/chat/waves'
import { patchMemory, regroundSession } from './components/chat/chatApi'
import EmptyOnboarding from './components/onboarding/EmptyOnboarding'
import { listProviders } from './components/onboarding/onboardingApi'
import type { ProviderSummary } from './components/onboarding/onboardingApi'
import Sidebar from './components/sidebar/Sidebar'
import {
  buildQuickSessionInput,
  createSwarmSession,
  fetchProjectGitStatus,
  forkSwarmSession,
  pickAndAddProject,
  setSessionAgentMode,
} from './components/sidebar/sidebarApi'
import type { ForkOptions } from './components/sidebar/sidebarApi'
import {
  agentModeForWorkMode,
  defaultProjectOf,
  nextSessionAgentMode,
  projectIdForMode,
  readWorkMode,
  writeWorkMode,
} from './components/sidebar/workMode'
import type { WorkMode } from './components/sidebar/workMode'
import { settingsStore, useSettings } from './stores/settingsStore'
import TeamPanel from './components/team/TeamPanel'
import { locateCardInBoard } from './components/chat/locateCard'
import { ApiError, fetchSessionSnapshot, interruptRun, listProjects, listSessions, steerSession } from './api/client'
import { WsClient } from './api/wsClient'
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
  selectRejections,
  selectRuns,
  selectVisibleSessions,
  useWorkspace,
  workspaceStore,
} from './stores/workspaceStore'
import type { MemoryItem } from './stores/workspaceStore'
import type { Project, ProjectGitStatus, SwarmSession } from './types/swarm'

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
  const rejections = useWorkspace(selectRejections)
  const memory = useWorkspace(selectMemory)
  const loading = useWorkspace(selectLoading)
  const lastError = useWorkspace(selectLastError)
  const settings = useSettings()
  const settingsWasOpen = useRef(false)

  const [boot, setBoot] = useState<BootState>('connecting')
  const [workMode, setWorkMode] = useState<WorkMode>(() => readWorkMode())
  const [retryingProjects, setRetryingProjects] = useState(false)
  const [providers, setProviders] = useState<ProviderSummary[] | null>(null)
  const [gitStatus, setGitStatus] = useState<ProjectGitStatus | null>(null)
  const [addingProject, setAddingProject] = useState(false)
  const [creatingSession, setCreatingSession] = useState(false)
  const [memoryOpen, setMemoryOpen] = useState(false)
  const [regrounding, setRegrounding] = useState(false)
  const [memoryBusyId, setMemoryBusyId] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  // 乐观气泡：消息发出后立刻上屏，等 snapshot 回来再撤掉。
  const [pendingText, setPendingText] = useState<string | null>(null)
  const snapshotAbort = useRef<AbortController | null>(null)

  const activeProject = projects.find((project) => project.id === activeProjectId) ?? null
  // Normal mode always renders the default workspace, even before the selection
  // effect has run; dev keeps whatever project the user picked.
  const workspaceProject = workMode === 'normal' ? defaultProjectOf(projects) : activeProject
  const workspaceProjectId = workspaceProject?.id ?? null
  const health = deriveContextHealth(anchors)
  const waves = extractWaveCards(runs)
  // 正在跑的那一轮：有它才把发送键变「停止」，并把继续发送解释成「引导」。
  const activeRun =
    runs.find((run) => ['planning', 'running', 'verifying'].includes(String(run.phase ?? ''))) ?? null
  const runActive = activeRun !== null
  // 本轮已结束（最近一轮是终态）时，在输入框上方给结论卡；还在跑就不出。
  const finishedRun = selectFinishedRun(runs)

  useEffect(() => {
    // snapshot 里出现新消息就说明服务端已经记录，乐观气泡该撤了。
    if (pendingText !== null) {
      setPendingText(null)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messages.length])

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

  // 工作模式偏好只落 localStorage（服务端没有「模式」字段，不能假装同步）。
  useEffect(() => {
    writeWorkMode(workMode)
  }, [workMode])

  // 普通模式：项目列表一旦包含 default 就自动选中；缺失时清空选择（左下会话
  // 列表随之作废），由左栏显示「默认工作区未就绪」+ 重试，不偷选第一个项目。
  useEffect(() => {
    if (workMode !== 'normal') {
      return
    }
    const target = projectIdForMode(projects, workMode, activeProjectId)
    if (target !== activeProjectId) {
      workspaceStore.setActiveProject(target)
    }
  }, [workMode, projects, activeProjectId])

  // 配置中心关闭后重取项目/Provider：用户刚在「模型」页添加的供应商必须
  // 立刻解除空态（P5-02 E2E 也依赖这条真实刷新路径，不做假状态）。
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
  // 右栏 TeamPanel 自己订阅 tool/board 事件，这里只负责快照失效重取。
  useEffect(() => {
    if (activeSessionId === null) {
      return
    }
    const client = new WsClient({
      sessionId: activeSessionId,
      sinceSeq: workspaceStore.getState().snapshotSeq,
      onEvent: () => {
        // 中栏只关心快照失效；工具流由 TeamPanel 自己的 WsClient 消费。
      },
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

  const reportError = useCallback((message: string): void => {
    workspaceStore.setError(message)
  }, [])

  /**
   * 普通模式默认工作区缺失时的手动重试：重新拉项目列表；成功后上面的选中
   * effect 会自动把 activeProject 落到 default。
   */
  const reloadProjects = useCallback((): void => {
    setRetryingProjects(true)
    void (async () => {
      try {
        const list = await listProjects()
        workspaceStore.setProjects(list)
      } catch (error) {
        reportError(describeError(error, t))
      } finally {
        setRetryingProjects(false)
      }
    })()
  }, [reportError, t])

  /**
   * 会话模式 chip：只 PATCH 当前会话的 agent_mode，其它会话与模式偏好都不动。
   * 列表用后端回写的会话更新，不做「本地先改、失败再猜」。
   */
  const handleToggleActiveSessionMode = useCallback((): void => {
    if (activeSessionId === null) {
      return
    }
    const target = nextSessionAgentMode(activeSession)
    void (async () => {
      try {
        const updated = await setSessionAgentMode(activeSessionId, target)
        const current = workspaceStore.getState()
        workspaceStore.setSessions(
          current.sessions.map((item) => (item.id === updated.id ? updated : item))
        )
      } catch (error) {
        reportError(describeError(error, t))
      }
    })()
  }, [activeSession, activeSessionId, reportError, t])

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

  /**
   * 「点一下即建」：不弹表单，直接按项目 VCS 类型发创建请求并切到新会话。
   * 标题给通用占位（新对话），用户想改名字再走 PATCH/高级新建，不阻塞开工。
   */
  const handleQuickCreateSession = (project: Project): void => {
    if (creatingSession) {
      return
    }
    setCreatingSession(true)
    void (async () => {
      try {
        const created = await createSwarmSession(
          project.id,
          buildQuickSessionInput(project, t('chat.untitled'), agentModeForWorkMode(workMode))
        )
        adoptSession(created)
      } catch (error) {
        reportError(describeError(error, t))
      } finally {
        setCreatingSession(false)
      }
    })()
  }

  /**
   * 高级新建里初始化了 git：重新拉 git-status + 项目列表。
   * 为什么不只改本地状态：会话创建要按 DB 里的 vcs_type 校验，本地假装解锁会
   * 在真正建会话时再失败一次。
   */
  const refreshAfterGitInit = useCallback((): void => {
    if (activeProjectId === null) {
      return
    }
    void (async () => {
      try {
        const [status, list] = await Promise.all([
          fetchProjectGitStatus(activeProjectId),
          listProjects(),
        ])
        setGitStatus(status)
        workspaceStore.setProjects(list)
        setNotice(t('newsession.gitReady'))
      } catch (error) {
        reportError(describeError(error, t))
      }
    })()
  }, [activeProjectId, reportError, t])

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

  // B-A4: jump from a rejection card to the task card in the right-side board.
  const handleLocateCard = (cardId: string): void => {
    locateCardInBoard(cardId)
  }

  // Normal mode with zero projects must still show the sidebar's "default workspace
  // not ready" retry state, so the project-empty onboarding only applies to dev.
  const showOnboarding =
    boot === 'ready' &&
    ((workMode === 'dev' && projects.length === 0) ||
      (providers !== null && providers.length === 0))

  const titleBarProject = workspaceProject?.name ?? t('app.noProject')
  const titleBarSession = activeSession?.title ?? t('chat.untitled')

  const feedEmpty =
    activeSession === null ? (
      <EmptyFeed title={t('empty.noMessages')} text={t('empty.noMessagesHint')} />
    ) : messages.length === 0 ? (
      <EmptyFeed title={t('empty.noMessages')} text={t('empty.noMessagesHint')} />
    ) : undefined

  const titleBarBranch =
    workspaceProject === null || workspaceProject.vcs_type !== 'git'
      ? t('titlebar.folder')
      : (workspaceProject.default_base_branch ?? 'main')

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
            settingsStore.open('models')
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
            creatingSession={creatingSession}
            engineLabel={engineLabelOf(boot, t)}
            engineState={connectivityOf(boot) === 'connected' ? 'connected' : boot === 'connecting' ? 'connecting' : 'offline'}
            workMode={workMode}
            retryingProjects={retryingProjects}
            onWorkModeChange={setWorkMode}
            onRetryProjects={reloadProjects}
            onToggleActiveSessionMode={handleToggleActiveSessionMode}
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
            onQuickCreateSession={handleQuickCreateSession}
            onGitInitialized={refreshAfterGitInit}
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
              rejections={rejections}
              pendingText={pendingText}
              empty={feedEmpty}
              onForkTurn={(turnId) => {
                if (activeSessionId !== null) {
                  handleFork(activeSessionId, { fromTurnId: turnId })
                }
              }}
              onForkWave={handleWaveFork}
              onLocateCard={handleLocateCard}
            />

            {finishedRun !== null ? (
              <RunSummary run={finishedRun} messages={messages} />
            ) : null}

            <Composer
              projectId={workspaceProjectId}
              sessionId={activeSessionId}
              runActive={runActive}
              onOptimistic={(text) => {
                setPendingText(text)
              }}
              onStop={() => {
                if (activeSessionId === null || activeRun === null) {
                  return
                }
                void (async () => {
                  try {
                    await interruptRun(activeSessionId, activeRun.id)
                    await loadSnapshot(activeSessionId)
                  } catch (error) {
                    reportError(error instanceof Error ? error.message : String(error))
                  }
                })()
              }}
              onSteer={async (text) => {
                if (activeSessionId === null) {
                  return
                }
                const result = await steerSession(activeSessionId, text)
                if (!result.ok) {
                  // 没有在跑的 worker 时不要假装送达。
                  reportError(t('chat.steerNoActive'))
                }
                await loadSnapshot(activeSessionId)
              }}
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

          {/* Right pane: P4-05 TeamPanel is self-contained (team.css owns its density). */}
          <TeamPanel sessionId={activeSessionId ?? undefined} />
        </div>
      )}
    </div>
  )
}
