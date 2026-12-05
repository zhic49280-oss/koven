/**
 * Test-only DOM harness for the shared primitives.
 *
 * The repo intentionally has no @testing-library dependency, so these helpers
 * mount into jsdom with `createRoot` + React `act` and expose the three
 * interactions the overlay tests need (key, mouse, typing).
 * This module is NOT re-exported from `./index.ts`.
 */

import { act } from 'react'
import type { ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { I18nProvider } from '@/i18n'
import type { Locale } from '@/i18n/types'

export interface Mounted {
  container: HTMLDivElement
  rerender: (node: ReactNode) => void
  unmount: () => void
}

export function mount(node: ReactNode, locale: Locale = 'en-US'): Mounted {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root: Root = createRoot(container)

  act(() => {
    root.render(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
  })

  return {
    container,
    rerender: (next: ReactNode): void => {
      act(() => {
        root.render(<I18nProvider initialLocale={locale}>{next}</I18nProvider>)
      })
    },
    unmount: (): void => {
      act(() => {
        root.unmount()
      })
      container.remove()
      document.body.innerHTML = ''
    },
  }
}

export function keyDown(target: EventTarget, key: string, init: KeyboardEventInit = {}): void {
  act(() => {
    target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init }))
  })
}

export function mouseDown(target: EventTarget): void {
  act(() => {
    target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }))
  })
}

export function click(target: Element | null): void {
  if (!target) {
    throw new Error('click(): target not found')
  }
  act(() => {
    ;(target as HTMLElement).click()
  })
}

/** Type into a controlled React input (native setter + input event). */
export function typeInto(input: HTMLInputElement | null, value: string): void {
  if (!input) {
    throw new Error('typeInto(): input not found')
  }
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
  act(() => {
    setter?.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

/** Find a button by its visible text. */
export function buttonByText(root: ParentNode, text: string): HTMLButtonElement | null {
  const buttons = Array.from(root.querySelectorAll('button'))
  return buttons.find((button) => (button.textContent ?? '').trim() === text) ?? null
}
