// @vitest-environment jsdom
/**
 * Composer attachment drop — the S8 boundary really uploading from the workspace.
 *
 * 1. a file dropped on the composer box is gated and uploaded through
 *    `POST /projects/{id}/attachments`, then lands as a draft chip;
 * 2. a failed upload keeps the file and its retry re-sends the same File;
 * 3. the 「+」 picker still exists and still opens the image picker.
 *
 * Only the HTTP boundary is mocked, so the assertions are about wiring.
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { uploadAttachment } from '@/api/chat'
import Composer from './Composer'

vi.mock('@/api/chat', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/chat')>()
  return {
    ...actual,
    uploadAttachment: vi.fn(),
    fetchProviders: vi.fn(async () => []),
  }
})

const uploadMock = vi.mocked(uploadAttachment)

let root: Root | null = null
let container: HTMLDivElement | null = null

function mount(): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <Composer
          projectId="p1"
          sessionId="s1"
          value=""
          onChange={() => undefined}
          placeholderKey="ws.composer.studioPlaceholder"
          onSent={() => undefined}
          onError={() => undefined}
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

function drop(file: File): void {
  const zone = document.querySelector('[data-testid="attach-zone"]')
  if (zone === null) {
    throw new Error('missing attach zone')
  }
  const event = new Event('drop', { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'dataTransfer', { value: { files: [file] } })
  act(() => {
    zone.dispatchEvent(event)
  })
}

function click(selector: string): void {
  const element = document.querySelector(selector)
  if (element === null) {
    throw new Error(`missing ${selector}`)
  }
  act(() => {
    ;(element as HTMLElement).click()
  })
}

beforeEach(() => {
  uploadMock.mockReset()
})

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  root = null
  container?.remove()
  container = null
  document.body.innerHTML = ''
})

describe('composer attachment drop', () => {
  it('拖入文件：真实上传并落成草稿 chip', async () => {
    uploadMock.mockResolvedValue({ id: 'att-1', mime: 'image/png', size: 2 })
    mount()
    await flush()

    const file = new File(['ab'], 'shot.png', { type: 'image/png' })
    drop(file)
    await flush()

    expect(uploadMock).toHaveBeenCalledTimes(1)
    expect(uploadMock).toHaveBeenCalledWith(file, { projectId: 'p1', sessionId: 's1' })

    // The in-flight bar is replaced by the host's chip once the upload lands.
    const drafts = document.querySelector('[data-testid="workspace-composer-drafts"]')
    expect(drafts).not.toBeNull()
    expect(drafts?.textContent).toContain('att-1')
  })

  it('上传失败：红条留着文件，重试真的再发一次', async () => {
    uploadMock.mockRejectedValueOnce(new Error('network down'))
    mount()
    await flush()

    const file = new File(['ab'], 'shot.png', { type: 'image/png' })
    drop(file)
    await flush()

    const bar = document.querySelector('[data-testid^="attach-item-"]')
    expect(bar).not.toBeNull()
    expect(bar?.getAttribute('data-state')).toBe('error')
    expect(bar?.className).toContain('err')

    uploadMock.mockResolvedValueOnce({ id: 'att-2', mime: 'image/png', size: 2 })
    click('[data-testid^="attach-retry-"]')
    await flush()

    expect(uploadMock).toHaveBeenCalledTimes(2)
    expect(uploadMock.mock.calls[1]?.[0]).toBe(file)
    expect(document.querySelector('[data-testid^="attach-item-"]')).toBeNull()
    expect(document.querySelector('[data-testid="workspace-composer-drafts"]')?.textContent).toContain(
      'att-2'
    )
  })

  it('「+」按钮仍然在选择文件（拖拽没有顶掉原入口）', () => {
    mount()
    click('[data-testid="workspace-composer-attach"]')
    expect(document.querySelector('.tb-pop [role="menuitem"]')).not.toBeNull()
  })
})
