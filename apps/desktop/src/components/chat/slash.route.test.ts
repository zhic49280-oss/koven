/**
 * 命令结果分流（规划 E3）：`/usage` 不再打日志，改变上下文的命令出 toast，
 * 失败才是错误输出，404 静默。
 */

import { describe, expect, it } from 'vitest'
import { zhCN } from '@/i18n/locales/zh-CN'
import type { MessageKey } from '@/i18n/types'
import { routeSlashResult } from './slash'
import type { SlashTranslate } from './slash'

const t: SlashTranslate = (key: MessageKey, vars) => {
  let out: string = zhCN[key]
  for (const [name, value] of Object.entries(vars ?? {})) {
    out = out.replaceAll(`{${name}}`, String(value))
  }
  return out
}

describe('routeSlashResult', () => {
  it('/usage 成功走结构化通道，不打印文本', () => {
    expect(routeSlashResult('usage', { ok: true, message: '上下文 335k/1M (34%)' }, t)).toEqual({
      channel: 'usage',
      text: '',
    })
  })

  it('/compact /prune 成功出 toast，并保留前后数字', () => {
    const compact = routeSlashResult(
      'compact',
      { ok: true, message: '压缩前 343000 → 压缩后 112000，折叠 12 轮，保留 12 轮。' },
      t
    )
    expect(compact?.channel).toBe('toast')
    expect(compact?.text).toContain('压缩前 343000')
    expect(compact?.text).toContain('压缩后 112000')

    const prune = routeSlashResult('prune', { ok: true, message: '裁掉 8 段工具输出。' }, t)
    expect(prune).toEqual({ channel: 'toast', text: '裁掉 8 段工具输出。' })
  })

  it('瞬时命令：有文本用文本，没文本给一句确认', () => {
    expect(routeSlashResult('model', { ok: true, message: '已切换到 gpt-4o。' }, t)).toEqual({
      channel: 'toast',
      text: '已切换到 gpt-4o。',
    })
    expect(routeSlashResult('new', { ok: true, message: '' }, t)).toEqual({
      channel: 'toast',
      text: '已新建对话',
    })
    expect(routeSlashResult('clear', { ok: true, message: '' }, t)).toEqual({
      channel: 'toast',
      text: '已清空输入',
    })
  })

  it('失败走错误通道并带原因', () => {
    expect(
      routeSlashResult('compact', { ok: false, message: '压缩失败：等本轮结束后再试。' }, t)
    ).toEqual({ channel: 'error', text: '压缩失败：等本轮结束后再试。' })
  })

  it('空原因不静默失败：至少说「无详情」', () => {
    expect(routeSlashResult('models', { ok: false, message: '' }, t)).toEqual({
      channel: 'error',
      text: '无详情',
    })
  })

  it('404（会话还没有用量）静默，不弹失败', () => {
    expect(routeSlashResult('usage', { ok: false, code: 'not_found', message: '' }, t)).toBeNull()
  })
})
