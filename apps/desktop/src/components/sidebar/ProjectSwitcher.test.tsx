/**
 * P4-04 项目切换器：Git 分支/脏点 vs Plain Dir，且不伪造脏状态。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { Project, ProjectGitStatus } from '@/types/swarm'
import ProjectSwitcher from './ProjectSwitcher'

const GIT: Project = {
  id: 'p1',
  name: 'koven-agent',
  root_path: 'E:/vscode/koven-agent',
  vcs_type: 'git',
  default_base_branch: 'main',
  created_at: 1,
  updated_at: 1,
}

const PLAIN: Project = {
  id: 'p2',
  name: 'notes',
  root_path: 'E:/notes',
  vcs_type: 'plain',
  created_at: 1,
  updated_at: 1,
}

function status(dirty: boolean): ProjectGitStatus {
  return {
    project_id: 'p1',
    name: GIT.name,
    root_path: GIT.root_path,
    vcs_type: 'git',
    current_branch: 'feat/ui',
    default_base_branch: 'main',
    is_dirty: dirty,
    head_sha: 'abcdef1234567890',
    unborn_head: false,
    agents_md_sha256: '',
    registered_vcs_type: 'git',
    registered_agents_md_sha256: '',
  }
}

function render(gitStatus: ProjectGitStatus | null, adding = false): string {
  return renderMarkup(
    <ProjectSwitcher
      projects={[GIT, PLAIN]}
      activeProjectId="p1"
      gitStatus={gitStatus}
      adding={adding}
      onSelect={() => undefined}
      onAddProject={() => undefined}
    />
  )
}

describe('ProjectSwitcher', () => {
  it('Git 项目显示实时分支与脏点，非 Git 显示 Plain Dir', () => {
    const html = render(status(true))
    expect(html).toContain('feat/ui')
    expect(html).toContain('is-dirty')
    expect(html).toContain('文件夹')
    expect(html).toContain('有未保存的改动')
  })

  it('干净工作区不亮脏点', () => {
    const html = render(status(false))
    expect(html).toContain('没有未保存的改动')
    expect(html).not.toContain('is-dirty')
  })

  it('Git 状态未返回时回落到注册默认分支，不猜脏状态', () => {
    const html = render(null)
    expect(html).toContain('main')
    expect(html).not.toContain('is-dirty')
  })

  it('添加按钮在选择中禁用', () => {
    const html = render(null, true)
    expect(html).toContain('正在选择…')
    expect(html).toContain('disabled=""')
    expect(html).toContain('data-testid="add-project"')
  })

  it('没有项目时显示「还没有项目。添加一个文件夹。」', () => {
    const html = renderMarkup(
      <ProjectSwitcher
        projects={[]}
        activeProjectId={null}
        gitStatus={null}
        adding={false}
        onSelect={() => undefined}
        onAddProject={() => undefined}
      />
    )
    expect(html).toContain('<span class="ds-empty-title">还没有项目。添加一个文件夹。</span>')
    expect(html).toContain('data-testid="projects-empty"')
    expect(html).toContain('data-testid="add-project"')
  })
})
