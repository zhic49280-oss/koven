/**
 * 新建会话弹层（「高级新建」）。
 *
 * 会话级只读 / 独立分支已从界面移除：后端默认 `agent_mode=chat`，
 * 因此这里只断言「标题 + 创建」这一最小形态，以及不再出现旧的隔离选择
 * 与「初始化 git 仓库」面板（历史 UI 的回归锁）。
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

  it('只留标题输入与创建按钮，不再有隔离方式选择', () => {
    const html = renderMarkup(
      <NewSessionDialog open project={GIT} onClose={noop} onCreated={noop} onError={noop} />
    )
    expect(html).toContain('data-testid="new-session-title"')
    expect(html).toContain('data-testid="new-session-submit"')
    expect(html).toContain('chat 模式')
    // 历史 UI：三种隔离值一律不得再出现。
    expect(html).not.toContain('isolated_worktree')
    expect(html).not.toContain('readonly_head')
    expect(html).not.toContain('独立分支（推荐：改动互不影响）')
    expect(html).not.toContain('只读查看（不改任何文件）')
  })

  it('plain 项目同样不再给「初始化 git 仓库」面板', () => {
    const html = renderMarkup(
      <NewSessionDialog open project={PLAIN} onClose={noop} onCreated={noop} onError={noop} />
    )
    expect(html).toContain('data-testid="new-session-title"')
    expect(html).not.toContain('data-testid="git-init-panel"')
    expect(html).not.toContain('data-testid="git-init"')
    expect(html).not.toContain('这个文件夹还不是 git 仓库')
  })

  it('开发模式（agentMode=collab）说明团队协作，不出现旧隔离选项', () => {
    const html = renderMarkup(
      <NewSessionDialog
        open
        project={GIT}
        agentMode="collab"
        onClose={noop}
        onCreated={noop}
        onError={noop}
      />
    )
    expect(html).toContain('新对话使用团队协作模式')
    expect(html).not.toContain('isolated_worktree')
    expect(html).not.toContain('readonly_head')
  })

  it('实时 git-status 已变 git 时也不解锁任何隔离选项', () => {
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
    expect(html).not.toContain('isolated_worktree')
    expect(html).not.toContain('data-testid="git-init-panel"')
  })
})
