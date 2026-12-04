/**
 * 对话与上下文页（od-16）行为测试：SSR + 纯逻辑，不依赖 jsdom。
 *
 * 覆盖四行真实初值、改动只发一次 PUT、失败时行内展示后端消息且可重试、
 * 以及高级区默认收起 / 展开后只展示真实配置路径。
 */

import { describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import AgentChatTab, {
  AgentChatView,
  CHAT_KEYS,
  chatDrafts,
  commitChatValue,
  parseNumberDraft,
  ratioPercent,
} from './AgentChatTab'
import type { AgentChatViewProps, ChatDrafts } from './AgentChatTab'
import type { SystemConfigValue } from './settingsApi'

const VALUES: Record<string, SystemConfigValue> = {
  [CHAT_KEYS.maxTurns]: 30,
  [CHAT_KEYS.streaming]: true,
  [CHAT_KEYS.compressionRatio]: 0.75,
  [CHAT_KEYS.keepRecentTurns]: 12,
}

function render(node: ReactNode, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

function viewProps(overrides: Partial<AgentChatViewProps> = {}): AgentChatViewProps {
  const drafts: ChatDrafts = chatDrafts(VALUES)
  return {
    loaded: true,
    loadError: null,
    values: VALUES,
    drafts,
    saving: {},
    errors: {},
    configFile: '/home/user/.koven/config.yaml',
    canOpenFile: true,
    advancedOpen: false,
    opening: false,
    openError: null,
    onDraft: () => undefined,
    onCommitNumber: () => undefined,
    onToggleStreaming: () => undefined,
    onToggleAdvanced: () => undefined,
    onOpenFile: () => undefined,
    onRetry: () => undefined,
    onRetryLoad: () => undefined,
    ...overrides,
  }
}

describe('对话与上下文 · 四行绑定', () => {
  it('渲染四行并用文件真实值作初值', () => {
    const html = render(<AgentChatView {...viewProps()} />)

    expect(html).toContain('data-settings-row="agent.max_turns"')
    expect(html).toContain('data-settings-row="streaming.enabled"')
    expect(html).toContain('data-settings-row="compression.max_context_ratio"')
    expect(html).toContain('data-settings-row="compression.keep_recent_turns"')

    expect(html).toContain('步数上限')
    expect(html).toContain('流式输出')
    expect(html).toContain('压缩阈值')
    expect(html).toContain('保留轮次')

    // Number inputs keep the real values; the ratio also shows its percentage.
    expect(html).toMatch(/data-chat-input="agent.max_turns"[^>]*value="30"/)
    expect(html).toMatch(/data-chat-input="compression.max_context_ratio"[^>]*value="0.75"/)
    expect(html).toContain('75%')
    expect(html).toMatch(/data-chat-input="compression.keep_recent_turns"[^>]*value="12"/)
    expect(html).toContain('data-chat-switch="streaming.enabled"')
    expect(html).toContain('aria-checked="true"')

    // 保存入口就是每一行自己：没有全页保存按钮。
    expect(html).not.toContain('保存</button>')
    expect(html).toContain('保存后立即生效')
  })

  it('数值草稿只做解析，不把空串或非法输入当成 0', () => {
    expect(parseNumberDraft('')).toBeNull()
    expect(parseNumberDraft('   ')).toBeNull()
    expect(parseNumberDraft('abc')).toBeNull()
    expect(parseNumberDraft('0.75')).toBe(0.75)
    expect(parseNumberDraft('30')).toBe(30)
    expect(ratioPercent('')).toBe('—')
    expect(ratioPercent('0.75')).toBe('75%')
  })

  it('文件缺值时输入框保持空，不补默认值', () => {
    const drafts = chatDrafts({})
    const html = render(
      <AgentChatView {...viewProps({ values: {}, drafts })} />
    )
    expect(html).toMatch(/data-chat-input="agent.max_turns"[^>]*value=""/)
    expect(html).not.toContain('value="30"')
  })
})

describe('对话与上下文 · 改动即保存', () => {
  it('一次改动只发一次 PUT，键与值都是真实类型', async () => {
    const put = vi.fn().mockResolvedValue({
      ok: true,
      key: CHAT_KEYS.maxTurns,
      value: 40,
      config_file: '/tmp/config.yaml',
      backup: null,
      limits: [],
    })

    const result = await commitChatValue(CHAT_KEYS.maxTurns, 40, { put })

    expect(put).toHaveBeenCalledTimes(1)
    expect(put).toHaveBeenCalledWith('agent.max_turns', 40)
    expect(result.ok).toBe(true)
    expect(result.message).toBeNull()
  })

  it('保存失败返回后端消息，保留重试值', async () => {
    const put = vi.fn().mockRejectedValue(new Error('值必须介于 1 和 1000 之间'))

    const result = await commitChatValue(CHAT_KEYS.maxTurns, 9999, { put })

    expect(result.ok).toBe(false)
    expect(result.message).toBe('值必须介于 1 和 1000 之间')
    expect(result.value).toBe(9999)
  })

  it('失败行下方显示红字与重试按钮，重试再次写入同一个值', async () => {
    const html = render(
      <AgentChatView
        {...viewProps({
          errors: { [CHAT_KEYS.maxTurns]: '值必须介于 1 和 1000 之间' },
        })}
      />
    )
    expect(html).toContain('值必须介于 1 和 1000 之间')
    expect(html).toContain('data-chat-retry="agent.max_turns"')
    expect(html).toContain('重试')

    const put = vi
      .fn()
      .mockRejectedValueOnce(new Error('值必须介于 1 和 1000 之间'))
      .mockResolvedValueOnce({ ok: true })

    const first = await commitChatValue(CHAT_KEYS.maxTurns, 40, { put })
    const second = await commitChatValue(CHAT_KEYS.maxTurns, first.value, { put })

    expect(first.ok).toBe(false)
    expect(second.ok).toBe(true)
    expect(put).toHaveBeenCalledTimes(2)
    expect(put.mock.calls[1]).toEqual(['agent.max_turns', 40])
  })
})

describe('对话与上下文 · 高级区', () => {
  it('默认收起：页签初始渲染没有折叠面板', () => {
    const html = render(<AgentChatTab />)
    expect(html).toContain('data-chat-advanced-toggle')
    expect(html).toContain('aria-expanded="false"')
    expect(html).not.toContain('data-chat-advanced-panel')
  })

  it('展开后显示真实配置路径，不编造路径', () => {
    const opened = render(<AgentChatView {...viewProps({ advancedOpen: true })} />)
    expect(opened).toContain('data-chat-advanced-panel')
    expect(opened).toContain('/home/user/.koven/config.yaml')
    expect(opened).toContain('data-chat-open-file')

    const unknown = render(
      <AgentChatView {...viewProps({ advancedOpen: true, configFile: '' })} />
    )
    expect(unknown).toContain('配置文件路径未知')
    expect(unknown).not.toContain('data-chat-open-file')
  })

  it('没有打开能力时只展示路径，不渲染按钮', () => {
    const html = render(
      <AgentChatView {...viewProps({ advancedOpen: true, canOpenFile: false })} />
    )
    expect(html).toContain('/home/user/.koven/config.yaml')
    expect(html).not.toContain('data-chat-open-file')
  })

  it('英文界面使用英文文案', () => {
    const html = render(<AgentChatView {...viewProps()} />, 'en-US')
    expect(html).toContain('Chat &amp; context')
    expect(html).toContain('Takes effect immediately')
    expect(html).toContain('Compression threshold')
  })
})
