// @vitest-environment jsdom
/**
 * S8 boundary states — the parts that must stay honest:
 *
 * 1. update actions with no channel behind them are disabled + `data-wired="false"`,
 *    and no version number appears unless the host supplies one;
 * 2. the device-code flow maps real `start`/`status` responses to the six states,
 *    including a real retry on network failure;
 * 3. an attachment upload failure keeps the file and retries it for real;
 * 4. bulk actions run one request per selected row and never claim success for a
 *    row that failed;
 * 5. the narrow preview switches the design's `data-w` breakpoint classes.
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import UpdateBoundary from './UpdateBoundary'
import AuthDeviceCodeBoundary, { authPhaseForState } from './AuthDeviceCodeBoundary'
import type { StartOauthFn, StatusOauthFn } from './AuthDeviceCodeBoundary'
import AttachDropBoundary from './AttachDropBoundary'
import BulkSessionsBoundary from './BulkSessionsBoundary'
import type { BulkActionFn, BulkSessionItem } from './BulkSessionsBoundary'
import NarrowViewportBoundary from './NarrowViewportBoundary'
import type { AttachmentRef } from '@/api/chat'
import type { OAuthStartRecord, OAuthStatusRecord } from '@/api/settings'

vi.mock('@/api/settings', () => ({
  startOauth: vi.fn(),
  fetchOauthStatus: vi.fn(),
}))
vi.mock('@/api/chat', () => ({
  uploadAttachment: vi.fn(),
}))
vi.mock('@/api/client', () => ({
  apiRequest: vi.fn(),
}))

let root: Root | null = null
let container: HTMLDivElement | null = null

function mount(node: ReactNode): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(<I18nProvider initialLocale="zh-CN">{node}</I18nProvider>)
  })
}

async function flush(): Promise<void> {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
}

function byId(id: string): HTMLElement {
  const element = document.querySelector<HTMLElement>(`[data-testid="${id}"]`)
  if (element === null) {
    throw new Error(`missing [data-testid="${id}"]`)
  }
  return element
}

function maybe(id: string): HTMLElement | null {
  return document.querySelector<HTMLElement>(`[data-testid="${id}"]`)
}

function clickId(id: string): void {
  act(() => {
    byId(id).click()
  })
}

function clickElement(element: HTMLElement): void {
  act(() => {
    element.click()
  })
}

function sizedFile(name: string, size: number, type = ''): File {
  const file = new File(['x'], name, { type })
  Object.defineProperty(file, 'size', { value: size })
  return file
}

function dropFiles(files: File[]): void {
  const zone = byId('attach-zone')
  const event = new Event('drop', { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'dataTransfer', { value: { files } })
  act(() => {
    zone.dispatchEvent(event)
  })
}

beforeEach(() => {
  window.localStorage.clear()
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

describe('UpdateBoundary', () => {
  it('keeps every update action disabled and unwired, without inventing a version', () => {
    mount(<UpdateBoundary phase="available" />)
    const trigger = byId('update-trigger')
    expect(trigger.textContent).toContain('有可用更新')
    expect(trigger.textContent).not.toMatch(/\d+\.\d+\.\d+/)

    clickElement(trigger)
    const view = byId('update-view') as HTMLButtonElement
    expect(view.disabled).toBe(true)
    expect(view.getAttribute('data-wired')).toBe('false')
    expect(maybe('update-install')).toBeNull()
  })

  it('shows a supplied version and only real download numbers', () => {
    mount(
      <UpdateBoundary
        phase="downloading"
        version="0.3.0"
        downloadedBytes={42.1 * 1024 * 1024}
        totalBytes={48.6 * 1024 * 1024}
      />
    )
    expect(byId('update-trigger').textContent).toContain('0.3.0')
    clickElement(byId('update-trigger'))
    const head = byId('update-head').textContent ?? ''
    expect(head).toContain('42.1 MB')
    expect(head).toContain('48.6 MB')
  })

  it('offers a retry for a failed install, still unwired', () => {
    mount(<UpdateBoundary phase="install-failed" />)
    clickElement(byId('update-trigger'))
    expect(byId('update-failed-hint').textContent).toBeTruthy()
    const retry = byId('update-install') as HTMLButtonElement
    expect(retry.textContent).toContain('重试安装')
    expect(retry.disabled).toBe(true)
    expect(retry.getAttribute('data-wired')).toBe('false')
  })
})

const START_RECORD: OAuthStartRecord = {
  provider: 'nous',
  label: 'Nous Portal',
  flow: 'device_code',
  state: 'pending',
  supported: true,
  provider_ready: true,
  user_code: 'K7QF-2184',
  verification_uri: 'portal.nousresearch.com/device',
  expires_in: 300,
  interval: 2,
  client_id: 'hermes-cli',
}

function statusRecord(state: string, message = ''): OAuthStatusRecord {
  return {
    provider: 'nous',
    label: 'Nous Portal',
    flow: 'device_code',
    state,
    supported: true,
    provider_ready: true,
    user_code: 'K7QF-2184',
    expires_in: 280,
    interval: 2,
    message,
  }
}

function mountAuth(start: StartOauthFn, status: StatusOauthFn): void {
  mount(
    <AuthDeviceCodeBoundary
      provider="nous"
      label="Nous Portal"
      riskNote="订阅登录会使用你现有的订阅。"
      start={start}
      status={status}
    />
  )
}

async function beginAuth(): Promise<void> {
  clickId('auth-ack')
  await flush()
  clickId('auth-start')
  await flush()
}

describe('AuthDeviceCodeBoundary', () => {
  it('maps backend states to the six boundary states', () => {
    expect(authPhaseForState('authorized')).toBe('success')
    expect(authPhaseForState('denied')).toBe('denied')
    expect(authPhaseForState('expired')).toBe('expired')
    expect(authPhaseForState('error')).toBe('denied')
    expect(authPhaseForState('pending')).toBe('pending')
  })

  it('shows the real device code, countdown and poll cadence while waiting', async () => {
    const start = vi.fn<StartOauthFn>().mockResolvedValue(START_RECORD)
    const status = vi.fn<StatusOauthFn>().mockResolvedValue(statusRecord('pending'))
    mountAuth(start, status)
    await beginAuth()

    expect(start).toHaveBeenCalledWith('nous', true)
    expect(byId('auth-pending')).toBeTruthy()
    expect(byId('auth-code').textContent).toBe('K7QF-2184')
    expect(byId('auth-countdown').textContent).toContain('4:40')
    expect(byId('auth-pending').textContent).toContain('client_id=hermes-cli')
    expect(byId('auth-pending').textContent).toContain('每 2 秒轮询一次')
  })

  it('only reports 已复制 after the clipboard write succeeds', async () => {
    const writeText = vi.fn<() => Promise<void>>().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    })
    const start = vi.fn<StartOauthFn>().mockResolvedValue(START_RECORD)
    const status = vi.fn<StatusOauthFn>().mockResolvedValue(statusRecord('pending'))
    mountAuth(start, status)
    await beginAuth()

    clickId('auth-copy')
    await flush()
    expect(writeText).toHaveBeenCalledWith('K7QF-2184')
    expect(byId('auth-chip').textContent).toContain('已复制')
  })

  it('shows denied with the backend message and a restart action', async () => {
    const start = vi.fn<StartOauthFn>().mockResolvedValue(START_RECORD)
    const status = vi
      .fn<StatusOauthFn>()
      .mockResolvedValue(statusRecord('denied', '你在授权页点了拒绝'))
    mountAuth(start, status)
    await beginAuth()
    await flush()

    expect(byId('auth-denied')).toBeTruthy()
    expect(byId('auth-chip').textContent).toContain('已拒绝')
    expect(byId('auth-error').textContent).toContain('你在授权页点了拒绝')
    expect(byId('auth-retry').textContent).toContain('重新发码')
  })

  it('reports expired when the backend says so', async () => {
    const start = vi.fn<StartOauthFn>().mockResolvedValue(START_RECORD)
    const status = vi.fn<StatusOauthFn>().mockResolvedValue(statusRecord('expired'))
    mountAuth(start, status)
    await beginAuth()
    await flush()

    expect(byId('auth-expired')).toBeTruthy()
    expect(byId('auth-chip').textContent).toContain('已过期')
  })

  it('shows a network failure with a real retry when start rejects', async () => {
    const start = vi
      .fn<StartOauthFn>()
      .mockRejectedValueOnce(new Error('connect ECONNREFUSED'))
      .mockResolvedValueOnce(START_RECORD)
    const status = vi.fn<StatusOauthFn>().mockResolvedValue(statusRecord('pending'))
    mountAuth(start, status)
    await beginAuth()

    expect(byId('auth-network-error')).toBeTruthy()
    expect(byId('auth-chip').textContent).toContain('网络失败')
    expect(byId('auth-error').textContent).toContain('connect ECONNREFUSED')

    clickId('auth-retry')
    await flush()
    expect(start).toHaveBeenCalledTimes(2)
    expect(byId('auth-pending')).toBeTruthy()
  })

  it('folds into success once status reports authorized', async () => {
    const start = vi.fn<StartOauthFn>().mockResolvedValue(START_RECORD)
    const status = vi.fn<StatusOauthFn>().mockResolvedValue(statusRecord('authorized'))
    mountAuth(start, status)
    await beginAuth()
    await flush()

    expect(byId('auth-success')).toBeTruthy()
    expect(byId('auth-chip').textContent).toContain('已授权')
  })
})

const UPLOAD_REF: AttachmentRef = { id: 'att-1', mime: 'image/png', size: 184 * 1024 }

describe('AttachDropBoundary', () => {
  it('rejects unsupported types and oversize files without uploading them', async () => {
    const upload = vi.fn().mockResolvedValue(UPLOAD_REF)
    mount(
      <AttachDropBoundary projectId="p1" sessionId="s1" upload={upload} />
    )
    dropFiles([sizedFile('movie.mp4', 1024, 'video/mp4'), sizedFile('dump.zip', 26 * 1024 * 1024)])
    await flush()

    expect(maybe('attach-item-att-1')?.getAttribute('data-state')).toBe('illegal')
    expect(maybe('attach-item-att-2')?.getAttribute('data-state')).toBe('too-large')
    expect(byId('attach-list').textContent).toContain('不支持的类型')
    expect(byId('attach-list').textContent).toContain('超过 25 MB')
    expect(upload).not.toHaveBeenCalled()
  })

  it('keeps a failed upload and retries it against the real uploader', async () => {
    const upload = vi
      .fn()
      .mockRejectedValueOnce(new Error('上传服务不可用'))
      .mockResolvedValueOnce(UPLOAD_REF)
    mount(<AttachDropBoundary projectId="p1" sessionId="s1" upload={upload} />)

    dropFiles([sizedFile('schema.png', 184 * 1024, 'image/png')])
    await flush()

    const failed = byId('attach-list').querySelector<HTMLElement>('.att')
    expect(failed?.getAttribute('data-state')).toBe('error')
    expect(failed?.textContent).toContain('上传失败')
    expect(upload).toHaveBeenCalledTimes(1)

    clickId('attach-retry-att-1')
    await flush()

    const done = byId('attach-list').querySelector<HTMLElement>('.att')
    expect(done?.getAttribute('data-state')).toBe('done')
    expect(done?.textContent).toContain('184 KB')
    expect(upload).toHaveBeenCalledTimes(2)
  })

  it('stops at the per-turn file limit', async () => {
    const upload = vi.fn().mockResolvedValue(UPLOAD_REF)
    mount(<AttachDropBoundary projectId="p1" sessionId="s1" upload={upload} maxCount={1} />)
    dropFiles([sizedFile('a.md', 10), sizedFile('b.md', 10)])
    await flush()

    expect(byId('attach-limit').textContent).toContain('本轮最多 1 个')
    expect(byId('attach-list').querySelectorAll('.att')).toHaveLength(1)
  })
})

const BULK_ITEMS: BulkSessionItem[] = [
  { id: 'a', title: '会话存储并发写', meta: '今天 09:58' },
  { id: 'b', title: '登录流程重构', meta: '昨天 21:10' },
  { id: 'c', title: '文档同步 3 个页面', meta: '周一 14:32' },
  { id: 'd', title: '支付网关迁移 · 运行中', meta: '10:04', running: true },
]

describe('BulkSessionsBoundary', () => {
  it('runs one delete per selected row, after a confirmation for 3+', async () => {
    const del = vi.fn<BulkActionFn>().mockResolvedValue(undefined)
    mount(<BulkSessionsBoundary items={BULK_ITEMS} deleteOne={del} />)

    clickId('bulk-enter')
    clickId('bulk-row-a')
    clickId('bulk-row-b')
    clickId('bulk-row-c')
    expect(byId('bulk-count').textContent).toContain('已选 3 项')

    clickId('bulk-delete')
    expect(byId('bulk-confirm')).toBeTruthy()
    expect(byId('bulk-confirm').textContent).toContain('删除 3 项？')

    clickId('bulk-confirm-yes')
    await flush()

    expect(del.mock.calls.map((call) => call[0])).toEqual(['a', 'b', 'c'])
    expect(maybe('bulk-row-a')).toBeNull()
    expect(maybe('bulk-row-b')).toBeNull()
    expect(maybe('bulk-row-c')).toBeNull()
    expect(byId('bulk-notice').textContent).toContain('已删除 3 项')
  })

  it('never selects a running session', () => {
    mount(<BulkSessionsBoundary items={BULK_ITEMS} />)
    clickId('bulk-enter')
    clickId('bulk-row-d')
    expect(byId('bulk-count').textContent).toContain('已选 0 项')
    expect(byId('bulk-running-hint').textContent).toContain('1 项运行中')
  })

  it('keeps a failed row and reports the error instead of claiming success', async () => {
    const del = vi.fn<BulkActionFn>().mockRejectedValueOnce(new Error('会话仍被占用'))
    mount(<BulkSessionsBoundary items={[{ id: 'a', title: '会话存储并发写', meta: '今天' }]} deleteOne={del} />)

    clickId('bulk-enter')
    clickId('bulk-row-a')
    clickId('bulk-delete')
    await flush()

    expect(maybe('bulk-row-a')).not.toBeNull()
    expect(byId('bulk-error').textContent).toContain('1 项没有完成')
    expect(byId('bulk-error').textContent).toContain('会话仍被占用')
    expect(maybe('bulk-notice')).toBeNull()
  })

  it('archives sequentially through the per-session callback', async () => {
    const archive = vi.fn<BulkActionFn>().mockResolvedValue(undefined)
    mount(<BulkSessionsBoundary items={BULK_ITEMS.slice(0, 2)} archiveOne={archive} />)

    clickId('bulk-enter')
    clickId('bulk-row-a')
    clickId('bulk-row-b')
    clickId('bulk-archive')
    await flush()

    expect(archive.mock.calls.map((call) => call[0])).toEqual(['a', 'b'])
    expect(byId('bulk-notice').textContent).toContain('已归档 2 项')
  })
})

describe('NarrowViewportBoundary', () => {
  it('switches the design breakpoint classes between 1440 / 1200 / 820', () => {
    mount(<NarrowViewportBoundary initialWidth={1440} />)
    const frame = (): HTMLElement => byId('narrow-frame')

    expect(frame().className).toContain('vp-frame')
    expect(frame().getAttribute('data-w')).toBe('1440')
    expect(byId('narrow-1440').getAttribute('aria-pressed')).toBe('true')

    clickId('narrow-1200')
    expect(frame().getAttribute('data-w')).toBe('1200')
    expect(byId('narrow-1200').getAttribute('aria-pressed')).toBe('true')
    expect(byId('narrow-1440').getAttribute('aria-pressed')).toBe('false')
    expect(byId('narrow-note').textContent).toContain('现场收进抽屉')

    clickId('narrow-820')
    expect(frame().getAttribute('data-w')).toBe('820')
    expect(frame().querySelector('.vpf-nav')).not.toBeNull()
    expect(frame().querySelector('.vpf-rail')).not.toBeNull()
    expect(byId('narrow-note').textContent).toContain('项目栏并进图标条')
    expect(frame().querySelectorAll('.vpf-item')).toHaveLength(6)
  })
})
