/**
 * P4-04 新建会话弹层：Git 项目可选 worktree，plain 项目只能只读。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { Project } from '@/types/swarm'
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
    expect(html).not.toContain('这个文件夹不是 Git 仓库')
  })

  it('Plain Dir 项目禁用 worktree 并给出提示', () => {
    const html = renderMarkup(
      <NewSessionDialog open project={PLAIN} onClose={noop} onCreated={noop} onError={noop} />
    )
    expect(html).toContain('这个文件夹不是 Git 仓库')
    expect(html).toContain('disabled=""')
    expect(html).toContain('value="readonly_head"')
  })
})
