// @vitest-environment jsdom
/**
 * New application entry — the wiring that must survive the UI switch:
 *
 * 1. boot: real `GET /projects` + `GET /providers` + git status feed the shell
 *    (project name, branch, source count, connectivity);
 * 2. the first-run guide appears exactly when the engine is reachable and no model
 *    source exists, and never again once the user skipped/finished it;
 * 3. the guide's 工作方式 choice is persisted under the shell's `workMode` key and
 *    the shell opens in that space;
 * 4. a failed boot shows 未连接 (never a blank screen) and records the error in the
 *    single error channel (`workspaceStore.lastError`).
 *
 * Only the HTTP/WS boundary is mocked; project/session/snapshot data flows through
 * the real stores, so the assertions are about wiring, not fixtures.
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { ApiError } from '@/api/client'
import type { SessionSnapshot } from '@/api/client'
import { WORK_MODE_STORAGE_KEY } from '@/components/sidebar/workMode'
import type { ProjectGitStatus, SwarmSession } from '@/types/swarm'
import { workspaceStore } from '@/stores/workspaceStore'
import App from './App'

const listProjectsMock = vi.fn<() => Promise<unknown>>()
const fetchSessionSnapshotMock = vi.fn<() => Promise<SessionSnapshot>>()
const listProvidersMock = vi.fn<() => Promise<unknown>>()
const listSessionsMock = vi.fn<() => Promise<SwarmSession[]>>()
const fetchGitStatusMock = vi.fn<() => Promise<ProjectGitStatus>>()

vi.mock('@/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/client')>()
  return {
    ...actual,
    listProjects: () => listProjectsMock(),
    fetchSessionSnapshot: () => fetchSessionSnapshotMock(),
  }
})

vi.mock('@/ui/onboardingApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/ui/onboardingApi')>()
  return { ...actual, listProviders: () => listProvidersMock() }
})

vi.mock('@/components/sidebar/sidebarApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/components/sidebar/sidebarApi')>()
  return {
    ...actual,
    listSessions: () => listSessionsMock(),
    fetchProjectGitStatus: () => fetchGitStatusMock(),
  }
})

vi.mock('@/api/wsClient', () => ({
  WsClient: class {
    connect(): void {
      return undefined
    }
    dispose(): void {
      return undefined
    }
  },
}))

vi.mock('@/ui/settingsApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/ui/settingsApi')>()
  return {
    ...actual,
    fetchTeamPresets: async () => [],
    applyTeamPreset: async () => undefined,
  }
})

const PROJECT = {
  id: 'default',
  name: '默认工作区',
  root_path: 'E:/repo/koven-agent',
  vcs_type: 'git',
  default_base_branch: 'main',
  created_at: 1_700_000_000,
  updated_at: 1_700_000_000,
}

const SESSION: SwarmSession = {
  id: 's1',
  project_id: 'default',
  title: '会话存储并发写',
  agent_mode: 'chat',
  workspace_path: 'E:/repo/koven-agent/.koven/s1',
  created_at: 1_700_000_000,
  updated_at: 1_700_000_000,
  archived_at: null,
}

function snapshotOf(): SessionSnapshot {
  return {
    project: PROJECT,
    session: SESSION,
    runs: [],
    messages: [],
    board: [],
    since_seq: 0,
    snapshot_seq: 1,
    turns: [],
    anchors: { fresh: 0, stale: 0, missing: 0, unknown: 0, total: 0, items: [] },
    memory: {},
    rejections: [],
    members: [],
  }
}

function gitStatusOf(branch: string, dirty: boolean): ProjectGitStatus {
  return {
    project_id: 'default',
    name: '默认工作区',
    root_path: 'E:/repo/koven-agent',
    vcs_type: 'git',
    current_branch: branch,
    default_base_branch: 'main',
    is_dirty: dirty,
    head_sha: 'abc123',
    unborn_head: false,
    agents_md_sha256: '',
    registered_vcs_type: 'git',
    registered_agents_md_sha256: '',
  }
}

let root: Root | null = null
let container: HTMLDivElement | null = null

function mount(): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <App />
      </I18nProvider>
    )
  })
}

async function flush(): Promise<void> {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
    await Promise.resolve()
  })
}

function click(selector: string): void {
  const element = document.querySelector(selector)
  if (element === null) {
    throw new Error(`missing ${selector}`)
  }
  act(() => {
    ;(element as HTMLElement).click()
  })
}

function text(): string {
  return document.body.textContent ?? ''
}

beforeEach(() => {
  workspaceStore.reset()
  window.localStorage.clear()
  listProjectsMock.mockReset().mockResolvedValue([PROJECT])
  listProvidersMock.mockReset().mockResolvedValue([])
  listSessionsMock.mockReset().mockResolvedValue([SESSION])
  fetchSessionSnapshotMock.mockReset().mockResolvedValue(snapshotOf())
  fetchGitStatusMock.mockReset().mockResolvedValue(gitStatusOf('main', true))
})

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  root = null
  container?.remove()
  container = null
  document.body.innerHTML = ''
  window.localStorage.clear()
})

describe('new app entry', () => {
  it('启动后渲染设计稿外壳，并用真实数据填标题栏', async () => {
    listProvidersMock.mockResolvedValue([
      { id: 'anthropic', name: 'Anthropic', type: 'anthropic', default_model: 'x', has_key: true },
      { id: 'openai', name: 'OpenAI', type: 'openai', default_model: 'y', has_key: false },
    ])

    mount()
    await flush()

    expect(document.querySelector('[data-testid="workspace-root"]')).not.toBeNull()
    expect(text()).toContain('默认工作区')
    expect(text()).toContain('main')
    expect(document.querySelector('.tb-user')?.getAttribute('aria-label')).toBe(
      '已连接 2 个模型来源'
    )
    expect(workspaceStore.getState().activeProjectId).toBe('default')
    expect(listSessionsMock).toHaveBeenCalled()
    expect(fetchSessionSnapshotMock).toHaveBeenCalled()
    expect(workspaceStore.getState().activeSessionId).toBe('s1')
  })

  it('没有模型来源时出现三步引导；已有来源时不出现', async () => {
    mount()
    await flush()
    expect(document.querySelector('[data-testid="firstrun-dialog"]')).not.toBeNull()

    act(() => {
      root?.unmount()
    })
    document.body.innerHTML = ''
    workspaceStore.reset()

    listProvidersMock.mockResolvedValue([
      { id: 'anthropic', name: 'Anthropic', type: 'anthropic', default_model: 'x', has_key: true },
    ])
    mount()
    await flush()
    expect(document.querySelector('[data-testid="firstrun-dialog"]')).toBeNull()
  })

  it('引导里选工作室：写入 workMode 偏好，外壳按该空间打开', async () => {
    mount()
    await flush()
    expect(window.localStorage.getItem(WORK_MODE_STORAGE_KEY)).toBe('normal')

    click('.pathcard[data-path="studio"]')
    await flush()

    expect(window.localStorage.getItem(WORK_MODE_STORAGE_KEY)).toBe('dev')
    expect(
      document.querySelector('.mode-switch button[data-space="studio"]')?.getAttribute('aria-selected')
    ).toBe('true')
  })

  it('跳过引导：记在本机，之后不再出现', async () => {
    mount()
    await flush()
    click('[data-testid="firstrun-skip"]')
    await flush()

    expect(window.localStorage.getItem('koven.desktop.firstRun.done')).toBe('done')
    expect(document.querySelector('[data-testid="firstrun-dialog"]')).toBeNull()
  })

  it('启动失败：标题栏显示未连接，错误进入唯一错误通道', async () => {
    const failure = new ApiError(0, 'ENGINE_UNREACHABLE', '本地引擎不可用', '/projects')
    listProjectsMock.mockRejectedValue(failure)

    mount()
    await flush()

    expect(text()).toContain('未连接')
    expect(workspaceStore.getState().lastError).toBe('连接不上本地服务，请重启应用后重试。')
    expect(listSessionsMock).not.toHaveBeenCalled()
  })
})
