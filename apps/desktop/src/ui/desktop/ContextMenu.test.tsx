// @vitest-environment jsdom
/**
 * Context menu (§20): edge placement, keyboard roving, drill-in, close paths.
 *
 * The geometry is tested through `placeMenu` directly (deterministic, no layout
 * engine); the component behaviour is tested through real key/pointer events.
 */

import { useState } from 'react'
import type { JSX } from 'react'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { ContextMenu } from './ContextMenu'
import { nextMenuIndex, placeMenu } from './menuModel'
import type { MenuDefinition, MenuItem } from './menuModel'

const BOUNDS = { width: 400, height: 300 }

const MENU: MenuDefinition = {
  header: { key: 'desktop.ctx.session.head', vars: { name: 'C-03' } },
  items: [
    { kind: 'item', id: 'one', labelKey: 'desktop.ctx.session.open', wired: true },
    { kind: 'item', id: 'two', labelKey: 'desktop.ctx.session.rename', wired: false },
    { kind: 'separator' },
    { kind: 'item', id: 'three', labelKey: 'desktop.ctx.session.delete', danger: true, wired: false }
  ]
}

const SUBMENU: MenuDefinition = {
  header: { key: 'desktop.ctx.message.head', vars: { name: 'run 03' } },
  items: [
    { kind: 'item', id: 'parent', labelKey: 'desktop.ctx.session.fork', wired: false, submenu: MENU },
    { kind: 'item', id: 'after', labelKey: 'desktop.ctx.session.archive', wired: false }
  ]
}

let root: Root | null = null
let container: HTMLDivElement | null = null

function render(node: JSX.Element): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(<I18nProvider initialLocale="zh-CN">{node}</I18nProvider>)
  })
}

interface HarnessProps {
  menu: MenuDefinition
  initialOpen?: boolean
  onSelect: (item: MenuItem) => void
  onClose?: () => void
}

function Harness({ menu, initialOpen = false, onSelect, onClose }: HarnessProps): JSX.Element {
  const [open, setOpen] = useState(initialOpen)
  return (
    <>
      <button type="button" data-testid="row" onClick={() => setOpen(true)}>
        row
      </button>
      <ContextMenu
        open={open}
        x={10}
        y={20}
        menu={menu}
        bounds={BOUNDS}
        onClose={() => {
          setOpen(false)
          onClose?.()
        }}
        onSelect={onSelect}
      />
    </>
  )
}

function key(element: Element, value: string): void {
  act(() => {
    element.dispatchEvent(new KeyboardEvent('keydown', { key: value, bubbles: true }))
  })
}

function menuEl(): HTMLElement {
  const element = document.querySelector<HTMLElement>('[data-testid="context-menu"]')
  if (element === null) {
    throw new Error('menu not rendered')
  }
  return element
}

function activeId(): string | null {
  const active = document.activeElement
  return active instanceof HTMLElement ? active.getAttribute('data-menu-id') : null
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  act(() => root?.unmount())
  container?.remove()
  root = null
  container = null
  vi.useRealTimers()
})

describe('placeMenu', () => {
  it('keeps the menu at the pointer when it fits', () => {
    expect(placeMenu(10, 20, { width: 196, height: 120 }, BOUNDS)).toEqual({
      left: 10,
      top: 20,
      flippedX: false,
      flippedY: false
    })
  })

  it('mirrors at the right and bottom edges', () => {
    const placement = placeMenu(390, 290, { width: 196, height: 120 }, BOUNDS)
    expect(placement.flippedX).toBe(true)
    expect(placement.flippedY).toBe(true)
    expect(placement.left).toBe(390 - 196)
    expect(placement.top).toBe(290 - 120)
  })

  it('clamps instead of going off-screen when the window is smaller than the menu', () => {
    const placement = placeMenu(50, 40, { width: 500, height: 400 }, { width: 320, height: 240 })
    expect(placement.left).toBe(6)
    expect(placement.top).toBe(6)
  })
})

