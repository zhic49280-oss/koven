/**
 * Subagents page: concurrency / iterations / read-only / branch isolation.
 * Covers real initial values, single-PUT writes, and the inline 422 retry.
 */

import { describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { ApiError } from '@/api/client'
import { I18nProvider } from '@/i18n'
import AgentDelegateTab, {
  AgentDelegateView,
  DELEGATE_KEYS,
  delegateDrafts,
} from './AgentDelegateTab'
import type { AgentDelegateViewProps } from './AgentDelegateTab'
import { commitConfigValue } from './ConfigPage'
import type { SystemConfigValue } from './settingsApi'

const VALUES: Record<string, SystemConfigValue> = {
  [DELEGATE_KEYS.maxChildren]: 6,
  [DELEGATE_KEYS.maxIterations]: 30,
  [DELEGATE_KEYS.defaultReadonly]: true,
  [DELEGATE_KEYS.worktreeIsolation]: false,
}

function render(node: ReactNode, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

function viewProps(overrides: Partial<AgentDelegateViewProps> = {}): AgentDelegateViewProps {
  return {
    loaded: true,
    loadError: null,
    values: VALUES,
    drafts: delegateDrafts(VALUES),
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

function numberTag(html: string, key: string): string {
  return html.match(new RegExp(`<input[^>]*data-config-number="${key}"[^>]*>`))?.[0] ?? ''
}

describe('子代理 · 四行绑定', () => {
  it('renders the real concurrency, iteration and switch values', () => {
    const html = render(<AgentDelegateView {...viewProps()} />)

    expect(html).toContain('data-settings-row="delegation.max_concurrent_children"')
    expect(html).toContain('data-settings-row="delegation.max_iterations"')
    expect(html).toContain('data-settings-row="delegation.default_readonly"')
    expect(html).toContain('data-settings-row="delegation.worktree_isolation"')

    expect(html).toContain('并发子任务数')
    expect(html).toContain('最大迭代')
    expect(html).toContain('子任务默认只读')
    expect(html).toContain('子任务独立分支')

    expect(numberTag(html, 'delegation.max_concurrent_children')).toContain('value="6"')
    expect(numberTag(html, 'delegation.max_concurrent_children')).toContain('max="30"')
    expect(numberTag(html, 'delegation.max_iterations')).toContain('value="30"')
    expect(numberTag(html, 'delegation.max_iterations')).toContain('max="200"')

    expect(buttonTag(html, 'data-config-switch="delegation.default_readonly"')).toContain(
      'aria-checked="true"'
    )
    expect(buttonTag(html, 'data-config-switch="delegation.worktree_isolation"')).toContain(
      'aria-checked="false"'
    )
    expect(html).toContain('data-config-state="delegation.default_readonly">开')
  })

  it('leaves numbers empty when the file has no value', () => {
    const html = render(<AgentDelegateView {...viewProps({ values: {}, drafts: delegateDrafts({}) })} />)
    expect(numberTag(html, 'delegation.max_concurrent_children')).toContain('value=""')
    expect(html).not.toContain('value="6"')
  })

  it('renders English labels when the locale is English', () => {
    const html = render(<AgentDelegateView {...viewProps()} />, 'en-US')
    expect(html).toContain('Concurrent subtasks')
    expect(html).toContain('Separate branch per subtask')
  })
})

describe('子代理 · 改动即保存', () => {
  it('writes the edited number exactly once as a number', async () => {
    const put = vi.fn().mockResolvedValue({ ok: true })
    const result = await commitConfigValue(DELEGATE_KEYS.maxChildren, 8, { put })

    expect(put).toHaveBeenCalledTimes(1)
    expect(put).toHaveBeenCalledWith('delegation.max_concurrent_children', 8)
    expect(result.ok).toBe(true)
  })

  it('shows the backend 422 message inline with a retry hook', async () => {
    const message = '值必须介于 1 和 30 之间'
    const put = vi
      .fn()
      .mockRejectedValue(new ApiError(422, 'VALIDATION_ERROR', message, '/api/v1/system/config'))

    const result = await commitConfigValue(DELEGATE_KEYS.maxChildren, 99, { put })
    expect(result.ok).toBe(false)
    expect(result.message).toBe(message)

    const html = render(
      <AgentDelegateView
        {...viewProps({ errors: { [DELEGATE_KEYS.maxChildren]: result.message ?? '' } })}
      />
    )
    expect(html).toContain(message)
    expect(html).toContain('data-config-retry="delegation.max_concurrent_children"')
  })
})

describe('子代理 · 页面壳', () => {
  it('mounts the container under the delegate pane id', () => {
    const html = render(<AgentDelegateTab />)
    expect(html).toContain('data-pane="delegate"')
  })
})
