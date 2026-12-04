/**
 * 左栏项目切换器（03 §2.2-1）：Git 分支/脏点 vs 普通文件夹。
 *
 * 只展示真实 `Project` 字段；`gitStatus` 只对当前激活项目实时探测
 * （`GET /projects/{id}/git-status`），其余项目显示注册时的默认分支，
 * 不伪造脏状态。会话计数也只在激活项目上给（左栏只加载了它的会话）。
 *
 * P4-04b：卡片化 + 元信息行「git · 分支 · N 个对话 · 时间」（UI_SPEC §5）。
 */

import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { Project, ProjectGitStatus } from '@/types/swarm'
import { useRelativeLabel } from './format'

export interface ProjectSwitcherProps {
  projects: Project[]
  activeProjectId: string | null
  gitStatus: ProjectGitStatus | null
  /** 激活项目的会话数（未加载的项目传 null，不显示假计数）。 */
  sessionCount?: number | null
  adding: boolean
  onSelect: (projectId: string) => void
  onAddProject: () => void
}

function initials(name: string): string {
  const clean = name.trim()
  return clean.length === 0 ? '?' : clean.slice(0, 2).toUpperCase()
}

function isGitProject(project: Project): boolean {
  return project.vcs_type === 'git'
}

export default function ProjectSwitcher({
  projects,
  activeProjectId,
  gitStatus,
  sessionCount = null,
  adding,
  onSelect,
  onAddProject,
}: ProjectSwitcherProps): JSX.Element {
  const t = useT()
  const timeLabel = useRelativeLabel()
  return (
    <section className="ds-left-section" data-testid="project-switcher">
      <div className="ds-sec-label">
        <span>
          {t('nav.projects')} <b>{projects.length}</b>
        </span>
        <button
          type="button"
          className="ds-add-project"
          onClick={onAddProject}
          disabled={adding}
          data-testid="add-project"
        >
          {adding ? t('sidebar.adding') : t('empty.addFolder')}
        </button>
      </div>

      {projects.length === 0 ? (
        <div className="ds-empty" data-testid="projects-empty">
          <span className="ds-empty-title">{t('sidebar.empty.noProjects')}</span>
        </div>
      ) : (
        <div className="ds-project-list" role="list">
          {projects.map((project) => {
            const active = project.id === activeProjectId
            const git = isGitProject(project)
            const live = active ? gitStatus : null
            const branch = live?.current_branch ?? project.default_base_branch ?? 'main'
            const dirty = live?.is_dirty === true
            const count = active ? sessionCount : null
            return (
              <button
                key={project.id}
                type="button"
                role="listitem"
                className={`ds-project${active ? ' is-active' : ''}`}
                title={project.root_path}
                onClick={() => {
                  onSelect(project.id)
                }}
                data-testid="project-row"
                data-project-id={project.id}
              >
                <span className="ds-project-icon" aria-hidden="true">
                  {initials(project.name)}
                </span>
                <span className="ds-project-body">
                  <span className="ds-project-name">{project.name}</span>
                  <span className="ds-project-meta">
                    {git ? (
                      <>
                        <span className="ds-project-vcs">git</span>
                        <span className="ds-project-sep" aria-hidden="true">
                          ·
                        </span>
                        <span className="ds-project-branch" title={t('sidebar.currentBranch')}>
                          {branch}
                        </span>
                        {dirty ? (
                          <span
                            className="ds-dirty-dot is-dirty"
                            title={t('sidebar.dirty')}
                            aria-label={t('sidebar.dirty')}
                          />
                        ) : (
                          <span className="ds-dirty-dot" title={t('sidebar.clean')} aria-label={t('sidebar.clean')} />
                        )}
                        {count !== null ? (
                          <>
                            <span className="ds-project-sep" aria-hidden="true">
                              ·
                            </span>
                            <span>{t('sidebar.sessionCount', { count })}</span>
                          </>
                        ) : null}
                      </>
                    ) : (
                      <span className="ds-plain-badge">{t('titlebar.folder')}</span>
                    )}
                    <span className="ds-project-time">{timeLabel(project.updated_at)}</span>
                  </span>
                </span>
                {active && live?.unborn_head === true ? (
                  <span className="ds-project-flag" title={t('sidebar.noCommits')}>
                    {t('sidebar.noCommits')}
                  </span>
                ) : null}
              </button>
            )
          })}
        </div>
      )}
    </section>
  )
}
