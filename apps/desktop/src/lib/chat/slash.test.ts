/**
 * 输入框 `/` 命令的纯函数（P5）：菜单何时弹、前缀过滤、发送前识别、模型名解析。
 * SSR 单测点不了键盘，所以把规则放在这里直接断言。
 */

import { describe, expect, it } from 'vitest'
import {
  SLASH_COMMANDS,
  filterSlashCommands,
  moveSlashIndex,
  parseSlashCommand,
  resolveModelOption,
  slashQuery,
} from './slash'
import type { SlashModelOption } from './slash'

describe('slashQuery', () => {
  it('输入 `/` 展开全部命令，输入前缀按前缀过滤', () => {
    expect(slashQuery('/')).toBe('')
    expect(slashQuery('/mo')).toBe('mo')
    expect(slashQuery('/MODEL')).toBe('model')
  })

  it('普通文本、带参数的命令行、多行文本都不弹菜单', () => {
    expect(slashQuery('你好')).toBeNull()
    expect(slashQuery('/model gpt-4o')).toBeNull()
    expect(slashQuery('/new\nsecond line')).toBeNull()
    expect(slashQuery(' /new')).toBeNull()
  })
})

describe('filterSlashCommands', () => {
  it('空 query 列出全部命令，前缀命中只剩一条', () => {
    expect(filterSlashCommands('').map((item) => item.name)).toEqual([
      'new',
      'model',
      'clear',
      'usage',
      'models',
      'refresh',
      'export',
      'compact',
      'prune',
      'swarm',
    ])
    expect(filterSlashCommands('cl').map((item) => item.name)).toEqual(['clear'])
    expect(filterSlashCommands('zzz')).toEqual([])
  })

  it('列表与注册表一致，参数型命令标记 needsArg', () => {
    expect(SLASH_COMMANDS.map((item) => `/${item.name}`)).toEqual([
      '/new',
      '/model',
      '/clear',
      '/usage',
      '/models',
      '/refresh',
      '/export',
      '/compact',
      '/prune',
      '/swarm',
    ])
    expect(SLASH_COMMANDS.find((item) => item.id === 'model')?.needsArg).toBe(true)
    expect(SLASH_COMMANDS.find((item) => item.id === 'export')?.needsArg).toBe(true)
    expect(SLASH_COMMANDS.find((item) => item.id === 'usage')?.needsArg).toBe(false)
  })
})

describe('parseSlashCommand', () => {
  it('识别已知命令与参数', () => {
    expect(parseSlashCommand('/new')).toEqual({ id: 'new', arg: '' })
    expect(parseSlashCommand(' /clear ')).toEqual({ id: 'clear', arg: '' })
    expect(parseSlashCommand('/model gpt-4o')).toEqual({ id: 'model', arg: 'gpt-4o' })
    expect(parseSlashCommand('/MODEL  qwen-max ')).toEqual({ id: 'model', arg: 'qwen-max' })
  })

  it('不认识或不以 / 开头的输入不拦截（按普通消息发送）', () => {
    expect(parseSlashCommand('/hello')).toBeNull()
    expect(parseSlashCommand('/')).toBeNull()
    expect(parseSlashCommand('hi /new')).toBeNull()
    expect(parseSlashCommand('路径/文件名')).toBeNull()
  })
})

describe('moveSlashIndex', () => {
  it('上下键循环移动，空列表始终 0', () => {
    expect(moveSlashIndex(0, 1, 3)).toBe(1)
    expect(moveSlashIndex(2, 1, 3)).toBe(0)
    expect(moveSlashIndex(0, -1, 3)).toBe(2)
    expect(moveSlashIndex(0, 1, 0)).toBe(0)
  })
})

describe('resolveModelOption', () => {
  const OPTIONS: SlashModelOption[] = [
    { providerId: 'p1', providerName: 'Alpha', model: 'gpt-4o' },
    { providerId: 'p1', providerName: 'Alpha', model: 'gpt-4o-mini' },
    { providerId: 'p2', providerName: 'Beta', model: 'claude-3' },
  ]

  it('精确匹配（忽略大小写）优先', () => {
    expect(resolveModelOption(OPTIONS, 'GPT-4O')).toEqual({ ok: true, option: OPTIONS[0] })
    expect(resolveModelOption(OPTIONS, 'claude-3')).toEqual({ ok: true, option: OPTIONS[2] })
  })

  it('唯一子串可以命中；多义时要求写全名；没命中如实报 unknown', () => {
    expect(resolveModelOption(OPTIONS, 'claude')).toEqual({ ok: true, option: OPTIONS[2] })
    expect(resolveModelOption(OPTIONS, 'gpt-4o')).toEqual({ ok: true, option: OPTIONS[0] })
    expect(resolveModelOption(OPTIONS, 'gp')).toEqual({ ok: false, reason: 'ambiguous' })
    expect(resolveModelOption(OPTIONS, 'llama')).toEqual({ ok: false, reason: 'unknown' })
    expect(resolveModelOption(OPTIONS, '  ')).toEqual({ ok: false, reason: 'missing' })
  })
})
