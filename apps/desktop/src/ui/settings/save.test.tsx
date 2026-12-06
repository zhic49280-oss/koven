/** @vitest-environment jsdom */
/**
 * One real save action, end to end inside the new tree: clicking a wired control
 * issues exactly one `PUT /system/config` with the design's value, and a rejected
 * write keeps the file value and surfaces the backend message.
 */

import { afterEach, describe, expect, it, vi } from 'vitest'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { I18nProvider } from '@/i18n'
import { commitSetting } from './useConfig'
import { saveStatus } from './saveStatus'

const putSystemConfig = vi.fn()
const fetchSystemConfig = vi.fn()

vi.mock('@/ui/settingsApi', () => ({
  fetchSystemConfig: () => fetchSystemConfig(),
  putSystemConfig: (key: string, value: unknown) => putSystemConfig(key, value),
  fetchSystemPaths: async () => ({
    home: 'C:/Users/test/.koven',
    config_dir: '',
    skills_dir: '',
    logs_dir: '',
    db_dir: '',
    seeded: [],
  }),
  openSystemDir: async () => undefined,
  fetchDiagnosticsArchive: async () => ({ bytes: new Uint8Array(), filename: 'd.zip' }),
}))

afterEach(() => {
  saveStatus.reset()
  vi.clearAllMocks()
})

describe('commitSetting', () => {
  it('writes exactly one key per change', async () => {
    const put = vi.fn().mockResolvedValue({ ok: true })
    const result = await commitSetting('streaming.enabled', true, { put })
    expect(result.ok).toBe(true)
    expect(put).toHaveBeenCalledTimes(1)
    expect(put).toHaveBeenCalledWith('streaming.enabled', true)
    expect(saveStatus.getSnapshot()).toBe(0)
  })

  it('surfaces the backend message and leaves the counter clean', async () => {
    const put = vi.fn().mockRejectedValue(new Error('值不合法'))
    const result = await commitSetting('gateway.port', 70000, { put })
    expect(result).toEqual({ ok: false, message: '值不合法' })
    expect(saveStatus.getSnapshot()).toBe(0)
  })
})

describe('a wired row really saves', () => {
  it('clicking 逐字 sends streaming.enabled=true once', async () => {
    const { default: ChatPage } = await import('./pages/chat')
    fetchSystemConfig.mockResolvedValue({
      config_file: 'C:/Users/test/.koven/config.yaml',
      exists: true,
      values: { 'streaming.enabled': false },
      writable_keys: ['streaming.enabled'],
      limits: [],
    })
    putSystemConfig.mockResolvedValue({ ok: true, key: 'streaming.enabled', value: true })

    const container = document.createElement('div')
    document.body.appendChild(container)
    let root: Root | null = null
    await act(async () => {
      root = createRoot(container)
      root.render(
        <I18nProvider initialLocale="zh-CN">
          <ChatPage />
        </I18nProvider>
      )
    })
    // Let the config read resolve and re-render with the real value.
    await act(async () => {
      await Promise.resolve()
    })

    const charButton = Array.from(container.querySelectorAll('.seg button')).find(
      (button) => button.textContent === '逐字'
    )
    expect(charButton).toBeDefined()
    expect(charButton?.getAttribute('aria-pressed')).toBe('false')

    await act(async () => {
      charButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await Promise.resolve()
    })

    expect(putSystemConfig).toHaveBeenCalledTimes(1)
    expect(putSystemConfig).toHaveBeenCalledWith('streaming.enabled', true)

    await act(async () => {
      root?.unmount()
    })
    container.remove()
  })
})
