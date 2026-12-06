// @vitest-environment jsdom
/**
 * Board drag (§21): the three answers a drag must give, plus the honesty rule —
 * without a status-change call the card snaps back and the legend says so.
 */

import { act } from 'react'
import { useState } from 'react'
import type { JSX } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { KanbanBoard, ROLLBACK_MS } from './KanbanBoard'
import type { BoardCard } from './KanbanBoard'

const CARDS: readonly BoardCard[] = [
  {
    id: 'k-409',
    code: 'K-409',
    role: 'Backend',
    title: 'Unique index migration',
    column: 'doing',
    hasEvidence: false
  },
  {
    id: 'k-407',
    code: 'K-407',
    role: 'Frontend',
    title: 'Empty startup guide',
    column: 'review',
    hasEvidence: false
  },
  {
    id: 'k-403',
    code: 'K-403',
    role: 'Architect',
    title: 'Index field decision',
    column: 'done',
    hasEvidence: true
  }
]

let root: Root | null = null
let container: HTMLDivElement | null = null

function setActEnvironment(): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
}

function mount(props: { onMoveCard?: Parameters<typeof KanbanBoard>[0]['onMoveCard'] } = {}): void {
  setActEnvironment()
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <KanbanBoard cards={CARDS} onMoveCard={props.onMoveCard} />
      </I18nProvider>
    )
  })
}

function byTestId(id: string): HTMLElement {
  const element = document.querySelector<HTMLElement>(`[data-testid="${id}"]`)
  if (element === null) {
    throw new Error(`missing ${id}`)
  }
  return element
}

function fireDrag(element: Element, type: string): void {
  const dataTransfer = { dropEffect: 'move', effectAllowed: 'none', setData: () => undefined }
  const event = new Event(type, { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'dataTransfer', { value: dataTransfer })
  act(() => {
    element.dispatchEvent(event)
  })
}

function columnOf(cardId: string): string | null {
  const card = byTestId(`board-card-${cardId}`)
  return card.closest('.mb-col')?.getAttribute('data-col') ?? null
}

function flushTimers(): void {
  act(() => {
    vi.advanceTimersByTime(ROLLBACK_MS + 10)
  })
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

describe('KanbanBoard', () => {
  it('renders the three design columns with live counts', () => {
    mount()
    expect(byTestId('board-count-doing').textContent).toBe('1')
    expect(byTestId('board-count-review').textContent).toBe('1')
    expect(byTestId('board-count-done').textContent).toBe('1')
    expect(columnOf('k-409')).toBe('doing')
  })

  it('refuses "done" while the card has no acceptance evidence and says what is missing', () => {
    mount()
    fireDrag(byTestId('board-card-k-409'), 'dragstart')
    expect(byTestId('board-card-k-409').className).toContain('is-drag')
    fireDrag(byTestId('board-column-done'), 'dragover')
    expect(byTestId('board-column-done').className).toContain('drop-no')
    fireDrag(byTestId('board-column-done'), 'drop')
    flushTimers()
    expect(columnOf('k-409')).toBe('doing')
    expect(byTestId('board-status').textContent).toContain('验收证据')
    expect(byTestId('board-count-done').textContent).toBe('1')
  })

  it('shows the allowed drop target before release', () => {
    mount()
    fireDrag(byTestId('board-card-k-409'), 'dragstart')
    fireDrag(byTestId('board-column-review'), 'dragover')
    expect(byTestId('board-column-review').className).toContain('drop-ok')
    expect(byTestId('board-count-review').textContent).toBe('1')
    fireDrag(byTestId('board-column-review'), 'dragend')
  })

  it('optimistically moves, then rolls back and says the status change is not wired', () => {
    mount()
    fireDrag(byTestId('board-card-k-409'), 'dragstart')
    fireDrag(byTestId('board-column-review'), 'drop')
    // Optimistic placement is visible first…
    expect(columnOf('k-409')).toBe('review')
    expect(byTestId('kanban-board').getAttribute('data-wired')).toBe('false')
    flushTimers()
    // …then the card goes back and the legend explains why.
    expect(columnOf('k-409')).toBe('doing')
    expect(byTestId('board-status').textContent).toContain('还没接线')
    expect(byTestId('board-status').getAttribute('data-notice')).toBe('warn')
  })

  it('keeps the move only when the real status call succeeds', async () => {
    const onMoveCard = vi.fn(async () => true)
    mount({ onMoveCard })
    fireDrag(byTestId('board-card-k-409'), 'dragstart')
    fireDrag(byTestId('board-column-review'), 'drop')
    await act(async () => {
      await Promise.resolve()
    })
    expect(onMoveCard).toHaveBeenCalledWith({ cardId: 'k-409', from: 'doing', to: 'review' })
    expect(columnOf('k-409')).toBe('review')
    expect(byTestId('board-status').textContent).toContain('已移到')
    expect(byTestId('kanban-board').getAttribute('data-wired')).toBe('true')
  })

  it('rolls back when the real status call reports failure', async () => {
    const onMoveCard = vi.fn(async () => false)
    mount({ onMoveCard })
    fireDrag(byTestId('board-card-k-403'), 'dragstart')
    fireDrag(byTestId('board-column-review'), 'drop')
    await act(async () => {
      await Promise.resolve()
    })
    expect(columnOf('k-403')).toBe('done')
    expect(byTestId('board-status').textContent).toContain('没有写进去')
  })

  it('keeps an optimistic move when the host rebuilds its card array', () => {
    setActEnvironment()
    function Host(): JSX.Element {
      const [bumps, setBumps] = useState(0)
      return (
        <>
          <button type="button" data-testid="bump" onClick={() => setBumps((n) => n + 1)}>
            {bumps}
          </button>
          <KanbanBoard cards={CARDS.map((card) => ({ ...card }))} />
        </>
      )
    }
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => {
      root?.render(
        <I18nProvider initialLocale="zh-CN">
          <Host />
        </I18nProvider>
      )
    })
    fireDrag(byTestId('board-card-k-409'), 'dragstart')
    fireDrag(byTestId('board-column-review'), 'drop')
    expect(columnOf('k-409')).toBe('review')
    act(() => {
      byTestId('bump').dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(columnOf('k-409')).toBe('review')
    flushTimers()
    expect(columnOf('k-409')).toBe('doing')
  })
})
