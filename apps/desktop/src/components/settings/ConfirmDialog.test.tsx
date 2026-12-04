/**
 * Shared confirm dialog tests (SSR, no jsdom — repository convention).
 *
 * Covers the rendered contract (role/aria/title/body/labels) plus the real
 * helpers used by the component: Escape handling and body scroll locking.
 * Focus behaviour is wired in the same effect and cannot be observed in SSR;
 * its target (Cancel button) and ordering are asserted from the markup.
 */

import { describe, expect, it, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { ConfirmDialog, handleConfirmKeyDown, lockScroll } from './ConfirmDialog'

function renderDialog(overrides: {
  tone?: 'danger' | 'default'
  open?: boolean
} = {}): string {
  return renderToStaticMarkup(
    <ConfirmDialog
      open={overrides.open ?? true}
      title="Delete this provider?"
      body="This cannot be undone."
      confirmLabel="Delete"
      cancelLabel="Cancel"
      tone={overrides.tone ?? 'danger'}
      onConfirm={() => undefined}
      onCancel={() => undefined}
    />
  )
}

describe('ConfirmDialog', () => {
  it('渲染遮罩层模态框，包含 title 与 body', () => {
    const html = renderDialog()
    expect(html).toContain('data-confirm-overlay')
    expect(html).toContain('role="dialog"')
    expect(html).toContain('aria-modal="true"')
    expect(html).toContain('Delete this provider?')
    expect(html).toContain('This cannot be undone.')
    expect(html).toContain('Cancel')
    expect(html).toContain('Delete')
  })

  it('危险主操作用实心危险色，取消按钮排在确认之前', () => {
    const html = renderDialog()
    expect(html).toContain('ds-cfg-btn--danger-solid')
    const cancelAt = html.indexOf('data-confirm-cancel')
    const acceptAt = html.indexOf('data-confirm-accept')
    expect(cancelAt).toBeGreaterThan(-1)
    expect(acceptAt).toBeGreaterThan(cancelAt)
  })

  it('default 语气用普通主按钮', () => {
    const html = renderDialog({ tone: 'default' })
    expect(html).toContain('ds-cfg-btn--primary')
    expect(html).not.toContain('ds-cfg-btn--danger-solid')
  })

  it('open=false 时不渲染任何内容', () => {
    expect(renderDialog({ open: false })).toBe('')
  })

  it('Escape 取消并阻止默认行为与冒泡，其它键不处理', () => {
    const cancel = vi.fn()
    const preventDefault = vi.fn()
    const stopPropagation = vi.fn()
    expect(
      handleConfirmKeyDown({ key: 'Escape', preventDefault, stopPropagation }, cancel)
    ).toBe(true)
    expect(preventDefault).toHaveBeenCalledTimes(1)
    expect(stopPropagation).toHaveBeenCalledTimes(1)
    expect(cancel).toHaveBeenCalledTimes(1)

    expect(handleConfirmKeyDown({ key: 'Enter', preventDefault }, cancel)).toBe(false)
    expect(cancel).toHaveBeenCalledTimes(1)
  })

  it('打开时锁背景滚动，关闭时恢复原值', () => {
    const body = { style: { overflow: 'auto' } }
    const unlock = lockScroll(body)
    expect(body.style.overflow).toBe('hidden')
    unlock()
    expect(body.style.overflow).toBe('auto')
  })
})
