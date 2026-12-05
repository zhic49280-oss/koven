/**
 * Tools & permissions page: real initial values, one PUT per change, inline
 * backend error with retry, and safe rendering when the file has no value.
 * SSR + pure helpers, matching the AgentChatTab test strategy.
 */

import { describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { ApiError } from '@/api/client'
import { I18nProvider } from '@/i18n'
import AgentPermissionsTab, {
  AgentPermissionsView,
  PERMISSIONS_KEYS,
  permissionsDrafts,
} from './AgentPermissionsTab'
import type { AgentPermissionsViewProps } from './AgentPermissionsTab'
import { commitConfigValue, parseConfigList, sameConfigList } from './ConfigPage'
import type { SystemConfigValue } from './settingsApi'

const VALUES: Record<string, SystemConfigValue> = {
  [PERMISSIONS_KEYS.allowWrites]: true,
  [PERMISSIONS_KEYS.approvalMode]: 'ask',
  [PERMISSIONS_KEYS.computerUse]: false,
  [PERMISSIONS_KEYS.disabledTools]: ['web_extract', 'web_search'],
}

function render(node: ReactNode, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

function viewProps(overrides: Partial<AgentPermissionsViewProps> = {}): AgentPermissionsViewProps {
  return {
    loaded: true,
    loadError: null,
    values: VALUES,
    drafts: permissionsDrafts(VALUES),
    saving: {},
    errors: {},
    onDraft: () => undefined,
    onCommitNumber: () => undefined,
    onSelect: () => undefined,
    onToggle: () => undefined,
    onRetry: () => undefined,
    onRetryLoad: () => undefined,
    ...overrides,
  }
}

function buttonTag(html: string, attribute: string): string {
  return html.match(new RegExp(`<button[^>]*${attribute}[^>]*>`))?.[0] ?? ''
}

describe('工具与权限 · 三行绑定', () => {
  it('renders the three rows with the real file values', () => {
    const html = render(<AgentPermissionsView {...viewProps()} />)

    expect(html).toContain('data-settings-row="agent.allow_writes"')
    expect(html).toContain('data-settings-row="approvals.destructive_commands"')
    expect(html).toContain('data-settings-row="tools.computer_use"')

    expect(html).toContain('允许改文件')
    expect(html).toContain('审批模式')
    expect(html).toContain('允许操作鼠标键盘')

    expect(buttonTag(html, 'data-config-switch="agent.allow_writes"')).toContain('aria-checked="true"')
    expect(buttonTag(html, 'data-config-switch="tools.computer_use"')).toContain('aria-checked="false"')
    expect(html).toContain('data-config-state="agent.allow_writes">开')

    // Segmented control keeps the backend order allow / ask / deny.
    const allow = buttonTag(html, 'data-config-choice="approvals.destructive_commands:allow"')
    const ask = buttonTag(html, 'data-config-choice="approvals.destructive_commands:ask"')
    const deny = buttonTag(html, 'data-config-choice="approvals.destructive_commands:deny"')
    expect(allow).toContain('aria-checked="false"')
    expect(ask).toContain('aria-checked="true"')
    expect(deny).toContain('aria-checked="false"')

    // No page-level save button: every row saves itself.
    expect(html).not.toContain('保存</button>')
    expect(html).toContain('保存后立即生效')
  })

  it('missing keys stay off / unselected instead of inventing defaults', () => {
    const html = render(<AgentPermissionsView {...viewProps({ values: {}, drafts: permissionsDrafts({}) })} />)

    expect(buttonTag(html, 'data-config-switch="agent.allow_writes"')).toContain('aria-checked="false"')
    expect(buttonTag(html, 'data-config-switch="tools.computer_use"')).toContain('aria-checked="false"')
    expect(html).toContain('data-config-state="tools.computer_use">关')
    expect(html).not.toContain('is-active')
  })

  it('shows skeleton rows while the first read is in flight', () => {
    const html = render(<AgentPermissionsView {...viewProps({ loaded: false })} />)
    expect(html).toContain('data-config-skeleton="agent.allow_writes"')
    expect(html).toContain('aria-busy="true"')
    expect(html).not.toContain('data-settings-row="agent.allow_writes"')
  })

  it('localizes the page in English', () => {
    const html = render(<AgentPermissionsView {...viewProps()} />, 'en-US')
    expect(html).toContain('Tools &amp; permissions')
    expect(html).toContain('Approval mode')
    expect(html).toContain('Allow mouse and keyboard control')
  })
})

describe('工具与权限 · 改动即保存', () => {
  it('writes the toggled key exactly once', async () => {
    const put = vi.fn().mockResolvedValue({ ok: true })
    const result = await commitConfigValue(PERMISSIONS_KEYS.computerUse, true, { put })

    expect(put).toHaveBeenCalledTimes(1)
    expect(put).toHaveBeenCalledWith('tools.computer_use', true)
    expect(result.ok).toBe(true)
  })

  it('surfaces the backend 422 message and offers a retry on the row', async () => {
    const put = vi
      .fn()
      .mockRejectedValue(new ApiError(422, 'VALIDATION_ERROR', '值必须是 allow、ask 或 deny', '/api/v1/system/config'))

    const result = await commitConfigValue(PERMISSIONS_KEYS.approvalMode, 'always', { put })
    expect(result.ok).toBe(false)
    expect(result.message).toBe('值必须是 allow、ask 或 deny')

    const html = render(
      <AgentPermissionsView
        {...viewProps({ errors: { [PERMISSIONS_KEYS.approvalMode]: result.message ?? '' } })}
      />
    )
    expect(html).toContain('值必须是 allow、ask 或 deny')
    expect(html).toContain('data-config-retry="approvals.destructive_commands"')
    expect(html).toContain('重试')
  })
})

describe('工具与权限 · tools.disabled 列表行', () => {
  it('renders the real list as comma-separated text, not as checkboxes', () => {
    const html = render(<AgentPermissionsView {...viewProps()} />)

    expect(html).toContain('data-settings-row="tools.disabled"')
    expect(html).toContain('禁用的工具')

    const input = html.match(/<input[^>]*data-config-list="tools.disabled"[^>]*>/)?.[0] ?? ''
    expect(input).toContain('value="web_extract, web_search"')
    expect(input).toContain('type="text"')
    // No hardcoded tool checklist: the tool set changes between versions.
    expect(html).not.toContain('data-config-choice="tools.disabled:')
  })

  it('shows an empty field plus the real hint when nothing is disabled', () => {
    const html = render(
      <AgentPermissionsView
        {...viewProps({
          values: { ...VALUES, [PERMISSIONS_KEYS.disabledTools]: [] },
          drafts: permissionsDrafts({ ...VALUES, [PERMISSIONS_KEYS.disabledTools]: [] }),
        })}
      />
    )
    const input = html.match(/<input[^>]*data-config-list="tools.disabled"[^>]*>/)?.[0] ?? ''
    expect(input).toContain('value=""')
    expect(input).toContain('placeholder="例如 web_extract, web_search"')
    expect(html).toContain('逗号分隔的工具名；留空表示不禁用。')
  })

  it('trims, drops blanks and de-duplicates before writing', () => {
    expect(parseConfigList(' web_extract , web_search ')).toEqual(['web_extract', 'web_search'])
    expect(parseConfigList('a,,a, b ,a')).toEqual(['a', 'b'])
    expect(parseConfigList('a\nb')).toEqual(['a', 'b'])
    // Empty means "disable nothing" and is a legal value, not an error.
    expect(parseConfigList('   ')).toEqual([])
    expect(parseConfigList('')).toEqual([])

    expect(sameConfigList(['a', 'b'], ['a', 'b'])).toBe(true)
    expect(sameConfigList(['a', 'b'], ['b', 'a'])).toBe(false)
  })

  it('writes the parsed array as one PUT to tools.disabled', async () => {
    const put = vi.fn().mockResolvedValue({ ok: true })
    const list = parseConfigList(' web_extract,web_extract , web_search ')
    const result = await commitConfigValue(PERMISSIONS_KEYS.disabledTools, list, { put })

    expect(put).toHaveBeenCalledTimes(1)
    expect(put).toHaveBeenCalledWith('tools.disabled', ['web_extract', 'web_search'])
    expect(result.ok).toBe(true)
  })
})

describe('工具与权限 · 页面壳', () => {
  it('mounts the container under the permissions pane id', () => {
    const html = render(<AgentPermissionsTab />)
    expect(html).toContain('data-pane="permissions"')
  })
})
