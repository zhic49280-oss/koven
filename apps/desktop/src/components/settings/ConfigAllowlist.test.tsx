/**
 * Allowlist rows (`plugins.enabled`) and list-value plumbing.
 *
 * Locks three things that used to be untestable:
 * 1) `/system/config` list values survive parsing (they used to be dropped as
 *    "not a scalar" and rendered as 未设置);
 * 2) a list row renders as one comma-separated text field with the real value
 *    and the "leave empty = no restriction" hint;
 * 3) the plugins row is bound to `plugins.enabled`, not to a hardcoded set of
 *    plugin checkboxes.
 */

import { describe, expect, it } from 'vitest'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { I18nProvider } from '@/i18n'
import { ConfigRowField, parseConfigList } from './ConfigPage'
import { PluginAllowlistRow, PLUGIN_ALLOWLIST_ROWS } from './ExtensionsTab'
import { toSystemConfig } from './settingsApi'

function render(node: ReactNode, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

describe('列表值解析', () => {
  it('keeps string arrays from /system/config instead of reporting 未设置', () => {
    const config = toSystemConfig({
      config_file: 'C:/Users/me/AppData/Local/Koven/config.yaml',
      exists: true,
      values: {
        'plugins.enabled': ['my-plugin', 'another-plugin'],
        'tools.disabled': [],
        'browser.engine': 'chrome',
      },
      writable_keys: [],
      limits: [],
    })

    expect(config.values['plugins.enabled']).toEqual(['my-plugin', 'another-plugin'])
    expect(config.values['tools.disabled']).toEqual([])
    expect(config.values['browser.engine']).toBe('chrome')
  })

  it('drops non-string items inside a list and never invents one', () => {
    const config = toSystemConfig({
      values: { 'plugins.enabled': ['a', 1, null, 'b'] },
    })
    expect(config.values['plugins.enabled']).toEqual(['a', 'b'])
    expect(config.values['tools.disabled']).toBeUndefined()
  })

  it('treats a blank draft as an empty list', () => {
    expect(parseConfigList(' ')).toEqual([])
    expect(parseConfigList('a, b')).toEqual(['a', 'b'])
  })
})

describe('扩展 · plugins.enabled 列表行', () => {
  it('binds the row to plugins.enabled as a text list', () => {
    const row = PLUGIN_ALLOWLIST_ROWS[0]
    expect(row.kind).toBe('list')
    expect(row.key).toBe('plugins.enabled')

    const html = render(
      <ConfigRowField
        row={row}
        loaded
        values={{ 'plugins.enabled': ['my-plugin', 'another-plugin'] }}
        drafts={{ 'plugins.enabled': 'my-plugin, another-plugin' }}
        saving={{}}
        errors={{}}
        onDraft={() => undefined}
        onCommitNumber={() => undefined}
        onCommitList={() => undefined}
        onSelect={() => undefined}
        onToggle={() => undefined}
        onRetry={() => undefined}
      />
    )

    expect(html).toContain('data-settings-row="plugins.enabled"')
    expect(html).toContain('只加载这些插件')

    const input = html.match(/<input[^>]*data-config-list="plugins.enabled"[^>]*>/)?.[0] ?? ''
    expect(input).toContain('value="my-plugin, another-plugin"')
    expect(input).toContain('placeholder="例如 my-plugin, another-plugin"')
    // 留空 = 不限制，写清楚而不是暗示「全部禁用」。
    expect(html).toContain('逗号分隔的插件 id；留空表示不限制，加载全部已启用插件。')
  })

  it('renders English copy for the same row', () => {
    const html = render(
      <ConfigRowField
        row={PLUGIN_ALLOWLIST_ROWS[0]}
        loaded
        values={{ 'plugins.enabled': [] }}
        drafts={{ 'plugins.enabled': '' }}
        saving={{}}
        errors={{}}
        onDraft={() => undefined}
        onCommitNumber={() => undefined}
        onCommitList={() => undefined}
        onSelect={() => undefined}
        onToggle={() => undefined}
        onRetry={() => undefined}
      />,
      'en-US'
    )
    expect(html).toContain('Load only these plugins')
    expect(html).toContain('leave empty for no restriction')
  })

  it('renders a status line (not a fake value) before the file is read', () => {
    const html = render(<PluginAllowlistRow />)
    expect(html).toContain('data-plugin-allowlist="true"')
    expect(html).toContain('加载白名单')
    expect(html).not.toContain('data-config-list="plugins.enabled"')
  })
})
