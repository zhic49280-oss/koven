/**
 * Terminal & browser page: shell select, command/browser timeouts, headless.
 * Covers real initial values, the four-way select, single-PUT writes and the
 * inline 422 retry.
 */

import { describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { ApiError } from '@/api/client'
import { I18nProvider } from '@/i18n'
import AgentRuntimeTab, {
  AgentRuntimeView,
  RUNTIME_KEYS,
  runtimeDrafts,
} from './AgentRuntimeTab'
import type { AgentRuntimeViewProps } from './AgentRuntimeTab'
import { commitConfigValue } from './ConfigPage'
import type { SystemConfigValue } from './settingsApi'

const VALUES: Record<string, SystemConfigValue> = {
  [RUNTIME_KEYS.shell]: 'pwsh',
  [RUNTIME_KEYS.commandTimeout]: 120,
  [RUNTIME_KEYS.headless]: true,
  [RUNTIME_KEYS.browserTimeout]: 30,
}

function render(node: ReactNode, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

function viewProps(overrides: Partial<AgentRuntimeViewProps> = {}): AgentRuntimeViewProps {
  return {
    loaded: true,
    loadError: null,
    values: VALUES,
    drafts: runtimeDrafts(VALUES),
    saving: {},
    errors: {},
    onDraft: () => undefined,
    onCommitNumber: () => undefined,
    onCommitText: () => undefined,
    onSelect: () => undefined,
    onToggle: () => undefined,
    onRetry: () => undefined,
    onRetryLoad: () => undefined,
    ...overrides,
  }
}

function numberTag(html: string, key: string): string {
  return html.match(new RegExp(`<input[^>]*data-config-number="${key}"[^>]*>`))?.[0] ?? ''
}

function optionOf(html: string, value: string): string {
  const options = html.match(/<option[^>]*>/g) ?? []
  return options.find((tag) => tag.includes(`value="${value}"`)) ?? ''
}

describe('终端与浏览器 · 四行绑定', () => {
  it('renders the real shell, timeouts and headless value', () => {
    const html = render(<AgentRuntimeView {...viewProps()} />)

    expect(html).toContain('data-settings-row="terminal.shell"')
    expect(html).toContain('data-settings-row="terminal.timeout_s"')
    expect(html).toContain('data-settings-row="browser.headless"')
    expect(html).toContain('data-settings-row="browser.timeout_s"')

    expect(html).toContain('终端 Shell')
    expect(html).toContain('命令超时（秒）')
    expect(html).toContain('浏览器无头')
    expect(html).toContain('浏览器超时（秒）')

    // Four-way select, with the file value actually selected.
    for (const value of ['auto', 'pwsh', 'powershell', 'cmd']) {
      expect(optionOf(html, value), `missing shell option ${value}`).not.toBe('')
    }
    expect(optionOf(html, 'pwsh')).toContain('selected')

    expect(numberTag(html, 'terminal.timeout_s')).toContain('value="120"')
    expect(numberTag(html, 'terminal.timeout_s')).toContain('min="5"')
    expect(numberTag(html, 'terminal.timeout_s')).toContain('max="3600"')
    expect(numberTag(html, 'browser.timeout_s')).toContain('value="30"')
    expect(numberTag(html, 'browser.timeout_s')).toContain('max="600"')

    const headless = html.match(/<button[^>]*data-config-switch="browser.headless"[^>]*>/)?.[0] ?? ''
    expect(headless).toContain('aria-checked="true"')
    expect(html).toContain('data-config-state="browser.headless">开')
  })

  it('shows the real "not set" option when the file has no shell', () => {
    const html = render(
      <AgentRuntimeView {...viewProps({ values: {}, drafts: runtimeDrafts({}) })} />
    )
    expect(html).toContain('未设置')
    expect(optionOf(html, 'pwsh')).not.toContain('selected')
    expect(numberTag(html, 'terminal.timeout_s')).toContain('value=""')
  })

  it('renders English labels when the locale is English', () => {
    const html = render(<AgentRuntimeView {...viewProps()} />, 'en-US')
    expect(html).toContain('Terminal shell')
    expect(html).toContain('Headless browser')
    expect(html).toContain('Browser timeout (s)')
  })
})

describe('终端与浏览器 · 改动即保存', () => {
  it('writes the edited timeout exactly once as a number', async () => {
    const put = vi.fn().mockResolvedValue({ ok: true })
    const result = await commitConfigValue(RUNTIME_KEYS.commandTimeout, 300, { put })

    expect(put).toHaveBeenCalledTimes(1)
    expect(put).toHaveBeenCalledWith('terminal.timeout_s', 300)
    expect(result.ok).toBe(true)
  })

  it('picks a shell value with a single PUT', async () => {
    const put = vi.fn().mockResolvedValue({ ok: true })
    await commitConfigValue(RUNTIME_KEYS.shell, 'cmd', { put })

    expect(put).toHaveBeenCalledTimes(1)
    expect(put).toHaveBeenCalledWith('terminal.shell', 'cmd')
  })

  it('shows the backend 422 message inline with a retry hook', async () => {
    const message = '值必须介于 5 和 3600 之间'
    const put = vi
      .fn()
      .mockRejectedValue(new ApiError(422, 'VALIDATION_ERROR', message, '/api/v1/system/config'))

    const result = await commitConfigValue(RUNTIME_KEYS.commandTimeout, 9999, { put })
    expect(result.ok).toBe(false)
    expect(result.message).toBe(message)

    const html = render(
      <AgentRuntimeView
        {...viewProps({ errors: { [RUNTIME_KEYS.commandTimeout]: result.message ?? '' } })}
      />
    )
    expect(html).toContain(message)
    expect(html).toContain('data-config-retry="terminal.timeout_s"')
  })
})

describe('终端与浏览器 · 页面壳', () => {
  it('mounts the container under the runtime pane id', () => {
    const html = render(<AgentRuntimeTab />)
    expect(html).toContain('data-pane="runtime"')
  })
})
