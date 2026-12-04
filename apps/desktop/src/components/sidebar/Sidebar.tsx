/**
 * 左栏（P4-04）：工作模式切换 + 项目切换器 + 同项目多会话列表 + 新建/Fork +
 * 底部连接状态。
 *
 * 「新建对话」有两层入口：列表上方虚线大按钮 + 列表头小按钮。大按钮打开既有
 * `NewSessionDialog`（可指定标题），小按钮保持「点一下即建」的高频路径
 * （由 App 注入的 `onQuickCreateSession` 负责发请求并把新会话切到前台）。
 *
 * 两种工作模式（普通 / 开发）：
 * - 普通：不显示项目列表，也不把 `default` 工作区当成项目卡片；固定使用项目
 *   `default`，默认项目缺失时只显示「默认工作区未就绪」+ 重试（不偷选其他项目）；
 * - 开发：显示用户项目列表（`default` 工作区永远不出现）/ 添加文件夹 / 高级新建，
 *   新建会话走团队协作。
 * 切换模式只影响**新建**；已有会话由用户点「对话」标题行的模式 chip 手动 PATCH。
 *
 * 本组件不直接发请求（除模式 chip 也由 App 回调执行）：所有写操作由 App 注入，
 * 错误统一回落到 App 顶部错误条（03 §2.2）。
 */

