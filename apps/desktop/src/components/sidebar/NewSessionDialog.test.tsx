/**
 * P4-04 新建会话弹层：Git 项目可选 worktree，plain 项目只能只读。
 *
 * P1 起这个弹层是「高级新建」；plain 项目不再只丢一行小字，而是给一块
 * 可操作面板（初始化 git 仓库）。实时 git-status 已变成 git 时必须当场解锁，
 * 否则用户点完「初始化」下拉还是灰的。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { Project, ProjectGitStatus } from '@/types/swarm'
import NewSessionDialog from './NewSessionDialog'

const GIT: Project = {
  id: 'p1',
  name: 'demo',
  root_path: 'E:/demo',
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

const PLAIN_NOW_GIT: ProjectGitStatus = {
  project_id: 'p2',
  name: 'notes',
  root_path: 'E:/notes',
  vcs_type: 'git',
  current_branch: 'master',
  default_base_branch: 'master',
  is_dirty: false,
  head_sha: 'a'.repeat(40),
  unborn_head: false,
  agents_md_sha256: '',
  registered_vcs_type: 'plain',
  registered_agents_md_sha256: '',
}

const noop = (): void => undefined

describe('NewSessionDialog', () => {
  it('关闭时不渲染任何 DOM', () => {
    const html = renderMarkup(
      <NewSessionDialog open={false} project={GIT} onClose={noop} onCreated={noop} onError={noop} />
    )
    expect(html).toBe('')
  })

  it('Git 项目两种隔离策略都可选，默认 worktree', () => {
    const html = renderMarkup(
      <NewSessionDialog open project={GIT} onClose={noop} onCreated={noop} onError={noop} />
    )
    expect(html).toContain('独立分支（推荐：改动互不影响）')
    expect(html).toContain('只读查看（不改任何文件）')
    expect(html).toContain('value="isolated_worktree"')
    expect(html).not.toContain('这个文件夹还不是 git 仓库')
    // Git 项目不需要「初始化」面板。
    expect(html).not.toContain('data-testid="git-init-panel"')
  })

  it('Plain Dir 项目禁用 worktree，并给可操作的「初始化 git 仓库」按钮', () => {
    const html = renderMarkup(
      <NewSessionDialog open project={PLAIN} onClose={noop} onCreated={noop} onError={noop} />
    )
    expect(html).toContain('这个文件夹还不是 git 仓库，独立分支不可用。')
    expect(html).toContain('disabled=""')
    expect(html).toContain('value="readonly_head"')
    expect(html).toContain('data-testid="git-init-panel"')
    expect(html).toContain('data-testid="git-init"')
    expect(html).toContain('初始化 git 仓库')
  })

  it('初始化成功后（实时 git-status 已变 git）当场解锁独立分支', () => {
    const html = renderMarkup(
      <NewSessionDialog
        open
        project={PLAIN}
        gitStatus={PLAIN_NOW_GIT}
        onClose={noop}
        onCreated={noop}
        onError={noop}
      />
    )
    expect(html).not.toContain('这个文件夹还不是 git 仓库')
    expect(html).not.toContain('data-testid="git-init-panel"')
    expect(html).not.toContain('disabled=""')
    expect(html).toContain('value="isolated_worktree"')
  })
})
