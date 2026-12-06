// @vitest-environment jsdom
/**
 * Bulk sessions in the session nav — the S8 §18 rules that must hold when the
 * widget is hosted by the real workspace instead of its demo card:
 *
 * 1. the action buttons are disabled until something is selected;
 * 2. requests are strictly sequential (one DELETE at a time, in click order);
 * 3. a failed row stays in the list and is reported, never dropped.
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import BulkSessionsBoundary from './BulkSessionsBoundary'
import type { BulkActionFn, BulkSessionItem } from './BulkSessionsBoundary'

const ITEMS: BulkSessionItem[] = [
  { id: 'a', title: '会话 A', meta: 's-a' },
  { id: 'b', title: '会话 B', meta: 's-b' },
  { id: 'c', title: '会话 C', meta: 's-c', running: true },
]

let root: Root | null = null
let container: HTMLDivElement | null = null

function mount(deleteOne: BulkActionFn): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <BulkSessionsBoundary variant="nav" initialSelecting items={ITEMS} deleteOne={deleteOne} />
      </I18nProvider>
    )
  })
}

async function flush(): Promise<void> {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
    await new Promise((resolve) => setTimeout(resolve, 0))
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

function button(selector: string): HTMLButtonElement {
  const element = document.querySelector(selector)
  if (element === null) {
    throw new Error(`missing ${selector}`)
  }
  return element as HTMLButtonElement
}

beforeEach(() => {
  document.body.innerHTML = ''
})

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  root = null
  container?.remove()
  container = null
  document.body.innerHTML = ''
})

describe('bulk sessions in the nav', () => {
  it('没有选中时批量按钮禁用；运行中的会话不可选', async () => {
    const deleteOne = vi.fn(async () => undefined)
    mount(deleteOne)
    await flush()

    expect(button('[data-testid="bulk-delete"]').disabled).toBe(true)
    expect(button('[data-testid="bulk-archive"]').disabled).toBe(true)

    // A running session is visible but not selectable.
    click('[data-testid="bulk-row-c"]')
    expect(button('[data-testid="bulk-delete"]').disabled).toBe(true)

    click('[data-testid="bulk-row-a"]')
    expect(button('[data-testid="bulk-delete"]').disabled).toBe(false)
    expect(button('[data-testid="bulk-archive"]').disabled).toBe(false)
  })

  it('逐条串行：第一条请求没回来之前不会发第二条', async () => {
    const calls: string[] = []
    const releases: Array<() => void> = []
    const deleteOne = vi.fn(
      (id: string) =>
        new Promise<void>((resolve) => {
          calls.push(id)
          releases.push(resolve)
        })
    )
    mount(deleteOne)
    await flush()

    click('[data-testid="bulk-row-a"]')
    click('[data-testid="bulk-row-b"]')
    click('[data-testid="bulk-delete"]')
    await flush()

    expect(calls).toEqual(['a'])
    expect(document.querySelector('[data-testid="bulk-working"]')).not.toBeNull()

    await act(async () => {
      releases[0]?.()
      await Promise.resolve()
    })
    await flush()
    expect(calls).toEqual(['a', 'b'])

    await act(async () => {
      releases[1]?.()
      await Promise.resolve()
    })
    await flush()

    expect(document.querySelector('[data-testid="bulk-row-a"]')).toBeNull()
    expect(document.querySelector('[data-testid="bulk-row-b"]')).toBeNull()
  })

  it('失败的行留在原地并报出原因，成功的行才消失', async () => {
    const deleteOne = vi.fn(async (id: string) => {
      if (id === 'b') {
        throw new Error('server busy')
      }
    })
    mount(deleteOne)
    await flush()

    click('[data-testid="bulk-row-a"]')
    click('[data-testid="bulk-row-b"]')
    click('[data-testid="bulk-delete"]')
    await flush()

    expect(document.querySelector('[data-testid="bulk-row-a"]')).toBeNull()
    expect(document.querySelector('[data-testid="bulk-row-b"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="bulk-error"]')?.textContent).toContain('server busy')
    // The failed row stays selected so retrying it is one click away.
    expect(button('[data-testid="bulk-row-b"]').getAttribute('aria-pressed')).toBe('true')
  })
})
