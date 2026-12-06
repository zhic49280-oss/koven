// @vitest-environment jsdom
/**
 * 设置 › 通用与外观 › 减少动效 — wired to the real `koven-motion` key.
 *
 * The control is the desktop `MotionPreferences` widget, so this test also
 * proves it writes the same preference the workspace/settings CSS reads:
 * one click persists `reduce`, the next persists `full`, and the block's own
 * `data-reduce` follows without a reload.
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import GeneralPage from './general'

vi.mock('@/api/settings', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/settings')>()
  return {
    ...actual,
    fetchSystemPaths: vi.fn(async () => ({
      home: 'C:/Users/test/Koven',
      config_dir: '',
      skills_dir: '',
      logs_dir: '',
      db_dir: '',
      seeded: [],
    })),
  }
})

let root: Root | null = null
let container: HTMLDivElement | null = null

async function mount(): Promise<void> {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <GeneralPage />
      </I18nProvider>
    )
    await Promise.resolve()
  })
}

async function click(selector: string): Promise<void> {
  const element = document.querySelector(selector)
  if (element === null) {
    throw new Error(`missing ${selector}`)
  }
  await act(async () => {
    ;(element as HTMLElement).click()
    await Promise.resolve()
  })
}

beforeEach(() => {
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

describe('settings · reduced motion', () => {
  it('开关写入 koven-motion 并在下一次点击翻转', async () => {
    await mount()

    const rootEl = document.querySelector('[data-testid="motion-root"]')
    expect(rootEl).not.toBeNull()

    await click('[data-testid="motion-switch"]')
    expect(window.localStorage.getItem('koven-motion')).toBe('reduce')
    expect(document.querySelector('[data-testid="motion-root"]')?.getAttribute('data-reduce')).toBe(
      'true'
    )
    expect(document.querySelector('[data-testid="motion-switch"]')?.getAttribute('aria-checked')).toBe(
      'true'
    )

    await click('[data-testid="motion-switch"]')
    expect(window.localStorage.getItem('koven-motion')).toBe('full')
    expect(document.querySelector('[data-testid="motion-root"]')?.getAttribute('data-reduce')).toBe(
      'false'
    )
  })
})
