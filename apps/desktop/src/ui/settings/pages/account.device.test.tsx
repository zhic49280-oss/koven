// @vitest-environment jsdom
/**
 * 设置 › 连接与授权 — the subscription row really opens the device-code flow.
 *
 * Clicking 登录 (after the row's risk ack) mounts `AuthDeviceCodeBoundary`, which
 * calls `POST /oauth/{provider}/start` itself and shows the real code; the old
 * inline poll loop is gone, so a second poller cannot diverge from the card.
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { startOauth } from '@/api/settings'
import type { ProviderCatalogEntry } from '@/api/settings'
import AccountPage from './account'

const CATALOG: ProviderCatalogEntry[] = [
  {
    id: 'claude',
    label: 'Claude',
    logo_id: 'claude',
    auth_kind: 'oauth',
    surface: 'subscription_login',
    oauth_provider: 'claude',
    cli_source: '',
    preset_id: '',
    supported: true,
    how_to: '在浏览器里登录',
  },
]

vi.mock('@/api/settings', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/settings')>()
  return {
    ...actual,
    fetchProviderCatalog: vi.fn(async () => CATALOG),
    fetchSecrets: vi.fn(async () => []),
    fetchProviders: vi.fn(async () => []),
    fetchCliSources: vi.fn(async () => ({ sources: [], checked_at: 0 })),
    fetchOauthProviders: vi.fn(async () => [
      {
        provider: 'claude',
        label: 'Claude',
        flow: 'device',
        supported: true,
        reason: '',
        risk_note: '订阅额度可能被官方限制',
      },
    ]),
    fetchOauthStatus: vi.fn(async () => ({ state: 'pending' })),
    startOauth: vi.fn(async () => ({
      state: 'pending',
      user_code: 'ABCD-1234',
      verification_uri: 'https://example.test/device',
      interval: 5,
      expires_in: 600,
    })),
  }
})

const startMock = vi.mocked(startOauth)

let root: Root | null = null
let container: HTMLDivElement | null = null

async function mount(): Promise<void> {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <AccountPage />
      </I18nProvider>
    )
    await Promise.resolve()
    await Promise.resolve()
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
}

async function click(element: Element | null): Promise<void> {
  if (element === null) {
    throw new Error('missing element')
  }
  await act(async () => {
    ;(element as HTMLElement).click()
    await Promise.resolve()
    await Promise.resolve()
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
}

beforeEach(() => {
  startMock.mockClear()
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

describe('settings · device code', () => {
  it('行内确认后点击登录：挂载设备码卡片并真的 start/status', async () => {
    await mount()

    const row = document.querySelector('[data-conn="claude"]')
    expect(row).not.toBeNull()

    // The row's own risk ack is the gate; the boundary then owns the flow.
    const ack = row?.querySelector('input[type="checkbox"]')
    await act(async () => {
      ;(ack as HTMLInputElement).click()
      await Promise.resolve()
    })

    // Buttons in `.conn-right`: [登录][断开]. The login button is wired once ack.
    const loginButton = row?.querySelectorAll('.conn-right button')[0]
    expect(loginButton).toBeDefined()
    await click(loginButton ?? null)

    expect(startMock).toHaveBeenCalledWith('claude', true)
    const card = document.querySelector('[data-testid="device-code-claude"]')
    expect(card).not.toBeNull()
    expect(card?.textContent).toContain('ABCD-1234')
    expect(card?.querySelector('[data-testid="auth-pending"]')).not.toBeNull()
  })
})
