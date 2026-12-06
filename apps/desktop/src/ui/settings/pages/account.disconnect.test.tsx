// @vitest-environment jsdom
/**
 * 设置 › 连接与授权 — the design's disconnect confirmation (`#connDialog`).
 *
 * Disconnecting a CLI / OAuth credential has no endpoint in this build, so the
 * dialog really opens (title names the source, three risk paragraphs, cancel is
 * operable) while the confirm button stays `data-wired="false"` and disabled.
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import type { ProviderCatalogEntry } from '@/api/settings'
import AccountPage from './account'

const CATALOG: ProviderCatalogEntry[] = [
  {
    id: 'claude-code',
    label: 'Claude Code',
    logo_id: 'claude',
    auth_kind: 'cli',
    surface: 'official_cli',
    oauth_provider: '',
    cli_source: 'claude',
    preset_id: '',
    supported: true,
    how_to: '在终端里登录',
  },
]

vi.mock('@/api/settings', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/settings')>()
  return {
    ...actual,
    fetchProviderCatalog: vi.fn(async () => CATALOG),
    fetchSecrets: vi.fn(async () => []),
    fetchProviders: vi.fn(async () => []),
    fetchCliSources: vi.fn(async () => ({
      sources: [
        {
          source: 'claude',
          label: 'Claude Code',
          detected: true,
          status: 'ok',
          entries: [],
          risk_note: '',
          how_to: '在终端里登录',
          group: 'cli',
          group_label: '官方 CLI',
        },
      ],
      checked_at: 0,
    })),
    fetchOauthProviders: vi.fn(async () => []),
    fetchOauthStatus: vi.fn(async () => ({ state: 'idle' })),
  }
})

let root: Root | null = null
let container: HTMLDivElement | null = null

async function settle(): Promise<void> {
  await Promise.resolve()
  await Promise.resolve()
  await new Promise((resolve) => setTimeout(resolve, 0))
}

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
    await settle()
  })
}

async function click(element: Element | null): Promise<void> {
  if (element === null) {
    throw new Error('missing element')
  }
  await act(async () => {
    ;(element as HTMLElement).click()
    await settle()
  })
}

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  root = null
  container?.remove()
  container = null
  document.body.innerHTML = ''
})

describe('settings · disconnect dialog', () => {
  it('点断开可开确认弹窗，确认按钮禁用且不伪造成功', async () => {
    await mount()

    expect(document.querySelector('#connDialog')).toBeNull()

    const row = document.querySelector('[data-conn="claude-code"]')
    expect(row).not.toBeNull()
    // `.conn-acts`: [读取/续期][断开] — the last one opens the confirmation.
    const buttons = Array.from(row?.querySelectorAll('.conn-acts button') ?? [])
    const opener = buttons[buttons.length - 1] as HTMLButtonElement
    expect(opener.textContent).toBe('断开')
    expect(opener.disabled).toBe(false)

    await click(opener)

    const dialog = document.querySelector('#connDialog')
    expect(dialog).not.toBeNull()
    const form = dialog?.querySelector('form.modal')
    expect(form).not.toBeNull()
    expect(form?.querySelector('.modal-head h2')?.textContent).toBe('断开 Claude Code')
    // The design's risk line plus two short paragraphs, on `.riskline` / `.dlg-p`.
    expect(Array.from(form?.querySelectorAll('.modal-body .dlg-p') ?? [])).toHaveLength(2)
    expect(form?.querySelector('.modal-body .riskline')?.textContent).toContain(
      '正在用这个来源的会话，下一轮会失败'
    )

    const foot = Array.from(form?.querySelectorAll('.modal-foot button') ?? [])
    expect(foot.map((button) => button.textContent)).toEqual(['取消', '断开'])
    const confirm = foot[1] as HTMLButtonElement
    expect(confirm.disabled).toBe(true)
    expect(confirm.getAttribute('data-wired')).toBe('false')
    expect(confirm.getAttribute('title')).toContain('还不能断开连接')

    // Nothing is removed from the page by a disabled confirm.
    await click(confirm)
    expect(document.querySelector('[data-conn="claude-code"]')).not.toBeNull()

    // Cancel closes it.
    await click(foot[0] ?? null)
    expect(document.querySelector('#connDialog')).toBeNull()
  })
})
