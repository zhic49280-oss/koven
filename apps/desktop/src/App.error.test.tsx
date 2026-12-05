// @vitest-environment jsdom
/**
 * App boot failure is recoverable (real-device polish pass).
 *
 * The banner used to be a dead end: a failed boot (engine not up yet, network
 * error) left `lastError` on screen with only "dismiss". Now the banner offers a
 * retry that re-runs the same boot pass once, and a successful retry clears the
 * error. Two clicks must not turn into two request storms.
 */

import { act } from 'react'
import type { ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { zhCN } from '@/i18n/locales/zh-CN'
import { ToastProvider } from '@/components/common'
import { buttonByText } from '@/components/common/testHarness'
import { workspaceStore } from '@/stores/workspaceStore'
import { settingsStore } from '@/stores/settingsStore'
import { ApiError } from '@/api/client'
import type { Project } from '@/types/swarm'
import App from './App'

const mocks = vi.hoisted(() => ({ listProjects: vi.fn() }))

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
    listSessions: vi.fn(async () => []),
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

const DEFAULT_PROJECT: Project = {
  id: 'default',
  name: '默认工作区',
  root_path: 'E:/vscode/koven-agent/.tmp/dev-home/workspaces/default',
  default_base_branch: 'main',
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

/** Drain the boot promise chain (each await is one act tick). */
async function flush(times = 5): Promise<void> {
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

describe('App 启动失败可自愈', () => {
  it('失败时给「重试」动作，重试成功后清掉错误并加载项目', async () => {
    mocks.listProjects
      .mockRejectedValueOnce(new ApiError(0, 'CONNECT_FAILED', 'connect failed', '/projects'))
      .mockResolvedValue([DEFAULT_PROJECT])

    mount(
      <ToastProvider>
        <App />
      </ToastProvider>
    )
    await flush()

    // The failure is reported in the banner, not as a blank screen.
    expect(workspaceStore.getState().lastError).not.toBeNull()
    expect(document.querySelector('.kv-banner')?.textContent).toContain(zhCN['app.error.title'])

    const retry = buttonByText(document.body, zhCN['common.retry'])
    expect(retry).not.toBeNull()

    // Two clicks in the same tick: the guard allows exactly one re-run.
    act(() => {
      retry?.click()
      retry?.click()
    })
    await flush()

    expect(mocks.listProjects).toHaveBeenCalledTimes(2)
    expect(workspaceStore.getState().lastError).toBeNull()
    expect(workspaceStore.getState().projects.map((project) => project.id)).toEqual([
      DEFAULT_PROJECT.id,
    ])
    expect(document.querySelector('.kv-banner')).toBeNull()
  })

  it('重试仍失败时错误保留，并且还能再试一次', async () => {
    mocks.listProjects
      .mockRejectedValueOnce(new ApiError(0, 'CONNECT_FAILED', 'connect failed', '/projects'))
      .mockRejectedValueOnce(new ApiError(0, 'CONNECT_FAILED', 'connect failed', '/projects'))
      .mockResolvedValue([DEFAULT_PROJECT])

    mount(
      <ToastProvider>
        <App />
      </ToastProvider>
    )
    await flush()
    expect(workspaceStore.getState().lastError).not.toBeNull()

    const retry = buttonByText(document.body, zhCN['common.retry'])
    act(() => {
      retry?.click()
    })
    await flush()

    expect(mocks.listProjects).toHaveBeenCalledTimes(2)
    expect(workspaceStore.getState().lastError).not.toBeNull()
    expect(buttonByText(document.body, zhCN['common.retry'])).not.toBeNull()

    // The failed retry released the guard: a second click is a real re-run.
    const again = buttonByText(document.body, zhCN['common.retry'])
    act(() => {
      again?.click()
    })
    await flush()

    expect(mocks.listProjects).toHaveBeenCalledTimes(3)
    expect(workspaceStore.getState().lastError).toBeNull()
    expect(document.querySelector('.kv-banner')).toBeNull()
  })
})