describe('nextMenuIndex', () => {
  it('wraps in both directions and resolves -1 to an edge', () => {
    expect(nextMenuIndex(-1, 3, 'ArrowDown')).toBe(0)
    expect(nextMenuIndex(-1, 3, 'ArrowUp')).toBe(2)
    expect(nextMenuIndex(2, 3, 'ArrowDown')).toBe(0)
    expect(nextMenuIndex(0, 3, 'ArrowUp')).toBe(2)
    expect(nextMenuIndex(1, 3, 'Home')).toBe(0)
    expect(nextMenuIndex(1, 3, 'End')).toBe(2)
    expect(nextMenuIndex(0, 0, 'ArrowDown')).toBe(-1)
  })
})

describe('ContextMenu', () => {
  it('focuses the first item and walks items with the arrow keys, skipping separators', () => {
    render(<Harness menu={MENU} initialOpen onSelect={vi.fn()} />)
    expect(activeId()).toBe('one')
    key(menuEl(), 'ArrowDown')
    expect(activeId()).toBe('two')
    key(menuEl(), 'ArrowDown')
    expect(activeId()).toBe('three')
    key(menuEl(), 'ArrowDown')
    expect(activeId()).toBe('one')
    key(menuEl(), 'ArrowUp')
    expect(activeId()).toBe('three')
    // Only the three real items are in the roving order.
    expect(menuEl().querySelectorAll('[role="menuitem"]')).toHaveLength(3)
  })

  it('runs the focused item on Enter and closes', () => {
    const onSelect = vi.fn<(item: MenuItem) => void>()
    const onClose = vi.fn()
    render(<Harness menu={MENU} initialOpen onSelect={onSelect} onClose={onClose} />)
    key(menuEl(), 'ArrowDown')
    key(menuEl(), 'Enter')
    expect(onSelect).toHaveBeenCalledTimes(1)
    expect(onSelect.mock.calls[0][0].id).toBe('two')
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(document.querySelector('[data-testid="context-menu"]')).toBeNull()
  })

  it('drills into the submenu with ArrowRight and steps back with Escape', () => {
    render(<Harness menu={SUBMENU} initialOpen onSelect={vi.fn()} />)
    expect(menuEl().dataset.depth).toBe('1')
    key(menuEl(), 'ArrowRight')
    expect(menuEl().dataset.depth).toBe('2')
    expect(menuEl().textContent).toContain('会话 · C-03')
    key(menuEl(), 'Escape')
    expect(menuEl().dataset.depth).toBe('1')
    key(menuEl(), 'Escape')
    expect(document.querySelector('[data-testid="context-menu"]')).toBeNull()
  })

  it('closes on Escape and gives focus back to the row', () => {
    const onClose = vi.fn()
    render(<Harness menu={MENU} onSelect={vi.fn()} onClose={onClose} />)
    const row = document.querySelector<HTMLButtonElement>('[data-testid="row"]')
    expect(row).not.toBeNull()
    act(() => row?.focus())
    act(() => {
      row?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(menuEl()).not.toBeNull()
    key(menuEl(), 'Escape')
    expect(onClose).toHaveBeenCalled()
    expect(document.activeElement).toBe(row)
  })

  it('closes when the pointer goes down outside the menu', () => {
    const onClose = vi.fn()
    render(<Harness menu={MENU} initialOpen onSelect={vi.fn()} onClose={onClose} />)
    act(() => {
      document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    })
    expect(onClose).toHaveBeenCalled()
    expect(document.querySelector('[data-testid="context-menu"]')).toBeNull()
  })

  it('closes when the window loses focus', () => {
    const onClose = vi.fn()
    render(<Harness menu={MENU} initialOpen onSelect={vi.fn()} onClose={onClose} />)
    act(() => {
      window.dispatchEvent(new Event('blur'))
    })
    expect(onClose).toHaveBeenCalled()
  })

  it('marks every action with data-wired so unwired labels are visible', () => {
    render(<Harness menu={MENU} initialOpen onSelect={vi.fn()} />)
    expect(menuEl().querySelector('[data-menu-id="one"]')?.getAttribute('data-wired')).toBe('true')
    expect(menuEl().querySelector('[data-menu-id="two"]')?.getAttribute('data-wired')).toBe('false')
  })
})
