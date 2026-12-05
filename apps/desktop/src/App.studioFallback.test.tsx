// @vitest-environment jsdom
/**
 * 日常 → 工作室 keeps the conversation (real-device polish pass).
 *
 * A first-run user has only the default workspace (`id="default"`, registered by
 * the engine). After building a conversation in 日常 they switch to 工作室; the
 * studio used to drop that project (it is not a user folder), which cleared the
 * session list. The rule now: with no user project at all, the studio stays on
 * the default workspace, so `activeSessionId` and `sessions` survive.
 */

import { act } from 'react'
import type { ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { ToastProvider } from '@/components/common'
import { WORK_MODE_STORAGE_KEY } from '@/components/sidebar/workMode'
import { workspaceStore } from '@/stores/workspaceStore'
import { settingsStore } from '@/stores/settingsStore'
import type { Project, SwarmSession } from '@/types/swarm'
import App from './App'

const mocks = vi.hoisted(() => ({ listProjects: vi.fn(), listSessions: vi.fn() }))

vi.mock('@/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/client')>()
  return {
    ...actual,
    listProjects: mocks.listProjects,
    fetchSessionSnapshot: vi.fn(async () => {
      throw new Error('no snapshot in tests')
    }),
    mergeSession: vi.fn(async () => ({ id: 1, status: 'running' })),
    steerSession: vi.fn(async () => ({ ok: false, delivered: 0, text: '' })),
  }
})

vi.mock('@/components/sidebar/sidebarApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/components/sidebar/sidebarApi')>()
  return {
    ...actual,
    listSessions: mocks.listSessions,
    fetchProjectGitStatus: vi.fn(async () => {
      throw new Error('git unavailable in tests')
    }),
    forkSwarmSession: vi.fn(),
  }
})

vi.mock('@/components/onboarding/onboardingApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/components/onboarding/onboardingApi')>()
  return { ...actual, listProviders: vi.fn(async () => []) }
})

vi.mock('@/components/settings/settingsApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/components/settings/settingsApi')>()
  return { ...actual, fetchRoles: vi.fn(async () => []) }
})

vi.mock('@/components/chat/chatApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/components/chat/chatApi')>()
  return {
    ...actual,
    fetchSessionUsage: vi.fn(async () => null),
    regroundSession: vi.fn(async () => undefined),
    patchMemory: vi.fn(async () => undefined),
  }
})

const WORKSPACE: Project = {
  id: 'default',
  name: '默认工作区',
  root_path: 'E:/vscode/koven-agent/.tmp/dev-home/workspaces/default',
  default_base_branch: 'main',
  created_at: 1,
  updated_at: 1,
}

const SESSION: SwarmSession = {
  id: 'sess-solo',
  project_id: 'default',
  title: '日常里建的会话',
  status: 'idle',
  agent_mode: 'chat',
  archived_at: null,
  created_at: 1,
  updated_at: 1,
}

let root: Root | null = null
let container: HTMLDivElement | null = null

function mount(node: ReactNode): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(<I18nProvider initialLocale="zh-CN">{node}</I18nProvider>)
  })
}

async function flush(times = 6): Promise<void> {
  for (let index = 0; index < times; index += 1) {
    await act(async () => {
      await Promise.resolve()
    })
  }
}

beforeEach(() => {
  workspaceStore.reset()
  settingsStore.close()
  window.localStorage.clear()
  mocks.listProjects.mockReset()
  mocks.listSessions.mockReset()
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

describe('工作室默认工作区回退', () => {
  it('only the default workspace exists: the studio keeps it and the session stays active', async () => {
    window.localStorage.setItem(WORK_MODE_STORAGE_KEY, 'dev')
    mocks.listProjects.mockResolvedValue([WORKSPACE])
    mocks.listSessions.mockResolvedValue([SESSION])

    mount(
      <ToastProvider>
        <App />
      </ToastProvider>
    )
    await flush()

    const state = workspaceStore.getState()
    expect(state.activeProjectId).toBe('default')
    expect(state.sessions.map((session) => session.id)).toEqual([SESSION.id])
    expect(state.activeSessionId).toBe(SESSION.id)
    expect(mocks.listSessions).toHaveBeenCalledWith('default', expect.anything())
  })

  it('a user project wins: the studio does not fall back to the default workspace', async () => {
    const userProject: Project = { ...WORKSPACE, id: 'p1', name: 'koven-agent' }
    window.localStorage.setItem(WORK_MODE_STORAGE_KEY, 'dev')
    mocks.listProjects.mockResolvedValue([WORKSPACE, userProject])
    mocks.listSessions.mockResolvedValue([])

    mount(
      <ToastProvider>
        <App />
      </ToastProvider>
    )
    await flush()

    const state = workspaceStore.getState()
    // No silent fallback once a real project exists: the user picks it.
    expect(state.activeProjectId).toBeNull()
  })
})
