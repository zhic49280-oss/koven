/** B-B4：主进程 crash 日志路径与后端数据根一致，且落盘为脱敏 JSONL。 */

import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'

import { appendRendererCrashLog, resolveLogsDir } from '../../electron/crash_log'

const dirs: string[] = []

afterEach(() => {
  for (const dir of dirs.splice(0)) {
    rmSync(dir, { recursive: true, force: true })
  }
})

describe('resolveLogsDir', () => {
  it('DEV_SWARM_HOME 优先，与后端 AppPaths 的 logs/ 对齐', () => {
    expect(resolveLogsDir({ env: { DEV_SWARM_HOME: 'D:/koven-home' } })).toBe(
      join('D:/koven-home', 'logs')
    )
  })

  it('没有覆盖时按 LOCALAPPDATA → XDG → home 回退', () => {
    expect(resolveLogsDir({ env: { LOCALAPPDATA: 'C:/Users/x/AppData/Local' } })).toBe(
      join('C:/Users/x/AppData/Local', 'Koven', 'logs')
    )
    expect(resolveLogsDir({ env: { XDG_DATA_HOME: '/home/x/.local/share' }, home: '/home/x' })).toBe(
      join('/home/x/.local/share', 'Koven', 'logs')
    )
    expect(resolveLogsDir({ env: {}, home: '/home/x' })).toBe(
      join('/home/x', 'AppData', 'Local', 'Koven', 'logs')
    )
  })
})

describe('appendRendererCrashLog', () => {
  it('追加一条 JSONL，密钥已脱敏且不联网', () => {
    const root = mkdtempSync(join(tmpdir(), 'koven-crash-'))
    dirs.push(root)

    const ok = appendRendererCrashLog(
      {
        kind: 'uncaught-error',
        message: 'boom api_key=***',
        stack: 'Bearer bearer-secret-1234',
        line: 3,
      },
      { env: { DEV_SWARM_HOME: root }, now: new Date('2026-12-04T01:02:03Z') }
    )

    expect(ok).toBe(true)
    const raw = readFileSync(join(root, 'logs', 'renderer-crash.log'), 'utf8')
    expect(raw.endsWith('\n')).toBe(true)
    expect(raw).not.toContain('***')
    expect(raw).not.toContain('bearer-secret-1234')
    const entry = JSON.parse(raw.trim())
    expect(entry).toMatchObject({
      timestamp: '2026-12-04T01:02:03.000Z',
      kind: 'uncaught-error',
      line: 3,
    })
  })

  it('非法条目返回 false，不写空行', () => {
    const root = mkdtempSync(join(tmpdir(), 'koven-crash-'))
    dirs.push(root)
    expect(appendRendererCrashLog({ kind: 'uncaught-error' }, { env: { DEV_SWARM_HOME: root } })).toBe(
      false
    )
  })
})
