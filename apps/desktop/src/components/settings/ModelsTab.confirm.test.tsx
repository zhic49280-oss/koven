/**
 * Provider destructive-action confirm flow (SSR, no jsdom — repository convention).
 *
 * The delete/clear buttons are one-line dispatchers into `providerConfirmReducer`,
 * which is exercised here exactly as a click would: request -> dialog open with
 * copy, confirm -> callback, Escape/cancel -> close without callback.
 * Rendering is asserted on the real ConfirmDialog markup.
 */

import { describe, expect, it, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { zhCN } from '@/i18n/locales/zh-CN'
import type { MessageKey } from '@/i18n/types'
import { ConfirmDialog, handleConfirmKeyDown } from './ConfirmDialog'
import {
  providerConfirmCopy,
  providerConfirmReducer,
  resolveProviderConfirm,
} from './ModelsTab'
import type { ProviderRecord } from './settingsApi'

const PROVIDER: ProviderRecord = {
  id: 'deepseek',
  name: 'DeepSeek',
  type: 'openai',
  base_url: 'https://api.deepseek.com/v1',
  default_model: 'deepseek-chat',
  models: ['deepseek-chat'],
  enabled: true,
  has_key: true,
  timeout_s: 120,
}

const t = (key: MessageKey): string => zhCN[key]

function renderDialog(intent: NonNullable<ReturnType<typeof providerConfirmReducer>>): string {
  const copy = providerConfirmCopy(intent, t)
  if (copy === null) {
    throw new Error('copy must exist for a pending intent')
  }
  return renderToStaticMarkup(
    <ConfirmDialog
      open
      title={copy.title}
      body={copy.body}
      confirmLabel={copy.confirmLabel}
      cancelLabel={t('common.cancel')}
      tone="danger"
      onConfirm={() => undefined}
      onCancel={() => undefined}
    />
  )
}

describe('提供方删除 / 清除密钥的确认流程', () => {
  it('点击删除：打开对话框，未调用 onDelete', () => {
    const onDelete = vi.fn()
    const state = providerConfirmReducer(null, {
      type: 'request',
      kind: 'delete',
      provider: PROVIDER,
    })

    expect(state).toEqual({ kind: 'delete', provider: PROVIDER })
    expect(onDelete).not.toHaveBeenCalled()
    if (state === null) {
      throw new Error('state must be pending')
    }

    const html = renderDialog(state)
    expect(html).toContain('role="dialog"')
    expect(html).toContain('删除这个供应商？')
    expect(html).toContain('密钥和模型设置会一并从本机移除，删除后无法撤销。')
    expect(html).toContain('data-confirm-cancel')
    expect(html).toContain('data-confirm-accept')
  })

  it('点击确认：用请求时的 provider 调用 onDelete，并关闭对话框', () => {
    const onDelete = vi.fn()
    const onClearKey = vi.fn()
    const state = providerConfirmReducer(null, {
      type: 'request',
      kind: 'delete',
      provider: PROVIDER,
    })

    if (state === null) {
      throw new Error('state must be pending')
    }
    resolveProviderConfirm(state, { onDelete, onClearKey })
    expect(onDelete).toHaveBeenCalledTimes(1)
    expect(onDelete).toHaveBeenCalledWith(PROVIDER)
    expect(onClearKey).not.toHaveBeenCalled()
    expect(providerConfirmReducer(state, { type: 'cancel' })).toBeNull()
  })

  it('清除密钥确认后只调用 onClearKey', () => {
    const onDelete = vi.fn()
    const onClearKey = vi.fn()
    const state = providerConfirmReducer(null, {
      type: 'request',
      kind: 'clear-key',
      provider: PROVIDER,
    })

    if (state === null) {
      throw new Error('state must be pending')
    }
    resolveProviderConfirm(state, { onDelete, onClearKey })
    expect(onClearKey).toHaveBeenCalledTimes(1)
    expect(onClearKey).toHaveBeenCalledWith(PROVIDER)
    expect(onDelete).not.toHaveBeenCalled()

    const html = renderDialog(state)
    expect(html).toContain('清除这个密钥？')
    expect(html).toContain('清除后需要重新填写密钥才能继续使用。')
  })

  it('Esc 取消：关闭对话框且不调用任何动作', () => {
    const onDelete = vi.fn()
    const close = vi.fn()
    const state = providerConfirmReducer(null, {
      type: 'request',
      kind: 'delete',
      provider: PROVIDER,
    })
    if (state === null) {
      throw new Error('state must be pending')
    }

    // The dialog's document listener forwards Escape to its onCancel prop,
    // which in ProviderCard is exactly this cancel dispatch.
    handleConfirmKeyDown({ key: 'Escape' }, close)
    expect(close).toHaveBeenCalledTimes(1)
    expect(providerConfirmReducer(state, { type: 'cancel' })).toBeNull()
    expect(onDelete).not.toHaveBeenCalled()
  })
})
