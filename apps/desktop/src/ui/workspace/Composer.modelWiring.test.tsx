// @vitest-environment jsdom
/**
 * 模型选择的后端接线（S11）：
 *
 * - 选中即 `PATCH /sessions/{id}` 写 provider/model，且只发一次；
 * - 写入失败 → chip 回到上一个选择，并把后端消息显示出来；
 * - 发送消息时 `POST /turns` 带上同一对 provider/model；
 * - 进入会话时从 snapshot/session 回显；
 * - 没有会话时只留本地（等会话创建后由空间写入），不发请求。
 */

import { act, useState } from 'react'
import type { JSX } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import type { ProviderSummary, SessionUsage, TurnBody, TurnModelOverride } from '@/api/chat'
import { composerModelStore } from '@/stores/composerModelStore'
import Composer from './Composer'

const EMPTY_USAGE: SessionUsage = {
  context: { used_tokens: null, window: null, ratio: null, baseline: null, anchored_at_seq: null },
  cache: { prompt_tokens: null, cached_tokens: null, hit_ratio: null },
  speed: { completion_tokens: null, latency_ms: null, tokens_per_second: null },
  model: { provider: '', model: '' },
  updated_at: null,
  sources: { window: 'unavailable', usage: 'llm_requests' },
}

const PROVIDERS: ProviderSummary[] = [
  {
    id: 'nous',
    name: 'Nous Portal',
    default_model: 'Hermes-4-405B',
    models: ['Hermes-4-405B'],
    enabled: true,
    credential_kind: 'oauth_device',
    has_key: true,
    last_test: null,
  },
  {
    id: 'claude',
    name: 'Claude Code',
    default_model: 'Opus 4.5',
    models: ['Opus 4.5', 'Sonnet 4.5'],
    enabled: true,
    credential_kind: 'oauth_cli_import',
    has_key: true,
    last_test: null,
  },
]

let root: Root | null = null
let container: HTMLDivElement | null = null

interface MountOptions {
  sessionId: string | null
  sessionModel?: { provider_id?: string; model?: string } | null
  patchModel?: (sessionId: string, providerId: string, model: string) => Promise<TurnModelOverride>
  send?: (sessionId: string, body: TurnBody) => Promise<unknown>
}

const patchOk = async (_sessionId: string, providerId: string, model: string) => ({
  providerId,
  model,
})

function Harness({
  sessionId,
  sessionModel,
  patchModel,
  send,
}: {
  sessionId: string | null
  sessionModel: { provider_id?: string; model?: string } | null
  patchModel: (sessionId: string, providerId: string, model: string) => Promise<TurnModelOverride>
  send: (sessionId: string, body: TurnBody) => Promise<unknown>
}): JSX.Element {
  const [value, setValue] = useState('')
  return (
    <Composer
      projectId="p1"
      sessionId={sessionId}
      sessionModel={sessionModel}
      value={value}
      onChange={setValue}
      placeholderKey="ws.composer.soloPlaceholder"
      onSent={() => undefined}
      onError={() => undefined}
      loadProviders={async () => PROVIDERS}
      loadModelMeta={async () => ({ context_window: 200000 })}
      loadConfig={async () => ({
        config_file: '',
        exists: true,
        values: {},
        writable_keys: [],
        limits: [],
      })}
      loadUsage={async () => EMPTY_USAGE}
      patchModel={patchModel}
      send={send}
    />
  )
}

function mount(options: MountOptions): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  const patchModel = options.patchModel ?? patchOk
  const send = options.send ?? (async () => ({ ok: true }))
  act(() => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <Harness
          sessionId={options.sessionId}
          sessionModel={options.sessionModel ?? null}
          patchModel={patchModel}
          send={send}
        />
      </I18nProvider>
    )
  })
}

async function flush(): Promise<void> {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
}

function chipText(): string {
  return document.querySelector('[data-model-name]')?.textContent ?? ''
}

