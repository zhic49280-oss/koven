// @vitest-environment jsdom
/**
 * Toast queue: three visible at most, undo action, manual close, auto dismiss
 * and the polite live region (koven-states.html §01 / §08).
 */

import { act } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ToastProvider, resolveToastDuration, useToast, TOAST_MAX_VISIBLE } from './Toast'
import type { ToastApi } from './Toast'
import { buttonByText, click, mount } from './testHarness'
import type { Mounted } from './testHarness'

let view: Mounted | null = null
let api: ToastApi | null = null

function Grab(): null {
  api = useToast()
  return null
}

function renderProvider(): void {
  api = null
  view = mount(
    <ToastProvider>
      <Grab />
    </ToastProvider>
  )
}

function push(options: Parameters<ToastApi['push']>[0]): void {
  if (!api) {
    throw new Error('toast api not mounted')
  }
  act(() => {
    api?.push(options)
  })
}

function toasts(): NodeListOf<HTMLElement> {
  return document.querySelectorAll<HTMLElement>('[data-testid="toast"]')
}

afterEach(() => {
  view?.unmount()
  view = null
  api = null
  vi.useRealTimers()
})

describe('ToastProvider', () => {
  it('keeps at most three toasts and drops the oldest', () => {
    renderProvider()
    push({ title: 'first', tone: 'info' })
    push({ title: 'second', tone: 'info' })
    push({ title: 'third', tone: 'info' })
    push({ title: 'fourth', tone: 'info' })

    expect(TOAST_MAX_VISIBLE).toBe(3)
    const visible = Array.from(toasts()).map((toast) => toast.textContent)
    expect(visible).toHaveLength(3)
    expect(visible[0]).toContain('second')
    expect(visible[1]).toContain('third')
    expect(visible[2]).toContain('fourth')
    expect(visible.join(' ')).not.toContain('first')
  })

  it('runs the undo action and removes the toast', () => {
    renderProvider()
    const onUndo = vi.fn()
    push({
      title: 'Merged into main',
      tone: 'success',
      action: { label: 'Undo', onClick: onUndo },
    })

    expect(toasts()).toHaveLength(1)
    click(buttonByText(document.body, 'Undo'))

    expect(onUndo).toHaveBeenCalledTimes(1)
    expect(toasts()).toHaveLength(0)
  })

  it('can be dismissed manually', () => {
    renderProvider()
    push({ title: 'Saved', tone: 'success' })
    const close = document.querySelector('[aria-label="Dismiss notification"]')
    expect(close).not.toBeNull()
    click(close)
    expect(toasts()).toHaveLength(0)
  })

  it('auto-dismisses after the lifetime and exposes a polite live region', () => {
    vi.useFakeTimers()
    renderProvider()
    push({ title: 'Indexed 42 files', tone: 'progress', durationMs: 1200 })

    const stack = document.querySelector('[data-testid="toast-stack"]') as HTMLElement
    expect(stack.getAttribute('aria-live')).toBe('polite')
    expect(toasts()).toHaveLength(1)

    act(() => {
      vi.advanceTimersByTime(1200)
    })
    expect(toasts()).toHaveLength(0)
  })
})

describe('resolveToastDuration', () => {
  it('defaults to 6s, 10s with an action and 8s for progress', () => {
    expect(resolveToastDuration({ title: 'ok', tone: 'success' })).toBe(6000)
    expect(
      resolveToastDuration({ title: 'undo', tone: 'info', action: { label: 'Undo', onClick: () => {} } })
    ).toBe(10000)
    expect(resolveToastDuration({ title: 'run', tone: 'progress' })).toBe(8000)
    expect(resolveToastDuration({ title: 'run', tone: 'progress', durationMs: 0 })).toBe(0)
  })
})
