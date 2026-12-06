// @vitest-environment jsdom
/**
 * Diff review (§22): renders only the lines it is given, gates accept on "all
 * read", and keeps accept/reject honest while no review endpoint exists.
 */

import { act } from 'react'
import { useState } from 'react'
import type { JSX } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { DiffReview } from './DiffReview'
import type { DiffFile } from './DiffReview'

const FILES: readonly DiffFile[] = [
  {
    path: 'src/db/session.ts',
    additions: 1,
    deletions: 1,
    lines: [
      { kind: 'hunk', oldNumber: null, newNumber: null, text: '@@ -22,3 +22,3 @@ export async function upsertSession' },
      { kind: 'context', oldNumber: 22, newNumber: 22, text: 'export async function upsertSession(row) {' },
      { kind: 'delete', oldNumber: 23, newNumber: null, text: "  await db.query('INSERT INTO sessions')" },
      { kind: 'add', oldNumber: null, newNumber: 23, text: '  await db.query(`INSERT INTO sessions …`)' }
    ]
  },
  {
    path: 'migrations/0021_unique.sql',
    additions: 1,
    deletions: 0,
    lines: [{ kind: 'add', oldNumber: null, newNumber: 1, text: 'CREATE UNIQUE INDEX …' }]
  }
]

let root: Root | null = null
let container: HTMLDivElement | null = null

function mount(files: readonly DiffFile[], props: { onAccept?: (path: string) => void } = {}): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <DiffReview files={files} onAccept={props.onAccept} />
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

function click(element: HTMLElement): void {
  act(() => {
    element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
}

function markBothRead(): void {
  click(document.querySelector<HTMLElement>('[data-file="src/db/session.ts"]') as HTMLElement)
  click(byTestId('diff-mark-read'))
  click(document.querySelector<HTMLElement>('[data-file="migrations/0021_unique.sql"]') as HTMLElement)
  click(byTestId('diff-mark-read'))
}

afterEach(() => {
  act(() => root?.unmount())
  container?.remove()
  root = null
  container = null
})

describe('DiffReview', () => {
  it('shows the empty state instead of inventing a diff', () => {
    mount([])
    expect(byTestId('diff-empty').textContent).toContain('没有可审阅的改动')
    expect(document.querySelector('[data-testid="diff-card"]')).toBeNull()
  })

  it('renders exactly the supplied lines with both line numbers', () => {
    mount(FILES)
    const text = byTestId('diff-card').textContent ?? ''
    expect(text).toContain("await db.query('INSERT INTO sessions')")
    expect(text).toContain('await db.query(`INSERT INTO sessions …`)')
    expect(text).toContain('src/db/session.ts')
    expect(document.querySelectorAll('.dl.a')).toHaveLength(1)
    expect(document.querySelectorAll('.dl.d')).toHaveLength(1)
  })

  it('keeps accept and reject unwired and says so instead of claiming success', () => {
    mount(FILES)
    expect(byTestId('diff-accept').getAttribute('data-wired')).toBe('false')
    expect(byTestId('diff-reject').getAttribute('data-wired')).toBe('false')
    markBothRead()
    expect((byTestId('diff-accept') as HTMLButtonElement).disabled).toBe(false)
    click(byTestId('diff-accept'))
    expect(byTestId('diff-status').textContent).toContain('还没接线')
  })

  it('gates accept until every file is marked read', () => {
    mount(FILES)
    expect((byTestId('diff-accept') as HTMLButtonElement).disabled).toBe(true)
    expect(byTestId('diff-status').textContent).toBe('')
    click(document.querySelector<HTMLElement>('[data-file="src/db/session.ts"]') as HTMLElement)
    click(byTestId('diff-mark-read'))
    expect((byTestId('diff-accept') as HTMLButtonElement).disabled).toBe(true)
    click(document.querySelector<HTMLElement>('[data-file="migrations/0021_unique.sql"]') as HTMLElement)
    click(byTestId('diff-mark-read'))
    expect((byTestId('diff-accept') as HTMLButtonElement).disabled).toBe(false)
  })

  it('reports a binary file instead of fake lines', () => {
    mount([{ path: 'assets/logo.png', additions: 0, deletions: 0, binary: true }])
    const text = byTestId('diff-card').textContent ?? ''
    expect(text).toContain('二进制文件')
    expect(document.querySelector('.dl.a')).toBeNull()
  })

  it('calls the real accept callback when one is supplied', () => {
    const onAccept = vi.fn<(path: string) => void>()
    mount(FILES, { onAccept })
    markBothRead()
    click(byTestId('diff-accept'))
    expect(onAccept).toHaveBeenCalledWith('migrations/0021_unique.sql')
    expect(byTestId('diff-accept').getAttribute('data-wired')).toBe('true')
  })

  it('keeps read marks when the host rebuilds its file array', () => {
    const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
    globals.IS_REACT_ACT_ENVIRONMENT = true
    function Host(): JSX.Element {
      const [bumps, setBumps] = useState(0)
      return (
        <>
          <button type="button" data-testid="bump" onClick={() => setBumps((n) => n + 1)}>
            {bumps}
          </button>
          <DiffReview files={FILES.map((file) => ({ ...file }))} />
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
    click(byTestId('diff-mark-read'))
    expect(byTestId('diff-mark-read').getAttribute('aria-pressed')).toBe('true')
    act(() => {
      byTestId('bump').dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(byTestId('diff-mark-read').getAttribute('aria-pressed')).toBe('true')
  })
})