import { useEffect, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { Project, ProjectGitStatus, SwarmSession } from '@/types/swarm'
import ModeSwitch from './ModeSwitch'
import NewSessionDialog from './NewSessionDialog'
import ProjectSwitcher from './ProjectSwitcher'
import SessionList from './SessionList'
import {
  DEFAULT_PROJECT_ID,
  agentModeForWorkMode,
  defaultProjectOf,
  type WorkMode,
} from './workMode'
import { sessionAgentMode } from './sidebarApi'

export interface SidebarProps {
  projects: Project[]
  activeProjectId: string | null
  gitStatus: ProjectGitStatus | null
  sessions: SwarmSession[]
  archivedSessions: SwarmSession[]
  activeSessionId: string | null
  loadingProjects: boolean
  loadingSessions: boolean
  addingProject: boolean
  /** 一键新建进行中：按钮置灰防止连点建出多条空会话。 */
  creatingSession: boolean
  engineLabel: string
  engineState: 'connected' | 'connecting' | 'offline'
  /** 当前工作模式：普通（默认工作区）/ 开发（自选文件夹）。 */
  workMode: WorkMode
  /** 重试默认项目探测进行中。 */
  retryingProjects?: boolean
  onWorkModeChange: (mode: WorkMode) => void
  onSelectProject: (projectId: string) => void
  onAddProject: () => void
  onSelectSession: (sessionId: string) => void
  onForkSession: (sessionId: string) => void
  onSessionCreated: (session: SwarmSession) => void
  /** 「点一下即建」：立刻创建会话并切到前台（失败回错误条）。 */
  onQuickCreateSession: (project: Project) => void
  /** 高级新建里初始化了 git：上层重新拉 git-status 与项目列表。 */
  onGitInitialized: () => void
  /** 重新拉 `GET /projects`（普通模式默认工作区缺失时的手动重试）。 */
  onRetryProjects: () => void
  /** 对当前会话切换 agent_mode（普通 ⇄ 开发）；不触碰其他会话。 */
  onToggleActiveSessionMode: () => void
  onError: (message: string) => void
}

export default function Sidebar({
  projects,
  activeProjectId,
  gitStatus,
  sessions,
  archivedSessions,
  activeSessionId,
  loadingProjects,
  loadingSessions,
  addingProject,
  creatingSession,
  engineLabel,
  engineState,
  workMode,
  retryingProjects = false,
  onWorkModeChange,
  onSelectProject,
  onAddProject,
  onSelectSession,
  onForkSession,
  onSessionCreated,
  onQuickCreateSession,
  onGitInitialized,
  onRetryProjects,
  onToggleActiveSessionMode,
  onError,
}: SidebarProps): JSX.Element {
  const t = useT()
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const isNormal = workMode === 'normal'
  const defaultProject = defaultProjectOf(projects)
  const activeProject = projects.find((project) => project.id === activeProjectId) ?? null
  // Dev never exposes the default workspace as a project, neither as a picker row
  // nor as the "current project" fallback.
  const devProjects = projects.filter((project) => project.id !== DEFAULT_PROJECT_ID)
  // Normal mode always talks to the default workspace; dev keeps the current pick.
  const effectiveProject = isNormal ? defaultProject : activeProject
  // Dev with no locked project shows the "pick a project" hint and no session rows
  // (stale rows from a previous project must not leak into the empty state).
  const showSessions = isNormal || activeProject !== null
  const sessionRows = showSessions ? sessions : []
  const archivedRows = showSessions ? archivedSessions : []
  const emptyHint = isNormal
    ? t('sidebar.empty.noSessions')
    : activeProject === null
      ? t('sidebar.empty.pickProject')
      : t('sidebar.empty.projectSessions')
  const activeSession =
    sessionRows.find((session) => session.id === activeSessionId) ??
    archivedRows.find((session) => session.id === activeSessionId) ??
    null
  const activeAgentMode = activeSession === null ? null : sessionAgentMode(activeSession)

  // 高级新建的键盘入口：Ctrl/⌘+Shift+N。普通模式没有「选文件夹」表单可填，
  // 因此不注册该快捷键，避免弹出一个无意义的标题框。
  useEffect(() => {
    if (isNormal) {
      return undefined
    }
    const onKeyDown = (event: KeyboardEvent): void => {
      if ((event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === 'n') {
        event.preventDefault()
        setAdvancedOpen(true)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [isNormal])

  const quickCreate = (): void => {
    if (effectiveProject === null || creatingSession) {
      return
    }
    onQuickCreateSession(effectiveProject)
  }

  return (
    <aside className="ds-pane ds-pane-left" aria-label={t('nav.workspace')} data-testid="sidebar">
      <ModeSwitch mode={workMode} onChange={onWorkModeChange} />

      {isNormal ? (
        defaultProject === null ? (
          <section className="ds-left-section" data-testid="default-workspace-empty">
            <div className="ds-empty">
              <span className="ds-empty-title">{t('mode.defaultMissing')}</span>
              <span className="ds-empty-text">{t('mode.defaultMissingHint')}</span>
              <button
                type="button"
                className="ds-btn-primary ds-btn-sm"
                onClick={onRetryProjects}
                disabled={retryingProjects || loadingProjects}
                data-testid="retry-default-workspace"
              >
                {retryingProjects || loadingProjects ? t('mode.retrying') : t('mode.retry')}
              </button>
            </div>
          </section>
        ) : null
      ) : (
        <ProjectSwitcher
          projects={devProjects}
          activeProjectId={activeProjectId}
          gitStatus={gitStatus}
          sessionCount={sessionRows.length}
          adding={addingProject || loadingProjects}
          onSelect={onSelectProject}
          onAddProject={onAddProject}
        />
      )}

      <NewSessionDialog
        key={effectiveProject?.id ?? 'no-project'}
        open={advancedOpen && !isNormal && effectiveProject !== null}
        project={effectiveProject}
        gitStatus={gitStatus}
        agentMode={agentModeForWorkMode(workMode)}
        onClose={() => {
          setAdvancedOpen(false)
        }}
        onCreated={(session) => {
          setAdvancedOpen(false)
          onSessionCreated(session)
        }}
        onGitInitialized={onGitInitialized}
        onError={onError}
      />

      <SessionList
        sessions={sessionRows}
        archivedSessions={archivedRows}
        activeSessionId={activeSessionId}
        loading={loadingSessions}
        creating={creatingSession}
        newSessionDisabled={effectiveProject === null}
        newSessionNeedsFolder={isNormal ? defaultProject === null : devProjects.length === 0}
        activeAgentMode={activeAgentMode}
        emptyHint={emptyHint}
        onToggleAgentMode={onToggleActiveSessionMode}
        onSelect={onSelectSession}
        onFork={onForkSession}
        onNewSession={quickCreate}
        onNewSessionAdvanced={
          isNormal
            ? undefined
            : () => {
                setAdvancedOpen(true)
              }
        }
      />

      <div className="ds-left-footer">
        <div className="ds-sysbar">
          <span className={`ds-engine ds-engine--${engineState}`}>
            <span className="ds-engine-dot" aria-hidden="true" />
            {engineLabel}
          </span>
        </div>
      </div>
    </aside>
  )
}
