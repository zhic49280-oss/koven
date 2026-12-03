/**
 * 左栏（P4-04）：项目切换器 + 同项目多会话列表 + 新建/Fork + 底部设置入口。
 *
 * 「新建对话」默认**点一下即建**（高频动作，不再弹表单）：由 App 注入的
 * `onQuickCreateSession` 负责发请求并把新会话切到前台；旧对话框降级为
 * 「高级新建」—— Ctrl+Shift+N 或右键「新建对话」打开，用来指定标题/隔离方式。
 *
 * 本组件不直接发请求：所有写操作由 App 注入的回调执行，错误统一回落到
 * App 顶部错误条（03 §2.2）；左栏只负责结构与局部弹层状态。
 */

import { useEffect, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { Project, ProjectGitStatus, SwarmSession } from '@/types/swarm'
import NewSessionDialog from './NewSessionDialog'
import ProjectSwitcher from './ProjectSwitcher'
import SessionList from './SessionList'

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
  onSelectProject: (projectId: string) => void
  onAddProject: () => void
  onSelectSession: (sessionId: string) => void
  onForkSession: (sessionId: string) => void
  onSessionCreated: (session: SwarmSession) => void
  /** 「点一下即建」：立刻创建会话并切到前台（失败回错误条）。 */
  onQuickCreateSession: (project: Project) => void
  /** 高级新建里初始化了 git：上层重新拉 git-status 与项目列表。 */
  onGitInitialized: () => void
  onOpenSettings: () => void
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
  onSelectProject,
  onAddProject,
  onSelectSession,
  onForkSession,
  onSessionCreated,
  onQuickCreateSession,
  onGitInitialized,
  onOpenSettings,
  onError,
}: SidebarProps): JSX.Element {
  const t = useT()
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const activeProject = projects.find((project) => project.id === activeProjectId) ?? null

  // 高级新建的键盘入口：Ctrl/⌘+Shift+N。为什么不只用右键：右键菜单不可发现，
  // 键盘党也需要一条固定路径。
  useEffect(() => {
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
  }, [])

  const quickCreate = (): void => {
    if (activeProject === null || creatingSession) {
      return
    }
    onQuickCreateSession(activeProject)
  }

  return (
    <aside className="ds-pane ds-pane-left" aria-label={t('nav.workspace')} data-testid="sidebar">
      <ProjectSwitcher
        projects={projects}
        activeProjectId={activeProjectId}
        gitStatus={gitStatus}
        sessionCount={sessions.length}
        adding={addingProject || loadingProjects}
        onSelect={onSelectProject}
        onAddProject={onAddProject}
      />

      <NewSessionDialog
        key={activeProject?.id ?? 'no-project'}
        open={advancedOpen && activeProject !== null}
        project={activeProject}
        gitStatus={gitStatus}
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
        sessions={sessions}
        archivedSessions={archivedSessions}
        activeSessionId={activeSessionId}
        loading={loadingSessions}
        creating={creatingSession}
        onSelect={onSelectSession}
        onFork={onForkSession}
        onNewSession={quickCreate}
        onNewSessionAdvanced={() => {
          setAdvancedOpen(true)
        }}
      />

      <div className="ds-left-footer">
        <button type="button" className="ds-settings-entry" onClick={onOpenSettings} data-testid="settings-entry">
          <span className="ds-settings-glyph" aria-hidden="true">
            ⚙
          </span>
          <span className="ds-settings-body">
            <span className="ds-settings-title">{t('sidebar.settings')}</span>
            <span className="ds-settings-sub">{t('sidebar.settingsHint')}</span>
          </span>
          <span className="ds-settings-arrow" aria-hidden="true">
            ›
          </span>
        </button>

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
