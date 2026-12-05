// @vitest-environment jsdom
/**
 * App shell: the two spaces and the space preference (UI redesign W3).
 *
 * What this file proves:
 * - 日常 does not expose the studio navigation (`data-studio-nav` absent, the
 *   studio host is `hidden`), 工作室 flips both;
 * - the stored preference is read on boot (the same `workMode.ts` key);
 * - clicking a space tab writes that key back, so the choice survives a restart.
 *
 * Network is mocked at the module boundary: this test is about wiring, not data.
 */

import { act } from 'react'
import type { ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { renderMarkup } from '@/test/render'
import { I18nProvider } from '@/i18n'
import { ToastProvider } from '@/components/common'
import { WORK_MODE_STORAGE_KEY } from '@/components/sidebar/workMode'
import { workspaceStore } from '@/stores/workspaceStore'
import { settingsStore } from '@/stores/settingsStore'
import App from './App'

vi.mock('@/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/client')>()
  return {
    ...actual,
    listProjects: vi.fn(async () => []),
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

function spaceHost(html: string, space: 'solo' | 'studio'): string {
  const match = html.match(new RegExp(`<div[^>]*data-space="${space}"[^>]*>`))
  return match?.[0] ?? ''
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

function clickSpace(space: 'solo' | 'studio'): void {
  const button = document.querySelector(`.kv-titlebar__mode[data-space="${space}"]`)
  if (button === null) {
    throw new Error(`space button ${space} not found`)
  }
  act(() => {
    ;(button as HTMLButtonElement).click()
  })
}

beforeEach(() => {
  workspaceStore.reset()
  settingsStore.close()
  window.localStorage.clear()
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

describe('App 两空间', () => {
  it('日常：solo 可见，studio 隐藏且不出现项目导航', () => {
    const html = renderMarkup(<ToastProvider><App /></ToastProvider>)
    expect(html).toContain('data-space="solo"')
    expect(spaceHost(html, 'solo')).not.toContain('hidden')
    expect(spaceHost(html, 'studio')).toContain('hidden')
    expect(html).not.toContain('data-studio-nav')
  })

  it('工作室：studio 可见并带上项目导航标记', () => {
    window.localStorage.setItem(WORK_MODE_STORAGE_KEY, 'dev')
    const html = renderMarkup(<ToastProvider><App /></ToastProvider>)
    expect(spaceHost(html, 'studio')).not.toContain('hidden')
    expect(spaceHost(html, 'studio')).toContain('data-studio-nav="true"')
    expect(spaceHost(html, 'solo')).toContain('hidden')
  })

  it('两个空间都挂载（切换不会丢掉滚动和草稿）', () => {
    const html = renderMarkup(<ToastProvider><App /></ToastProvider>)
    expect(html).toContain('data-testid="solo-space"')
    expect(html).toContain('class="kv-studio"')
  })
})

describe('App 模式切换持久化', () => {
  it('点工作室写入 dev，点日常写回 normal', () => {
    mount(
      <ToastProvider>
        <App />
      </ToastProvider>
    )
    expect(window.localStorage.getItem(WORK_MODE_STORAGE_KEY)).toBe('normal')

    clickSpace('studio')
    expect(window.localStorage.getItem(WORK_MODE_STORAGE_KEY)).toBe('dev')
    expect(document.querySelector('.kv-titlebar__mode[data-space="studio"]')?.getAttribute('aria-selected')).toBe('true')

    clickSpace('solo')
    expect(window.localStorage.getItem(WORK_MODE_STORAGE_KEY)).toBe('normal')
    expect(document.querySelector('.kv-titlebar__mode[data-space="solo"]')?.getAttribute('aria-selected')).toBe('true')
  })
})
