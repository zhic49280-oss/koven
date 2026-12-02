/**
 * 应用外壳（P4-03）：36px TitleBar + 三栏工作台骨架接入真实 store/API。
 *
 * 本阶段交付的接线：
 * - 左栏项目 / 会话列表读 `workspaceStore`（不造假数据；0 项目/0 会话走空态）；
 * - 选中会话 → `setActiveSession` 原子复位 + 拉 `snapshot` 校准 store；
 * - 活跃会话自动挂 `WsClient`（ticket + since_seq 补推 + snapshot_required 重拉），
 *   卸载/切换会话时 dispose 清定时器；
 * - 中栏对话流消费 `messages`，右栏先占位并渲染 8 枚角色精灵（P4-05 接手）。
 *
 * 任何网络/运行时故障都只落到 `lastError` 与离线灯，不抛白屏。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import TitleBar from './components/shell/TitleBar'
import type { EngineConnectivity } from './components/shell/TitleBar'
import RoleAvatar from './components/sprites/RoleAvatar'
import { SPRITE_ROLE_ORDER } from './components/sprites/spriteData'
import { ApiError, fetchSessionSnapshot, listProjects, listSessions } from './api/client'
import { WsClient } from './api/wsClient'
import type { WsConnectionState } from './api/wsClient'
import {
  selectActiveProjectId,
  selectActiveSession,
  selectActiveSessionId,
  selectLastError,
  selectLoading,
  selectMessages,
  selectProjects,
  selectVisibleSessions,
  useWorkspace,
  workspaceStore,
} from './stores/workspaceStore'
import type { ChatTurn, SwarmSession } from './types/swarm'

type BootState = 'connecting' | 'ready' | 'offline'

function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    const hint = error.hint.length > 0 ? `（${error.hint}）` : ''
    return `${error.code}：${error.message}${hint}`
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

function formatRelative(timestamp: number): string {
  const seconds = Math.max(0, Math.round((Date.now() - timestamp) / 1000))
  if (seconds < 60) {
    return `${String(seconds)}s ago`
  }
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) {
    return `${String(minutes)}m ago`
  }
  return `${String(Math.round(minutes / 60))}h ago`
}

function sessionBranchChip(session: SwarmSession | null): string {
  if (session === null) {
    return '—'
  }
  if (session.workspace_mode === 'readonly_head') {
    return `ro: ${session.base_branch ?? 'HEAD'}`
  }
  if (session.session_branch !== undefined && session.session_branch.length > 0) {
    return `wt: ${session.session_branch}`
  }
  return session.workspace_mode === 'direct_workspace' ? 'dir' : '—'
}

function SessionRow({
  session,
  active,
  onSelect,
}: {
  session: SwarmSession
  active: boolean
  onSelect: (id: string) => void
}): JSX.Element {
  const status = session.status ?? 'idle'
  return (
    <button
      type="button"
      className={`ds-session-item${active ? ' is-active' : ''}`}
      onClick={() => {
        onSelect(session.id)
      }}
      aria-current={active ? 'true' : undefined}
    >
      <span className="ds-session-title" title={session.title}>
        {session.title.length > 0 ? session.title : '未命名对话'}
      </span>
      <span className="ds-session-meta">
        <span className={`ds-status-dot ds-status-${status}`} aria-hidden="true" />
        <span>{status}</span>
        <span className="ds-chip">{sessionBranchChip(session)}</span>
        <span className="ds-session-time">{formatRelative(session.updated_at)}</span>
      </span>
    </button>
  )
}

function MessageRow({ turn }: { turn: ChatTurn }): JSX.Element {
  const mine = turn.role === 'user'
  return (
    <article className={`ds-msg${mine ? ' is-user' : ''}`}>
      {mine ? null : <RoleAvatar role="architect" size={24} activity="idle" />}
      <div className="ds-msg-body">
        <div className="ds-msg-role">{mine ? '你' : turn.role}</div>
        <div className="ds-msg-text">{turn.content}</div>
      </div>
    </article>
  )
}

export default function App(): JSX.Element {
  const projects = useWorkspace(selectProjects)
  const activeProjectId = useWorkspace(selectActiveProjectId)
  const visibleSessions = useWorkspace(selectVisibleSessions)
  const activeSessionId = useWorkspace(selectActiveSessionId)
  const activeSession = useWorkspace(selectActiveSession)
  const messages = useWorkspace(selectMessages)
  const loading = useWorkspace(selectLoading)
  const lastError = useWorkspace(selectLastError)

  const [boot, setBoot] = useState<BootState>('connecting')
  const [wsState, setWsState] = useState<WsConnectionState>('idle')
  const snapshotAbort = useRef<AbortController | null>(null)

  const activeProject = projects.find((project) => project.id === activeProjectId) ?? null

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
      workspaceStore.setError(describeError(error))
      workspaceStore.setLoading({ snapshot: false })
    }
  }, [])

  // 首次启动：项目列表是唯一入口；失败 → 空态 + 离线灯。
  // 不设 "已启动" ref：StrictMode 的 mount→cleanup→mount 会 abort 第一次请求，
  // 复用 ref 反而会永久停在 connecting。
  useEffect(() => {
    const controller = new AbortController()
    workspaceStore.setLoading({ projects: true })
    void (async () => {
      try {
        const list = await listProjects(controller.signal)
        if (controller.signal.aborted) {
          return
        }
        workspaceStore.setProjects(list)
        workspaceStore.setLoading({ projects: false })
        setBoot('ready')
      } catch (error) {
        if (controller.signal.aborted) {
          return
        }
        workspaceStore.setError(describeError(error))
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
        const list = await listSessions(activeProjectId, { signal: controller.signal })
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
        workspaceStore.setError(describeError(error))
        workspaceStore.setLoading({ sessions: false })
      }
    })()
    return () => {
      controller.abort()
    }
  }, [activeProjectId, loadSnapshot])

  // 活跃会话 → 事件流；依赖 activeSessionId，切换即重连、离开即清定时器。
  useEffect(() => {
    if (activeSessionId === null) {
      setWsState('idle')
      return
    }
    const client = new WsClient({
      sessionId: activeSessionId,
      sinceSeq: workspaceStore.getState().snapshotSeq,
      onEvent: () => {
        // P4-05：tool/board/card 事件在此写入环形缓冲并驱动右栏；
        // P4-03 只用 WS 保证 seq 连续 + snapshot 兜底，不伪造 UI 状态。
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

  const openSession = (sessionId: string): void => {
    if (sessionId === activeSessionId) {
      return
    }
    workspaceStore.setActiveSession(sessionId)
    void loadSnapshot(sessionId)
  }

  const titleBarProject = activeProject?.name ?? '未添加项目'
  const titleBarBranch = activeProject === null ? null : (activeProject.default_base_branch ?? 'main')
  const titleBarSession = activeSession?.title ?? '新会话 · 尚未开始'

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

      <div className="ds-workbench">
        <aside className="ds-pane ds-pane-left" aria-label="工作区导航">
          <div className="ds-left-section">
            <div className="ds-sec-label">
              项目 <b>{projects.length}</b>
            </div>
            {loading.projects ? <p className="ds-muted">正在读取本地项目…</p> : null}
            {!loading.projects && projects.length === 0 ? (
              <p className="ds-muted">尚未添加本地项目（P4-04 接入引导）。</p>
            ) : null}
            <div className="ds-project-list">
              {projects.map((project) => (
                <button
                  key={project.id}
                  type="button"
                  className={`ds-project${project.id === activeProjectId ? ' is-active' : ''}`}
                  title={project.root_path}
                  onClick={() => {
                    workspaceStore.setActiveProject(project.id)
                  }}
                >
                  <span className="ds-project-icon" aria-hidden="true">
                    {project.name.slice(0, 2).toUpperCase()}
                  </span>
                  <span className="ds-project-body">
                    <span className="ds-project-name">{project.name}</span>
                    <span className="ds-project-meta">
                      {project.vcs_type === 'git' || project.vcs_type === undefined
                        ? (project.default_base_branch ?? 'git')
                        : 'Plain Dir'}
                    </span>
                  </span>
                </button>
              ))}
            </div>
          </div>

          <div className="ds-left-section ds-left-grow">
            <div className="ds-sec-label">
              Swarm 对话 <b>{visibleSessions.length}</b>
            </div>
            {loading.sessions ? <p className="ds-muted">正在读取会话…</p> : null}
            {!loading.sessions && visibleSessions.length === 0 ? (
              <div className="ds-empty">
                <span className="ds-empty-title">还没有 Swarm 对话</span>
                <span className="ds-empty-text">新建对话后，会话列表会读取真实后端数据。</span>
              </div>
            ) : null}
            <div className="ds-session-list" role="list">
              {visibleSessions.map((session) => (
                <SessionRow
                  key={session.id}
                  session={session}
                  active={session.id === activeSessionId}
                  onSelect={openSession}
                />
              ))}
            </div>
          </div>

          <div className="ds-left-footer">
            <div className="ds-sysbar">
              <span className={`ds-engine ds-engine--${connectivityOf(boot)}`}>
                <span className="ds-engine-dot" aria-hidden="true" />
                {boot === 'ready' ? '引擎已连接' : boot === 'connecting' ? '连接中' : '引擎离线'}
              </span>
              <span>ws:{wsState}</span>
            </div>
          </div>
        </aside>

        <section className="ds-pane ds-pane-center" aria-label="Architect 会话">
          <div className="ds-healthbar">
            <span className="ds-health-title">{activeSession?.title ?? 'Architect'}</span>
            <span className="ds-pill">{sessionBranchChip(activeSession)}</span>
            <span className="ds-pill">
              锚点 {activeSession === null ? '—' : `${String(activeSession.stale_anchor_count ?? 0)} stale`}
            </span>
            <span className="ds-muted ds-health-spacer">
              {loading.snapshot ? '同步中…' : `${String(messages.length)} 条消息`}
            </span>
          </div>

          {lastError !== null ? (
            <div className="ds-banner" role="status">
              <span className="ds-banner-icon" aria-hidden="true">
                !
              </span>
              <span className="ds-banner-text">{lastError}</span>
            </div>
          ) : null}

          <div className="ds-feed">
            {activeSession === null ? (
              <div className="ds-empty ds-empty-lg">
                <RoleAvatar role="architect" size={48} activity="idle" />
                <span className="ds-empty-title">从一个目标开始</span>
                <span className="ds-empty-text">
                  选择左侧会话，或用「新建对话」把你的需求交给总控 Architect。
                </span>
              </div>
            ) : messages.length === 0 ? (
              <div className="ds-empty ds-empty-lg">
                <RoleAvatar role="architect" size={48} activity="thinking" />
                <span className="ds-empty-title">会话已就绪，尚无消息</span>
                <span className="ds-empty-text">对话流直接消费 snapshot.messages，不做假数据填充。</span>
              </div>
            ) : (
              messages.map((turn) => <MessageRow key={turn.id} turn={turn} />)
            )}
          </div>

          <div className="ds-composer">
            <div className="ds-input">
              <span className="ds-ph">给团队下达目标…（P4-04 接入多模态输入）</span>
              <div className="ds-input-foot">
                <span className="ds-hint">Enter 发送 · Shift+Enter 换行</span>
                <span className="ds-send" aria-hidden="true">
                  ➤
                </span>
              </div>
            </div>
          </div>
        </section>

        <aside className="ds-pane ds-pane-right" aria-label="团队协作">
          <div className="ds-right-head">
            <span className="ds-badge">Team</span>
            <span className="ds-muted">Overview / Board / Members（P4-05）</span>
          </div>
          <div className="ds-section">
            <div className="ds-sec-label">
              团队编制 <b>7</b>
            </div>
            <div className="ds-roster">
              {SPRITE_ROLE_ORDER.map((role) => (
                <div className="ds-roster-tile" key={role}>
                  <RoleAvatar role={role} size={32} activity="idle" />
                  <span className="ds-roster-name">{role}</span>
                </div>
              ))}
            </div>
          </div>
          <div className="ds-section ds-right-fill">
            <div className="ds-sec-label">Live Activity</div>
            <p className="ds-muted">
              {wsState === 'open'
                ? '事件流已连接，等待 tool.started / tool.completed。'
                : '暂无实时动作：右栏原子动作流在 P4-05 接入。'}
            </p>
          </div>
        </aside>
      </div>
    </div>
  )
}