async function openPicker(): Promise<void> {
  const chip = document.querySelector<HTMLButtonElement>('[data-model-btn]')
  act(() => {
    chip?.click()
  })
  await flush()
}

/** 点一行模型（`data-pick` 是模型名；同名模型优先第一个）。 */
function pick(model: string): void {
  const row = Array.from(document.querySelectorAll<HTMLButtonElement>('[data-model-pop] .mp-r')).find(
    (item) => item.getAttribute('data-pick') === model
  )
  act(() => {
    row?.click()
  })
}

beforeEach(() => {
  composerModelStore.reset()
})

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  root = null
  container?.remove()
  container = null
  document.body.innerHTML = ''
  composerModelStore.reset()
})

describe('模型选择写入会话', () => {
  it('选中后 PATCH 一次，chip 立刻显示新模型', async () => {
    const patch = vi.fn(patchOk)
    mount({ sessionId: 's1', patchModel: patch })
    await flush()

    await openPicker()
    pick('Opus 4.5')
    await flush()

    expect(patch).toHaveBeenCalledTimes(1)
    expect(patch).toHaveBeenCalledWith('s1', 'claude', 'Opus 4.5')
    expect(chipText()).toBe('Opus 4.5')
  })

  it('写入失败：回退到原选择并显示原因', async () => {
    const patch = vi.fn(async () => {
      throw new Error('模型不在该来源的列表里')
    })
    mount({
      sessionId: 's1',
      sessionModel: { provider_id: 'claude', model: 'Sonnet 4.5' },
      patchModel: patch,
    })
    await flush()
    expect(chipText()).toBe('Sonnet 4.5')

    await openPicker()
    pick('Opus 4.5')
    await flush()

    expect(patch).toHaveBeenCalledTimes(1)
    expect(chipText()).toBe('Sonnet 4.5')
    const notice = document.querySelector('[data-testid="workspace-composer-notice"]')
    expect(notice?.textContent).toContain('切换失败')
    expect(notice?.textContent).toContain('模型不在该来源的列表里')
  })

  it('发送消息时 turn 带上当前 provider/model', async () => {
    const send = vi.fn(async (_sessionId: string, _body: TurnBody) => ({ ok: true }))
    mount({ sessionId: 's1', send })
    await flush()

    await openPicker()
    pick('Sonnet 4.5')
    await flush()

    const input = document.querySelector<HTMLTextAreaElement>('[data-testid="workspace-composer-input"]')
    const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')?.set
    act(() => {
      setter?.call(input, '你好')
      input?.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await flush()

    const button = document.querySelector<HTMLButtonElement>('[data-testid="workspace-composer-send"]')
    act(() => {
      button?.click()
    })
    await flush()

    expect(send).toHaveBeenCalledTimes(1)
    expect(send).toHaveBeenCalledWith('s1', {
      content: '你好',
      attachments: [],
      provider_id: 'claude',
      model: 'Sonnet 4.5',
    })
  })

  it('进入会话时从会话已存值回显，不发 PATCH', async () => {
    const patch = vi.fn(patchOk)
    mount({
      sessionId: 's1',
      sessionModel: { provider_id: 'nous', model: 'Hermes-4-405B' },
      patchModel: patch,
    })
    await flush()

    expect(chipText()).toBe('Hermes-4-405B')
    expect(patch).not.toHaveBeenCalled()
  })

  it('没有会话：只留本地，不发 PATCH', async () => {
    const patch = vi.fn(patchOk)
    mount({ sessionId: null, patchModel: patch })
    await flush()

    await openPicker()
    pick('Opus 4.5')
    await flush()

    expect(patch).not.toHaveBeenCalled()
    expect(chipText()).toBe('Opus 4.5')
    expect(composerModelStore.getSnapshot().choice).toEqual({
      providerId: 'claude',
      providerName: 'Claude Code',
      model: 'Opus 4.5',
    })
    const notice = document.querySelector('[data-testid="workspace-composer-notice"]')
    expect(notice?.textContent).toContain('新会话创建后写入')
  })
})
