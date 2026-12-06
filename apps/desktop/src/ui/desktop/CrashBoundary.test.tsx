// @vitest-environment jsdom
/**
 * Crash fallback (§23): the boundary catches a render error, reports it through
 * the existing local crash log, and offers reload + export that never pretend.
 */

import type { JSX } from 'react'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { CrashBoundary, CrashScreen } from './CrashBoundary'
import type { CrashLogEntry } from '../../../shared/crashLog'

let root: Root | null = null
let container: HTMLDivElement | null = null
let consoleError: ReturnType<typeof vi.spyOn>

const ENTRY: CrashLogEntry = {
  timestamp: '2026-12-06T10:12:41.000Z',
  kind: 'react-error',
  message: 'boom in render',
  stack: 'Error: boom in render',
  source: '',
  line: null,
  column: null
}

function setActEnvironment(): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
}

function mount(node: JSX.Element): void {
  setActEnvironment()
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

function click(element: HTMLElement): void {
  act(() => {
    element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
}

function Broken(): JSX.Element {
  throw new Error('boom in render')
}

interface Bridge {
  writeCrashLog: ReturnType<typeof vi.fn>
  saveFile: ReturnType<typeof vi.fn>
}

function installBridge(): Bridge {
  const bridge: Bridge = {
    writeCrashLog: vi.fn(async () => true),
    saveFile: vi.fn(async () => ({ saved: true, path: 'C:/tmp/koven-renderer-crash.log' }))
  }
  Object.defineProperty(window, 'ds', { value: bridge, configurable: true, writable: true })
  return bridge
}

function removeBridge(): void {
  Object.defineProperty(window, 'ds', { value: undefined, configurable: true, writable: true })
}

beforeEach(() => {
  consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined)
})

afterEach(() => {
  act(() => root?.unmount())
  container?.remove()
  root = null
  container = null
  consoleError.mockRestore()
  removeBridge()
})

describe('CrashBoundary', () => {
  it('catches a render error and shows the crash card instead of a blank screen', () => {
    const bridge = installBridge()
    mount(
      <CrashBoundary>
        <Broken />
      </CrashBoundary>
    )
    expect(byTestId('crash-screen')).not.toBeNull()
    expect(byTestId('crash-code').textContent).toMatch(/RENDERER_RENDER_ERROR/)
    expect(bridge.writeCrashLog).toHaveBeenCalledTimes(1)
    const entry = bridge.writeCrashLog.mock.calls[0][0] as CrashLogEntry
    expect(entry.kind).toBe('react-error')
    expect(entry.message).toContain('boom in render')
  })

  it('reloads through the host callback', () => {
    installBridge()
    const onReload = vi.fn()
    mount(
      <CrashBoundary onReload={onReload}>
        <Broken />
      </CrashBoundary>
    )
    click(byTestId('crash-reload'))
    expect(onReload).toHaveBeenCalledTimes(1)
  })

  it('exports captured entries through the existing saveFile bridge', async () => {
    mount(<CrashScreen code="RENDERER_RENDER_ERROR · 10:12:41" entries={[ENTRY]} />)
    const bridge = installBridge()
    await act(async () => {
      byTestId('crash-export').dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(bridge.saveFile).toHaveBeenCalledTimes(1)
    const input = bridge.saveFile.mock.calls[0][0] as { defaultName: string; data: Uint8Array }
    const text = new TextDecoder().decode(input.data)
    expect(text).toContain('react-error')
    expect(text).toContain('boom in render')
    expect(byTestId('crash-status').textContent).toContain('已导出到')
  })

  it('says there is no export channel when the bridge is absent', async () => {
    removeBridge()
    mount(<CrashScreen code="RENDERER_RENDER_ERROR · 10:12:41" entries={[ENTRY]} />)
    await act(async () => {
      byTestId('crash-export').dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await Promise.resolve()
    })
    expect(byTestId('crash-status').textContent).toContain('没有导出通道')
  })
})
