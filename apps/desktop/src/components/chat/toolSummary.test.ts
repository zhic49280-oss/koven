/**
 * P4-04b 工具调用聚合：一行统计的计数 / 时长必须来自真实字段。
 */

import { describe, expect, it } from 'vitest'
import { canonicalToolName, formatDuration, groupOfTool, networkToolLabelZh, summarizeToolRun } from './toolSummary'
import { ACTIVITY_KIND_BY_TOOL } from '@/types/swarm'
import type { ToolCallView } from './TranscriptFeed'

function call(name: string, payload: Record<string, unknown> = {}, index = 0): ToolCallView {
  return { key: `tool-${String(index)}`, name, status: 'done', payload }
}

describe('groupOfTool', () => {
  it('读 / 写 / 跑 / 查 / 其他 映射与 ACTIVITY_KIND_BY_TOOL 同源', () => {
    expect(groupOfTool('read_file')).toBe('read')
    expect(groupOfTool('list_dir')).toBe('read')
    expect(groupOfTool('git_inspect')).toBe('read')
    expect(groupOfTool('write_file')).toBe('write')
    expect(groupOfTool('edit_file')).toBe('write')
    expect(groupOfTool('delete_file')).toBe('write')
    expect(groupOfTool('run_command')).toBe('run')
    expect(groupOfTool('search_code')).toBe('search')
    expect(groupOfTool('web_fetch')).toBe('search')
    expect(groupOfTool('nope')).toBe('other')
  })
})

describe('summarizeToolRun', () => {
  it('按类别计数，0 次调用不出现，顺序固定 读→写→跑→查→其他', () => {
    const tools = [
      call('run_command'),
      call('read_file', {}, 1),
      call('read_file', {}, 2),
      call('write_file', {}, 3),
      call('mystery_tool', {}, 4),
    ]
    const run = summarizeToolRun(tools)
    expect(run.total).toBe(5)
    expect(run.groups).toEqual([
      { group: 'read', count: 2 },
      { group: 'write', count: 1 },
      { group: 'run', count: 1 },
      { group: 'other', count: 1 },
    ])
  })

  it('duration_ms 求和；没有该字段时 durationMs 为 null（不编造耗时）', () => {
    const withMs = summarizeToolRun([
      call('read_file', { duration_ms: 138_000 }, 0),
      call('run_command', { durationMs: 240 }, 1),
    ])
    expect(withMs.durationMs).toBe(138_240)

    expect(summarizeToolRun([call('read_file')]).durationMs).toBeNull()
    expect(summarizeToolRun([]).durationMs).toBeNull()
  })

  it('成对的 started_at / finished_at（Unix 秒）折算成毫秒跨度', () => {
    const run = summarizeToolRun([
      call('read_file', { started_at: 1_700_000_000, finished_at: 1_700_000_012 }, 0),
      call('write_file', { startedAt: 1_700_000_012, finishedAt: 1_700_000_016 }, 1),
    ])
    expect(run.durationMs).toBe(16_000)
  })

  it('空列表不产生类别', () => {
    expect(summarizeToolRun([])).toEqual({ total: 0, groups: [], durationMs: null })
  })
})

describe('formatDuration', () => {
  it('ms / s / m+s 三档，异常值返回空串', () => {
    expect(formatDuration(940)).toBe('940ms')
    expect(formatDuration(4_800)).toBe('4.8s')
    expect(formatDuration(18_000)).toBe('18s')
    expect(formatDuration(138_000)).toBe('2m18s')
    expect(formatDuration(-1)).toBe('')
    expect(formatDuration(Number.NaN)).toBe('')
  })
})

describe('web_extract 升级与 web_fetch 别名', () => {
  it('注册表不再含旧名，别名只在渲染层归一', () => {
    expect('web_fetch' in ACTIVITY_KIND_BY_TOOL).toBe(false)
    expect(canonicalToolName('web_fetch')).toBe('web_extract')
  })

  it('新名归到「查」，旧名折叠后同样归到「查」', () => {
    expect(groupOfTool('web_extract')).toBe('search')
    expect(canonicalToolName('web_fetch')).toBe('web_extract')
    expect(canonicalToolName('read_file')).toBe('read_file')
    expect(groupOfTool('web_fetch')).toBe('search')
  })

  it('搜索与提取用不同的中文名，旧名按新名取', () => {
    expect(networkToolLabelZh('web_search')).toBe('搜索网络')
    expect(networkToolLabelZh('web_extract')).toBe('网页提取')
    expect(networkToolLabelZh('web_fetch')).toBe('网页提取')
    expect(networkToolLabelZh('read_file')).toBeNull()
  })

  it('一行统计里三个联网调用合并成 查 3（不额外冒出「其他」）', () => {
    const run = summarizeToolRun([
      call('web_search'),
      call('web_extract', {}, 1),
      call('web_fetch', {}, 2),
    ])
    expect(run.groups).toEqual([{ group: 'search', count: 3 }])
  })
})
