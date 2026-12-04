/**
 * 左栏两种工作模式的 SSR 契约：
 * - 普通：默认工作区卡片 / 缺失时「默认工作区未就绪」+ 重试；没有项目列表与
 *   添加文件夹入口（不选文件夹）；也没有高级新建弹窗；
 * - 开发：保留项目列表与添加文件夹；
 * - 「对话」标题行的模式 chip 跟随当前会话 agent_mode。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { Project, SwarmSession } from '@/types/swarm'
import Sidebar from './Sidebar'
import type { SidebarProps } from './Sidebar'
import type { WorkMode } from './workMode'

const DEFAULT_PROJECT: Project = {
  id: 'default',
  name: '默认工作区',
  root_path: 'C:/Users/me/workspaces/default',
  vcs_type: 'plain',
  created_at: 1,
  updated_at: 1,
}

const DEV_PROJECT: Project = {
  id: 'p1',
  name: 'my-app',
  root_path: 'E:/my-app',
  vcs_type: 'git',
  default_base_branch: 'main',
  created_at: 1,
  updated_at: 1,
}

function session(overrides: Partial<SwarmSession> = {}): SwarmSession {
  return {
    id: 's1',
    project_id: 'default',
    title: '聊天',
    status: 'idle',
    agent_mode: 'chat',
    created_at: 1,
    updated_at: 1,
    ...overrides,
  }
}

function renderSidebar(
  workMode: WorkMode,
  overrides: Partial<SidebarProps> = {}
): string {
  const props: SidebarProps = {
    projects: [DEV_PROJECT, DEFAULT_PROJECT],
    activeProjectId: workMode === 'normal' ? 'default' : 'p1',
    gitStatus: null,
    sessions: [],
    archivedSessions: [],
    activeSessionId: null,
    loadingProjects: false,
    loadingSessions: false,
    addingProject: false,
    creatingSession: false,
    engineLabel: '已连接',
    engineState: 'connected',
    workMode,
    onWorkModeChange: () => undefined,
    onSelectProject: () => undefined,
    onAddProject: () => undefined,
    onSelectSession: () => undefined,
    onForkSession: () => undefined,
    onSessionCreated: () => undefined,
    onQuickCreateSession: () => undefined,
    onGitInitialized: () => undefined,
    onRetryProjects: () => undefined,
    onToggleActiveSessionMode: () => undefined,
    onError: () => undefined,
    ...overrides,
  }
  return renderMarkup(<Sidebar {...props} />)
}

describe('Sidebar 普通模式', () => {
  it('普通模式：显示模式切换，不显示项目列表，也不把默认工作区当项目卡片', () => {
    const html = renderSidebar('normal')
    expect(html).toContain('data-testid="mode-switch"')
    expect(html).toContain('aria-pressed="true" data-testid="mode-option-normal"')
    expect(html).not.toContain('data-testid="default-workspace"')
    expect(html).not.toContain('data-testid="default-workspace-card"')
    expect(html).not.toContain('data-testid="project-switcher"')
    expect(html).not.toContain('data-testid="project-row"')
    expect(html).not.toContain('data-testid="add-project"')
    // 普通模式不弹高级新建表单（没有文件夹可选）。
    expect(html).not.toContain('data-testid="new-session-dialog"')
  })

  it('default 项目缺失：显示「默认工作区未就绪」与重试，且新建置灰', () => {
    const html = renderSidebar('normal', { projects: [DEV_PROJECT], activeProjectId: 'p1' })
    expect(html).toContain('data-testid="default-workspace-empty"')
    expect(html).toContain('默认工作区未就绪')
    expect(html).toContain('data-testid="retry-default-workspace"')
    expect(html).toContain('重试')
    expect(html).toContain('data-testid="new-session-lg"')
    expect(html).toContain('disabled=""')
  })

  it('重试进行中按钮显示「正在重试…」并禁用', () => {
    const html = renderSidebar('normal', {
      projects: [],
      activeProjectId: null,
      retryingProjects: true,
    })
    expect(html).toContain('正在重试…')
    expect(html).toContain('aria-pressed="true" data-testid="mode-option-normal"')
  })

  it('普通模式没有会话时给「还没有对话。」', () => {
    const html = renderSidebar('normal', { sessions: [], activeSessionId: null })
    expect(html).toContain('<span class="ds-empty-title">还没有对话。</span>')
  })
})

describe('Sidebar 开发模式', () => {
  it('只列用户项目（默认工作区不出现），保留「添加文件夹」', () => {
    const html = renderSidebar('dev')
    expect(html).toContain('aria-pressed="true" data-testid="mode-option-dev"')
    expect(html).toContain('data-testid="project-switcher"')
    expect(html).toContain('data-testid="add-project"')
    // DEFAULT_PROJECT must never show up as a project in dev mode.
    expect((html.match(/data-testid="project-row"/g) ?? []).length).toBe(1)
    expect(html).not.toContain('默认工作区')
    expect(html).not.toContain('data-testid="default-workspace-empty"')
  })

  it('没有用户项目时给「还没有项目。添加一个文件夹。」', () => {
    const html = renderSidebar('dev', { projects: [DEFAULT_PROJECT], activeProjectId: null })
    expect(html).toContain('<span class="ds-empty-title">还没有项目。添加一个文件夹。</span>')
  })

  it('未选项目时不显示会话行，只给「选一个项目看它的对话。」', () => {
    const html = renderSidebar('dev', {
      sessions: [session()],
      activeSessionId: 's1',
      activeProjectId: null,
    })
    expect(html).toContain('<span class="ds-empty-title">选一个项目看它的对话。</span>')
    expect(html).not.toContain('data-testid="session-row"')
  })

  it('选中项目但没有会话时给「这个项目还没有对话。」', () => {
    const html = renderSidebar('dev', { sessions: [], activeProjectId: 'p1' })
    expect(html).toContain('<span class="ds-empty-title">这个项目还没有对话。</span>')
  })
})

describe('Sidebar 不再渲染状态筛选行', () => {
  it('没有「全部 / 进行中 / 阻塞」筛选 chip', () => {
    const html = renderSidebar('dev', {
      sessions: [session({ id: 's1', status: 'live' })],
      activeSessionId: 's1',
    })
    expect(html).not.toContain('data-testid="session-filters"')
    expect(html).not.toContain('进行中')
    expect(html).not.toContain('阻塞<b>')
    // 状态徽章仍在会话行上。
    expect(html).toContain('data-testid="session-row"')
    expect(html).toContain('data-status="live"')
  })
})

describe('Sidebar 会话模式 chip', () => {
  it('当前会话 chat → chip 显示普通', () => {
    const html = renderSidebar('normal', {
      sessions: [session({ agent_mode: 'chat' })],
      activeSessionId: 's1',
    })
    expect(html).toContain('data-testid="session-mode-chip"')
    expect(html).toContain('data-agent-mode="chat"')
    expect(html).toContain('>普通</button>')
  })

  it('当前会话 collab → chip 显示开发', () => {
    const html = renderSidebar('dev', {
      sessions: [session({ agent_mode: 'collab' })],
      activeSessionId: 's1',
    })
    expect(html).toContain('data-agent-mode="collab"')
    expect(html).toContain('>开发</button>')
  })

  it('没有选中会话时不显示 chip', () => {
    const html = renderSidebar('normal', { sessions: [session()], activeSessionId: null })
    expect(html).not.toContain('data-testid="session-mode-chip"')
  })
})
