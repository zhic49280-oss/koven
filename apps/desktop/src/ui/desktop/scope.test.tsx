// @vitest-environment jsdom
/**
 * Scope rule: a block mounted alone brings its own `.kv-states-root`; a block
 * composed inside `DesktopStates` reuses the host root instead of nesting a
 * second styled box (the design's root paints its own background).
 */

import { act } from 'react'
import type { ReactElement } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, describe, expect, it } from 'vitest'
import { I18nProvider } from '@/i18n'
import { DesktopStates } from './DesktopStates'
import { KanbanBoard } from './KanbanBoard'
import type { BoardCard } from './KanbanBoard'

const CARDS: readonly BoardCard[] = [
  {
    id: 'k-001',
    code: 'K-001',
    role: 'Architect',
    title: 'Scope fixture card',
    column: 'doing',
    hasEvidence: false
  }
]

let root: Root | null = null
let container: HTMLDivElement | null = null

function mount(node: ReactElement): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(<I18nProvider initialLocale="zh-CN">{node}</I18nProvider>)
  })
}

function byTestId(id: string): HTMLElement {
  const element = document.querySelector<HTMLElement>(`[data-testid="${id}"]`)
  if (element === null) {
    throw new Error(`missing ${id}`)
  }
  return element
}

afterEach(() => {
  act(() => root?.unmount())
  container?.remove()
  root = null
  container = null
})

describe('states scope', () => {
  it('wraps a standalone board in .kv-states-root', () => {
    mount(<KanbanBoard cards={CARDS} />)
    expect(byTestId('kanban-board').closest('.kv-states-root')).not.toBeNull()
  })

  it('does not nest a second root around blocks composed by DesktopStates', () => {
    mount(<DesktopStates cards={CARDS} />)
    const boardRoot = byTestId('kanban-board').closest('.kv-states-root')
    expect(boardRoot?.getAttribute('data-testid')).toBe('desktop-states')
    expect(document.querySelectorAll('[data-testid="desktop-states"]').length).toBe(1)
  })
})
