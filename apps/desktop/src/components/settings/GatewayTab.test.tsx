/**
 * Basic -> Gateway page: two rows bound to the real config file, one PUT per
 * change, inline 422 retry and a first-read skeleton. Also pins the nav slot.
 */

import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { ApiError } from '@/api/client'
import { I18nProvider } from '@/i18n'
import { settingsStore } from '@/stores/settingsStore'
import SettingsDialog from './SettingsDialog'
import GatewayTab, { GATEWAY_KEYS, GatewayView, gatewayDrafts } from './GatewayTab'
import type { GatewayViewProps } from './GatewayTab'
import { commitConfigValue, parseConfigText } from './ConfigPage'
import type { SystemConfigValue } from './settingsApi'

const VALUES: Record<string, SystemConfigValue> = {
  [GATEWAY_KEYS.host]: '127.0.0.1',
  [GATEWAY_KEYS.port]: 8420,
}

function render(node: ReactNode, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

afterEach(() => {
  settingsStore.close()
})

function viewProps(overrides: Partial<GatewayViewProps> = {}): GatewayViewProps {
  return {
    loaded: true,
    loadError: null,
    values: VALUES,
    drafts: gatewayDrafts(VALUES),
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

function tag(html: string, attr: string, key: string): string {
  return html.match(new RegExp(`<input[^>]*${attr}="${key}"[^>]*>`))?.[0] ?? ''
}

describe('网关 · 两行绑定真实文件值', () => {
  it('renders the address and port read from config.yaml', () => {
    const html = render(<GatewayView {...viewProps()} />)

    expect(html).toContain('data-settings-row="gateway.host"')
    expect(html).toContain('data-settings-row="gateway.port"')
    expect(html).toContain('监听地址')
    expect(html).toContain('端口')

    const host = tag(html, 'data-config-text', GATEWAY_KEYS.host)
    expect(host).toContain('type="text"')
    expect(host).toContain('value="127.0.0.1"')

    const port = tag(html, 'data-config-number', GATEWAY_KEYS.port)
    expect(port).toContain('type="number"')
    expect(port).toContain('value="8420"')
    expect(port).toContain('min="1"')
    expect(port).toContain('max="65535"')
  })

  it('leaves both rows empty instead of inventing a default', () => {
    const html = render(<GatewayView {...viewProps({ values: {}, drafts: gatewayDrafts({}) })} />)

    expect(tag(html, 'data-config-text', GATEWAY_KEYS.host)).toContain('value=""')
    expect(tag(html, 'data-config-number', GATEWAY_KEYS.port)).toContain('value=""')
    expect(html).not.toContain('8420')
    // Missing text shows the real "not set" placeholder, not a made-up address.
    expect(tag(html, 'data-config-text', GATEWAY_KEYS.host)).toContain('未设置')
  })

  it('keeps the top sentence at 18 Chinese characters or fewer', () => {
    const html = render(<GatewayView {...viewProps()} />)
    const hint = html.match(/data-config-hint[^>]*>([^<]+)</)?.[1] ?? ''
    expect(hint).toBe('本机服务的监听地址与端口')
    expect(hint.length).toBeLessThanOrEqual(18)
  })

  it('renders English labels when the locale is English', () => {
    const html = render(<GatewayView {...viewProps()} />, 'en-US')
    expect(html).toContain('Gateway')
    expect(html).toContain('Listen address')
    expect(html).toContain('Port')
  })
})

describe('网关 · 首读骨架与错误重试', () => {
  it('shows skeleton rows while the first read is in flight', () => {
    const html = render(<GatewayView {...viewProps({ loaded: false })} />)

    expect(html).toContain('data-config-skeleton="gateway.host"')
    expect(html).toContain('data-config-skeleton="gateway.port"')
    expect(html).not.toContain('data-config-text=')
    expect(html).not.toContain('data-config-number=')
  })

  it('shows the backend 422 message inline with a retry hook', async () => {
    const message = '配置项 gateway.port 非法：不能大于 65535'
    const put = vi
      .fn()
      .mockRejectedValue(new ApiError(422, 'VALIDATION_ERROR', message, '/api/v1/system/config'))

    const result = await commitConfigValue(GATEWAY_KEYS.port, 70000, { put })
    expect(put).toHaveBeenCalledWith('gateway.port', 70000)
    expect(result.ok).toBe(false)

    const html = render(
      <GatewayView {...viewProps({ errors: { [GATEWAY_KEYS.port]: result.message ?? '' } })} />
    )
    expect(html).toContain(message)
    expect(html).toContain('data-config-retry="gateway.port"')
  })
})

describe('网关 · 改动即保存', () => {
  it('trims the address and writes it with exactly one PUT', async () => {
    expect(parseConfigText('  127.0.0.1  ')).toBe('127.0.0.1')
    expect(parseConfigText('   ')).toBeNull()

    const put = vi.fn().mockResolvedValue({ ok: true })
    const result = await commitConfigValue(GATEWAY_KEYS.host, '127.0.0.1', { put })
    expect(put).toHaveBeenCalledTimes(1)
    expect(put).toHaveBeenCalledWith('gateway.host', '127.0.0.1')
    expect(result.ok).toBe(true)
  })

  it('writes the port as a number', async () => {
    const put = vi.fn().mockResolvedValue({ ok: true })
    await commitConfigValue(GATEWAY_KEYS.port, 8421, { put })
    expect(put).toHaveBeenCalledTimes(1)
    expect(put).toHaveBeenCalledWith('gateway.port', 8421)
  })
})

describe('网关 · 导航与页面壳', () => {
  it('mounts under the gateway pane and shows its nav slot in the basic group', () => {
    settingsStore.open('gateway')
    const html = renderToStaticMarkup(
      <I18nProvider initialLocale="zh-CN">
        <SettingsDialog />
      </I18nProvider>
    )

    expect(html).toContain('data-settings-tab="gateway"')
    expect(html).toContain('data-pane="gateway"')
    expect(html).toContain('id="settings-tab-gateway"')
    expect(html).toContain('data-nav-icon="gateway"')
    expect(html).toContain('>网关<')

    const nav = html.match(/<nav class="ds-settings__tabs"[\s\S]*?<\/nav>/)?.[0] ?? ''
    const ids = [...nav.matchAll(/id="settings-tab-([a-z]+)"/g)].map((match) => match[1])
    expect(ids.indexOf('general')).toBeLessThan(ids.indexOf('gateway'))
    expect(ids.indexOf('gateway')).toBeLessThan(ids.indexOf('models'))
  })

  it('mounts the default container on the gateway pane id', () => {
    const html = render(<GatewayTab />)
    expect(html).toContain('data-pane="gateway"')
  })
})
