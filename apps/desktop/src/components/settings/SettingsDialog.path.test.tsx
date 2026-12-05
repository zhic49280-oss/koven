// @vitest-environment jsdom
/**
 * Settings nav footer: the data directory must be the real one.
 *
 * The shell used to print the bundled `%LOCALAPPDATA%\Koven\` even when the
 * engine ran with a different home (dev runs use `.tmp/dev-home`), so the footer
 * now reads `GET /system/paths` once per open and only falls back to the
 * bundled copy when that request fails.
 */

import { act } from 'react'
import type { ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { zhCN } from '@/i18n/locales/zh-CN'
import { settingsStore } from '@/stores/settingsStore'
import SettingsDialog from './SettingsDialog'

const mocks = vi.hoisted(() => ({ fetchSystemPaths: vi.fn() }))

vi.mock('./settingsApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./settingsApi')>()
  return { ...actual, fetchSystemPaths: mocks.fetchSystemPaths }
})

const REAL_HOME = 'E:\\vscode\\koven-agent\\.tmp\\dev-home'

let root: Root | null = null
let container: HTMLDivElement | null = null

function mount(node: ReactNode): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(<I18nProvider initialLocale="zh-CN">{node}</I18nProvider>)
  })
}

/** Let the mocked fetch resolution reach the component. */
async function flush(): Promise<void> {
  for (let index = 0; index < 4; index += 1) {
    await act(async () => {
      await Promise.resolve()
    })
  }
}

function footerPath(): Element | null {
  return document.querySelector('.kv-nav__path')
}

beforeEach(() => {
  workspaceReset()
  mocks.fetchSystemPaths.mockReset()
})

function workspaceReset(): void {
  settingsStore.close()
  document.body.innerHTML = ''
}

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  root = null
  container?.remove()
  container = null
  document.body.innerHTML = ''
  settingsStore.close()
})

describe('设置页左导航页脚', () => {
  it('显示 /system/paths 返回的真实家目录，而不是打包的占位文案', async () => {
    mocks.fetchSystemPaths.mockResolvedValue({
      home: REAL_HOME,
      config_dir: '',
      skills_dir: '',
      logs_dir: '',
      db_dir: '',
      seeded: [],
    })
    settingsStore.open('about')
    mount(<SettingsDialog />)
    await flush()

    expect(mocks.fetchSystemPaths).toHaveBeenCalledTimes(1)
    expect(footerPath()?.textContent).toBe(REAL_HOME)
    expect(footerPath()?.getAttribute('title')).toBe(REAL_HOME)
    // The bundled `%LOCALAPPDATA%` copy is not what the user sees.
    expect(document.body.textContent).not.toContain(zhCN['settings.storagePath'])
  })

  it('取路径失败时保留原文案，不留空白页脚', async () => {
    mocks.fetchSystemPaths.mockRejectedValue(new Error('offline'))
    settingsStore.open('about')
    mount(<SettingsDialog />)
    await flush()

    expect(footerPath()?.textContent).toBe(zhCN['settings.storagePath'])
  })
})
