// @vitest-environment jsdom
/**
 * Reduce motion (§24): the switch and the system preference both work, the
 * effective state lands on the root class immediately, and the choice persists.
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { motionStore } from '../settings/motion'
import { MotionPreferences } from './MotionPreferences'

interface MediaHarness {
  fire: (matches: boolean) => void
}

let root: Root | null = null
let container: HTMLDivElement | null = null
let media: MediaHarness

function installMatchMedia(initial: boolean): MediaHarness {
  const listeners = new Set<(event: { matches: boolean }) => void>()
  const query = {
    matches: initial,
    media: '(prefers-reduced-motion: reduce)',
    addEventListener: (_type: string, listener: (event: { matches: boolean }) => void) => {
      listeners.add(listener)
    },
    removeEventListener: (_type: string, listener: (event: { matches: boolean }) => void) => {
      listeners.delete(listener)
    }
  }
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: vi.fn(() => query)
  })
  return {
    fire: (matches: boolean) => {
      query.matches = matches
      for (const listener of listeners) {
        listener({ matches })
      }
    }
  }
}

function mount(): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <MotionPreferences />
      </I18nProvider>
    )
  })
}

function switchEl(): HTMLElement {
  const element = document.querySelector<HTMLElement>('[data-testid="motion-switch"]')
  if (element === null) {
    throw new Error('missing switch')
  }
  return element
}

function sourceText(): string {
  return document.querySelector<HTMLElement>('[data-testid="motion-source"]')?.textContent ?? ''
}

function toggle(): void {
  act(() => {
    switchEl().dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
}

afterEach(() => {
  act(() => root?.unmount())
  container?.remove()
  root = null
  container = null
  window.localStorage.clear()
})

beforeEach(() => {
  window.localStorage.clear()
  motionStore.set('system')
  media = installMatchMedia(false)
})

describe('MotionPreferences', () => {
  it('follows the system preference when nothing is stored', () => {
    media = installMatchMedia(true)
    mount()
    expect(switchEl().getAttribute('aria-checked')).toBe('true')
    expect(document.querySelector('[data-testid="motion-root"]')?.className).toContain('reduce-motion')
    expect(sourceText()).toContain('跟随系统 · 已开启')
  })

  it('turning the switch on overrides the system and persists', () => {
    mount()
    expect(switchEl().getAttribute('aria-checked')).toBe('false')
    toggle()
    expect(switchEl().getAttribute('aria-checked')).toBe('true')
    expect(document.querySelector('[data-testid="motion-root"]')?.className).toContain('reduce-motion')
    expect(window.localStorage.getItem('koven-motion')).toBe('reduce')
    expect(sourceText()).toContain('手动开启 · 覆盖系统')
  })

  it('turning it off overrides a system that asks for reduce', () => {
    media = installMatchMedia(true)
    mount()
    expect(switchEl().getAttribute('aria-checked')).toBe('true')
    toggle()
    expect(switchEl().getAttribute('aria-checked')).toBe('false')
    expect(document.querySelector('[data-testid="motion-root"]')?.className).not.toContain('reduce-motion')
    expect(window.localStorage.getItem('koven-motion')).toBe('full')
    expect(sourceText()).toContain('手动关闭 · 覆盖系统')
  })

  it('reacts to a live system change while following the system', () => {
    mount()
    expect(switchEl().getAttribute('aria-checked')).toBe('false')
    act(() => {
      media.fire(true)
    })
    expect(switchEl().getAttribute('aria-checked')).toBe('true')
    expect(sourceText()).toContain('跟随系统 · 已开启')
    act(() => {
      media.fire(false)
    })
    expect(switchEl().getAttribute('aria-checked')).toBe('false')
  })
})
