/**
 * B-B4：渲染层崩溃日志的格式、脱敏与桥调用。
 *
 * 纯 node 环境：用 `vi.stubGlobal('window', ...)` 造一个最小桥，不启动 Electron。
 */

import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  formatCrashLogLine,
  sanitizeCrashEntry,
} from '../../shared/crashLog'
import { reportCrash } from '@/crashLog'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('crash log entry', () => {
  it('只保留可落盘字段，时间戳规范为 ISO', () => {
    const entry = sanitizeCrashEntry(
      {
        kind: 'uncaught-error',
        message: 'boom',
        stack: 'Error: boom\n    at x',
        source: 'http://localhost/app.js',
        line: 12,
        column: 7,
        ignored: 'nope',
      },
      new Date('2026-12-04T01:02:03Z')
    )

    expect(entry).toEqual({
      timestamp: '2026-12-04T01:02:03.000Z',
      kind: 'uncaught-error',
      message: 'boom',
      stack: 'Error: boom at x',
      source: 'http://localhost/app.js',
      line: 12,
      column: 7,
    })
    expect(entry).not.toHaveProperty('ignored')
  })

  it('缺少 kind 或正文时不写空条目', () => {
    expect(sanitizeCrashEntry({ message: 'boom' })).toBeNull()
    expect(sanitizeCrashEntry({ kind: 'uncaught-error' })).toBeNull()
    expect(formatCrashLogLine(null)).toBeNull()
  })

  it('错误消息/堆栈里的密钥在落盘前被替换', () => {
    const line = formatCrashLogLine(
      {
        kind: 'unhandled-rejection',
        message: 'fetch failed api_key=***',
        stack: 'Authorization: Bearer bearer-secret-1234 https://user:pass@example.com',
      },
      new Date('2026-12-04T01:02:03Z')
    )

    expect(line).not.toBeNull()
    expect(line).not.toContain('***')
    expect(line).not.toContain('bearer-secret-1234')
    expect(line).not.toContain('user:pass')
    expect(line).toContain('[REDACTED]')
  })
})

describe('reportCrash', () => {
  it('交给 preload 桥，而不是自己联网或抛错', async () => {
    const calls: unknown[] = []
    const writeCrashLog = vi.fn(async (entry: unknown) => {
      calls.push(entry)
      return true
    })
    vi.stubGlobal('window', { ds: { writeCrashLog } })

    reportCrash({ kind: 'uncaught-error', message: 'boom', stack: 'Error: boom' })
    await Promise.resolve()

    expect(writeCrashLog).toHaveBeenCalledTimes(1)
    expect(calls[0]).toMatchObject({
      kind: 'uncaught-error',
      message: 'boom',
    })
  })

  it('桥失败不会产生未处理拒绝', async () => {
    const writeCrashLog = vi.fn(async () => {
      throw new Error('disk full')
    })
    vi.stubGlobal('window', { ds: { writeCrashLog } })

    expect(() => {
      reportCrash({ kind: 'uncaught-error', message: 'boom' })
    }).not.toThrow()
    await Promise.resolve()
    await Promise.resolve()
    expect(writeCrashLog).toHaveBeenCalledTimes(1)
  })

  it('没有桥时只走控制台，不改变错误传播', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    vi.stubGlobal('window', {})

    expect(() => {
      reportCrash({ kind: 'uncaught-error', message: 'boom' })
    }).not.toThrow()
    expect(spy).toHaveBeenCalled()
  })
})
