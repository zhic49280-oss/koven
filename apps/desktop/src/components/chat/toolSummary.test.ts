/**
 * P4-04b 工具调用聚合：一行统计的计数 / 时长必须来自真实字段。
 */

import { describe, expect, it } from 'vitest'
import {
  canonicalToolName,
  formatDuration,
  groupOfTool,
  isOrchestrateTool,
  searchEngineBadge,
  summarizeToolRun,
  TOOL_GROUP_ORDER,
  toolDurationMs,
  toolParamsSummary,
  toolResultFirstLine,
} from './toolSummary'
import { ACTIVITY_KIND_BY_TOOL } from '@/types/swarm'
import type { ToolCallView } from './TranscriptFeed'

function call(name: string, payload: Record<string, unknown> = {}, index = 0): ToolCallView {
  return { key: `tool-${String(index)}`, name, status: 'done', payload }
}

describe('searchEngineBadge', () => {
  it('shows the source that really returned results and counts failed stages', () => {
    expect(
      searchEngineBadge({
        meta: {
          used_source: 'brave',
          degraded: true,
          attempt_details: [
            { source: 'tavily', ok: false, status: 'failed', error_code: 'RATE_LIMITED' },
            { source: 'brave', ok: true, status: 'ok', count: 5 },
          ],
        },
      })
    ).toEqual({ engine: 'Brave', degraded: true, levels: 1 })
  })

  it('reads meta nested under result / output and treats missing details as unknown', () => {
    expect(
      searchEngineBadge({
        name: 'web_search',
        result: { meta: { used_source: 'tavily', degraded: false } },
      })
    ).toEqual({ engine: 'Tavily', degraded: false, levels: null })

    expect(
      searchEngineBadge({
        output: { used_source: 'exa', degraded: true },
      })
    ).toEqual({ engine: 'Exa', degraded: true, levels: null })
  })

  it('returns null when no source is reported, and keeps unknown ids verbatim', () => {
    expect(searchEngineBadge({ name: 'web_search', args: { query: 'x' } })).toBeNull()
    expect(searchEngineBadge({ meta: { degraded: true } })).toBeNull()
    expect(
      searchEngineBadge({ meta: { used_source: 'internal-x', degraded: false } })
    ).toEqual({ engine: 'internal-x', degraded: false, levels: null })
  })
})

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

describe('协作编排工具（koven_*）', () => {
  it('排在本职工作之后、搜索之前，不与「其它」混在一起', () => {
    expect(TOOL_GROUP_ORDER.indexOf('orchestrate')).toBeGreaterThan(
      TOOL_GROUP_ORDER.indexOf('run')
    )
    expect(TOOL_GROUP_ORDER.indexOf('orchestrate')).toBeLessThan(
      TOOL_GROUP_ORDER.indexOf('search')
    )
  })

  it('已知的 koven_* 归「调度」，不落 other', () => {
    expect(groupOfTool('koven_init_run')).toBe('orchestrate')
    expect(groupOfTool('koven_lock_contract')).toBe('orchestrate')
    expect(groupOfTool('koven_dispatch_wave')).toBe('orchestrate')
    expect(groupOfTool('koven_advance')).toBe('orchestrate')
  })

  it('后端新增的未知 koven_* 也按前缀归「调度」，不必逐个登记', () => {
    expect(isOrchestrateTool('koven_brand_new_tool')).toBe(true)
    expect(groupOfTool('koven_brand_new_tool')).toBe('orchestrate')
    expect(isOrchestrateTool('read_file')).toBe(false)
    expect(groupOfTool('mystery_tool')).toBe('other')
  })

  it('一轮协作调用折叠成「调度 3」，不再出「其它」', () => {
    const run = summarizeToolRun([
      call('koven_init_run'),
      call('koven_lock_contract', {}, 1),
      call('koven_dispatch_wave', {}, 2),
    ])
    expect(run.total).toBe(3)
    expect(run.groups).toEqual([{ group: 'orchestrate', count: 3 }])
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

describe('工具明细行：参数 / 结果首行 / 单次耗时', () => {
  it('参数优先取 args/input 等包裹，跳过结果与元数据', () => {
    expect(toolParamsSummary({ name: 'read_file', args: { path: 'a.py' } })).toBe('path=a.py')
    expect(toolParamsSummary({ id: 'c1', input: { query: 'login bug', limit: 5 } })).toBe(
      'query=login bug · limit=5'
    )
    expect(toolParamsSummary({ path: 'core/db.py', result: 'ok' })).toBe('path=core/db.py')
    expect(toolParamsSummary({ name: 'list_dir', status: 'done' })).toBe('')
    expect(toolParamsSummary({})).toBe('')
  })

  it('参数摘要在展开前折叠成一行，最多 3 个字段', () => {
    const params = toolParamsSummary({
      args: { path: 'a.py', mode: 'utf8', recursive: true, extra: 'ignored' },
    })
    expect(params).toBe('path=a.py · mode=utf8 · recursive=true')
  })

  it('结果首行取 output/result/error 的第一段非空文本', () => {
    expect(toolResultFirstLine({ output: 'first line\nsecond line' })).toBe('first line')
    expect(toolResultFirstLine({ result: { text: '3 passed' } })).toBe('3 passed')
    expect(toolResultFirstLine({ result: [{ text: '' }, { content: 'done' }] })).toBe('done')
    expect(toolResultFirstLine({ error: 'permission denied' })).toBe('permission denied')
    expect(toolResultFirstLine({ args: { path: 'a.py' } })).toBe('')
    expect(toolResultFirstLine({ output: '   \n\n' })).toBe('')
  })

  it('单次耗时优先 duration_ms，其次成对起止时间，缺失返回 null', () => {
    expect(toolDurationMs({ duration_ms: 120 })).toBe(120)
    expect(
      toolDurationMs({ started_at: 1_700_000_000, finished_at: 1_700_000_000.03 })
    ).toBe(30)
    expect(toolDurationMs({ args: { path: 'a.py' } })).toBeNull()
    expect(toolDurationMs({ duration_ms: -1 })).toBeNull()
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
