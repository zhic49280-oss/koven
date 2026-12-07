/**
 * `/` 命令注册表：后端命令的真实执行路径（用量 / 模型 / 刷新 / 导出）。
 *
 * 这里只测 `run()` 的输入输出（纯函数 + 注入 API），不做 DOM 交互。
 */

import { describe, expect, it, vi } from 'vitest'
import { zhCN } from '@/i18n/locales/zh-CN'
import type { MessageKey } from '@/i18n/types'
import type {
  ModelsRefreshResult,
  ProviderModels,
  SessionCompactResult,
  SessionExportResult,
  SessionPruneResult,
  SessionUsage,
} from '@/api/chat'
import {
  parseModelsRefresh,
  parseSessionCompact,
  parseSessionExport,
  parseSessionPrune,
  parseSessionUsage,
} from '@/api/chat'
import {
  SLASH_COMMANDS,
  filterSlashCommands,
  findSlashCommand,
  formatCompact,
  formatModelList,
  formatPrune,
  formatRefreshResult,
  formatUsage,
  parseExportFormat,
  parseSlashCommand,
} from './slash'
import type {
  SlashApi,
  SlashCommandId,
  SlashCommandSpec,
  SlashContext,
  SlashResult,
  SlashTranslate,
} from './slash'

const t: SlashTranslate = (key: MessageKey, vars) => {
  let out: string = zhCN[key]
  for (const [name, value] of Object.entries(vars ?? {})) {
    out = out.replaceAll(`{${name}}`, String(value))
  }
  return out
}

const USAGE: SessionUsage = {
  context: {
    used_tokens: 12000,
    window: 128000,
    ratio: 0.09375,
    baseline: 'usage',
    anchored_at_seq: 4,
  },
  cache: { prompt_tokens: 1000, cached_tokens: 420, hit_ratio: 0.42 },
  speed: { completion_tokens: 200, latency_ms: 900, tokens_per_second: 13.24 },
  model: { provider: 'p1', model: 'gpt-4o' },
  updated_at: '2026-12-05T00:00:00Z',
  sources: { window: 'model_catalog', usage: 'llm_requests' },
}

const MODELS: ProviderModels = { provider_id: 'p1', models: ['gpt-4o', 'o3', 'gpt-4o-mini'] }

const REFRESH: ModelsRefreshResult = {
  updated: 5,
  providers: ['p1'],
  sources: ['endpoint'],
  errors: [],
}

const EXPORT: SessionExportResult = {
  path: '/exports/s1.jsonl',
  turns: 7,
  bytes: 2048,
  reason: '',
}

const COMPACT: SessionCompactResult = {
  ok: true,
  strategy: 'fold',
  before_tokens: 343000,
  after_tokens: 112000,
  before_ratio: 0.343,
  after_ratio: 0.112,
  folded_turns: 12,
  keep_recent_turns: 12,
  window: 1000000,
  window_source: 'model_catalog',
  handoff_used: false,
  baseline: null,
}

const PRUNE: SessionPruneResult = {
  ok: true,
  pruned_items: 8,
  pruned_chars: 24120,
  tokens_before: 112000,
  tokens_after: 88000,
  kept_recent_turns: 3,
  by_tool: { web_extract: 5, read_file: 3 },
  baseline: null,
}

const DEFAULT_API: SlashApi = {
  usage: () => Promise.resolve(USAGE),
  providerModels: () => Promise.resolve(MODELS),
  refresh: () => Promise.resolve(REFRESH),
  exportSession: () => Promise.resolve(EXPORT),
  compact: () => Promise.resolve(COMPACT),
  prune: () => Promise.resolve(PRUNE),
}

function makeCtx(overrides: Partial<SlashContext> = {}, api: Partial<SlashApi> = {}): SlashContext {
  return {
    arg: '',
    sessionId: 's1',
    t,
    runActive: false,
    modelOptions: [],
    currentProvider: { id: 'p1', name: 'Alpha' },
    selectModel: () => undefined,
    newChat: () => true,
    clearComposer: () => undefined,
    ...overrides,
    api: { ...DEFAULT_API, ...api },
  }
}

async function run(id: SlashCommandId, ctx: SlashContext): Promise<SlashResult> {
  const spec: SlashCommandSpec | null = findSlashCommand(id)
  if (spec === null) {
    throw new Error(`missing command ${id}`)
  }
  return spec.run(ctx)
}

describe('注册表结构', () => {
  it('十条命令都带 run()，菜单顺序固定', () => {
    expect(SLASH_COMMANDS.map((item) => item.id)).toEqual([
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
    for (const command of SLASH_COMMANDS) {
      expect(typeof command.run).toBe('function')
      expect(command.summaryKey.startsWith('composer.slash.')).toBe(true)
    }
  })

  it('/swarm invokes startSwarm handler with goal argument', async () => {
    const startSwarm = vi.fn().mockResolvedValue(true)
    const result = await run('swarm', makeCtx({ arg: 'ship feature', startSwarm }))
    expect(startSwarm).toHaveBeenCalledWith('ship feature')
    expect(result.ok).toBe(true)
  })

  it('不认识的 /xxx 仍然按普通消息发送（不吞输入）', () => {
    expect(parseSlashCommand('/hello')).toBeNull()
    expect(parseSlashCommand('/usage now')).toEqual({ id: 'usage', arg: 'now' })
    expect(filterSlashCommands('ex').map((item) => item.name)).toEqual(['export'])
  })
})

describe('/usage', () => {
  it('三项都来自接口：上下文 / 缓存 / 速度（紧凑数字）', async () => {
    const result = await run('usage', makeCtx())
    expect(result).toEqual({
      ok: true,
      message: '上下文 12k/128k (9%) · 缓存 42% · 13.2 t/s',
    })
  })

  it('估算基线给上下文数字加 ~', async () => {
    const usage: SessionUsage = {
      ...USAGE,
      context: { ...USAGE.context, baseline: 'estimated', used_tokens: 500 },
    }
    const result = await run('usage', makeCtx({}, { usage: () => Promise.resolve(usage) }))
    expect(result.message).toContain('上下文 ~500/128k')
  })

  it('窗口未知显示未知，不猜分母', async () => {
    const usage: SessionUsage = {
      ...USAGE,
      context: { ...USAGE.context, used_tokens: 500, window: null, ratio: null },
      sources: { window: 'unavailable', usage: 'llm_requests' },
    }
    const result = await run('usage', makeCtx({}, { usage: () => Promise.resolve(usage) }))
    expect(result.message).toContain('上下文 未知')
    expect(result.message).not.toContain('500/')
  })

  it('全部缺数据返回空串（状态行整体隐藏），不补 0', async () => {
    const empty: SessionUsage = {
      context: {
        used_tokens: null,
        window: null,
        ratio: null,
        baseline: null,
        anchored_at_seq: null,
      },
      cache: { prompt_tokens: null, cached_tokens: null, hit_ratio: null },
      speed: { completion_tokens: null, latency_ms: null, tokens_per_second: null },
      model: { provider: '', model: '' },
      updated_at: null,
      sources: { window: 'unavailable', usage: 'llm_requests' },
    }
    expect(formatUsage(empty, t)).toBe('')
  })

  it('404 标记 not_found（界面静默隐藏），不是「读取失败」', async () => {
    const notFound = Object.assign(new Error('missing'), { status: 404 })
    const result = await run('usage', makeCtx({}, { usage: () => Promise.reject(notFound) }))
    expect(result).toEqual({ ok: false, code: 'not_found', message: '' })
  })

  it('接口失败时给出可读原因，不抛异常', async () => {
    const result = await run(
      'usage',
      makeCtx({}, { usage: () => Promise.reject(new Error('HTTP 500')) })
    )
    expect(result.ok).toBe(false)
    expect(result.message).toBe('读取用量失败：HTTP 500。')
  })

  it('没有会话时直接提示，不发请求', async () => {
    const usage = vi.fn()
    const result = await run('usage', makeCtx({ sessionId: null }, { usage }))
    expect(result).toEqual({ ok: false, message: '先选择一个对话。' })
    expect(usage).not.toHaveBeenCalled()
  })
})

describe('/models', () => {
  it('列出当前供应商的模型', async () => {
    const result = await run('models', makeCtx())
    expect(result).toEqual({ ok: true, message: 'Alpha：gpt-4o、o3、gpt-4o-mini' })
  })

  it('超过 10 个只列前 10 个并报总数', () => {
    const many = Array.from({ length: 12 }, (_, index) => `m${String(index)}`)
    expect(formatModelList('Alpha', many, t)).toContain('（共 12 个）')
  })

  it('当前没有供应商时提示没有可用模型，不发请求', async () => {
    const providerModels = vi.fn()
    const result = await run('models', makeCtx({ currentProvider: null }, { providerModels }))
    expect(result).toEqual({ ok: true, message: '没有可用模型。' })
    expect(providerModels).not.toHaveBeenCalled()
  })

  it('接口失败给出可读原因', async () => {
    const result = await run(
      'models',
      makeCtx({}, { providerModels: () => Promise.reject(new Error('HTTP 400')) })
    )
    expect(result).toEqual({ ok: false, message: '读取模型失败：HTTP 400。' })
  })
})

describe('/refresh', () => {
  it('只显示更新条数', () => {
    expect(formatRefreshResult(REFRESH, t)).toEqual({ ok: true, message: '更新了 5 个模型。' })
  })

  it('有失败时显示失败 provider（去重），失败即 ok=false', () => {
    const result = formatRefreshResult(
      {
        ...REFRESH,
        updated: 0,
        errors: [
          { provider: 'p1', source: 'endpoint', reason: 'timeout' },
          { provider: 'p1', source: 'models-dev', reason: 'timeout' },
          { provider: 'p2', source: 'endpoint', reason: '401' },
        ],
      },
      t
    )
    expect(result).toEqual({ ok: false, message: '更新 0 个，失败：p1、p2。' })
  })

  it('一条都没动也没失败就直说', () => {
    expect(formatRefreshResult({ ...REFRESH, updated: 0 }, t)).toEqual({
      ok: true,
      message: '没有可更新的模型。',
    })
  })

  it('请求失败给出可读原因', async () => {
    const result = await run(
      'refresh',
      makeCtx({}, { refresh: () => Promise.reject(new Error('offline')) })
    )
    expect(result.ok).toBe(false)
    expect(result.message).toBe('刷新失败：offline。')
  })
})

describe('/export', () => {
  it('空参数默认 jsonl', async () => {
    const exportSession = vi.fn().mockResolvedValue(EXPORT)
    const result = await run('export', makeCtx({}, { exportSession }))
    expect(exportSession).toHaveBeenCalledWith('s1', 'jsonl')
    expect(result).toEqual({ ok: true, message: '导出 7 轮到 /exports/s1.jsonl。' })
  })

  it('md / JSONL（忽略大小写）都接受，其它值拒绝且不发请求', async () => {
    expect(parseExportFormat('md')).toBe('md')
    expect(parseExportFormat('JSONL')).toBe('jsonl')

    const exportSession = vi.fn()
    const result = await run('export', makeCtx({ arg: 'xml' }, { exportSession }))
    expect(result).toEqual({ ok: false, message: '用法：/export [jsonl|md]。' })
    expect(exportSession).not.toHaveBeenCalled()
  })

  it('no_turns 是正常空结果', async () => {
    const result = await run(
      'export',
      makeCtx({}, {
        exportSession: () =>
          Promise.resolve({ path: null, turns: 0, bytes: null, reason: 'no_turns' }),
      })
    )
    expect(result).toEqual({ ok: true, message: '没有可导出的对话。' })
  })

  it('404 提示导出暂不可用（接口未就绪）', async () => {
    const error = Object.assign(new Error('Not Found'), { status: 404 })
    const result = await run(
      'export',
      makeCtx({}, { exportSession: () => Promise.reject(error) })
    )
    expect(result).toEqual({ ok: false, message: '导出暂不可用。' })
  })

  it('其它失败给出可读原因', async () => {
    const result = await run(
      'export',
      makeCtx({}, { exportSession: () => Promise.reject(new Error('HTTP 500')) })
    )
    expect(result).toEqual({ ok: false, message: '导出失败：HTTP 500。' })
  })
})

describe('/new /clear /model 保留原行为', () => {
  it('/new 走上层入口，没有入口时如实提示', async () => {
    const newChat = vi.fn(() => true)
    expect(await run('new', makeCtx({ newChat }))).toEqual({ ok: true, message: '' })
    expect(newChat).toHaveBeenCalledTimes(1)

    const blocked = await run('new', makeCtx({ newChat: () => false }))
    expect(blocked).toEqual({ ok: false, message: '先添加一个文件夹。' })
  })

  it('/clear 清空草稿，不产生系统行', async () => {
    const clearComposer = vi.fn()
    expect(await run('clear', makeCtx({ clearComposer }))).toEqual({ ok: true, message: '' })
    expect(clearComposer).toHaveBeenCalledTimes(1)
  })

  it('/model 命中后写回选择并确认；未命中保留原有提示', async () => {
    const selectModel = vi.fn()
    const option = { providerId: 'p1', providerName: 'Alpha', model: 'gpt-4o' }
    const ok = await run(
      'model',
      makeCtx({ arg: 'gpt', modelOptions: [option], selectModel })
    )
    expect(selectModel).toHaveBeenCalledWith(option)
    expect(ok).toEqual({
      ok: true,
      message: '已更新显示为 gpt-4o：本会话的换模型还没有接通。',
    })

    const missing = await run('model', makeCtx({ arg: '', modelOptions: [option] }))
    expect(missing).toEqual({ ok: false, message: '用法：/model 模型名。' })
  })
})

describe('接口响应解析（按后端真实形状）', () => {
  it('models/refresh 的 providers / sources 是对象数组，解析出 id 与来源名', () => {
    const parsed = parseModelsRefresh({
      updated: 3,
      providers: [{ id: 'p1', updated: 3, errors: [], notes: [] }],
      sources: [{ source: 'models-dev', updated: 0, error: null }],
      errors: [{ provider: '', source: 'models-dev', reason: 'offline' }],
    })
    expect(parsed.providers).toEqual(['p1'])
    expect(parsed.sources).toEqual(['models-dev'])
    expect(parsed.errors[0]).toEqual({ provider: '', source: 'models-dev', reason: 'offline' })
  })

  it('顶层来源失败时失败项退回报来源名', () => {
    expect(
      formatRefreshResult(
        {
          updated: 0,
          providers: [],
          sources: [],
          errors: [{ provider: '', source: 'models-dev', reason: 'offline' }],
        },
        t
      )
    ).toEqual({ ok: false, message: '更新 0 个，失败：models-dev。' })
  })

  it('usage 缺字段一律 null；export 的 no_turns 不伪造路径', () => {
    const usage = parseSessionUsage({})
    expect(usage.context.used_tokens).toBeNull()
    expect(usage.cache.hit_ratio).toBeNull()
    expect(usage.speed.tokens_per_second).toBeNull()
    expect(parseSessionExport({ path: null, turns: 0, reason: 'no_turns' })).toEqual({
      path: null,
      turns: 0,
      bytes: null,
      reason: 'no_turns',
    })
  })
})

describe('/compact', () => {
  it('说清压缩前 / 压缩后 / 折叠轮数 / 保留轮数', async () => {
    expect(await run('compact', makeCtx())).toEqual({
      ok: true,
      message: '压缩前 343000 → 压缩后 112000，折叠 12 轮，保留 12 轮。',
    })
  })

  it('估算基线给两个用量数字都加 ~', () => {
    expect(formatCompact({ ...COMPACT, baseline: 'estimated' }, t)).toBe(
      '压缩前 ~343000 → 压缩后 ~112000，折叠 12 轮，保留 12 轮。'
    )
  })

  it('运行中不打断流式：直接提示等本轮结束，不发请求', async () => {
    const compact = vi.fn()
    const result = await run('compact', makeCtx({ runActive: true }, { compact }))
    expect(result).toEqual({ ok: false, message: '等本轮结束后再试。' })
    expect(compact).not.toHaveBeenCalled()
  })

  it('失败给出后端可读原因', async () => {
    const result = await run(
      'compact',
      makeCtx({}, { compact: () => Promise.reject(new Error('HTTP 409')) })
    )
    expect(result).toEqual({ ok: false, message: '压缩失败：HTTP 409。' })
  })

  it('后端 ok=false 不假装成功', async () => {
    const result = await run(
      'compact',
      makeCtx({}, { compact: () => Promise.resolve({ ...COMPACT, ok: false }) })
    )
    expect(result.ok).toBe(false)
    expect(result.message).toContain('压缩失败')
  })
})

describe('/prune', () => {
  it('显示裁剪条数与前后用量', async () => {
    expect(await run('prune', makeCtx())).toEqual({
      ok: true,
      message: '裁掉 8 段工具输出（24120 字），112000 → 88000。',
    })
  })

  it('pruned_items=0 说明原因，不显示已完成', () => {
    expect(formatPrune({ ...PRUNE, pruned_items: 0, pruned_chars: 0 }, t)).toBe(
      '最近 3 轮内没有可裁剪的工具输出。'
    )
  })

  it('估算基线给用量数字加 ~', () => {
    expect(formatPrune({ ...PRUNE, baseline: 'estimated' }, t)).toBe(
      '裁掉 8 段工具输出（24120 字），~112000 → ~88000。'
    )
  })

  it('运行中提示等本轮结束，不发请求', async () => {
    const prune = vi.fn()
    const result = await run('prune', makeCtx({ runActive: true }, { prune }))
    expect(result).toEqual({ ok: false, message: '等本轮结束后再试。' })
    expect(prune).not.toHaveBeenCalled()
  })

  it('失败给出后端可读原因', async () => {
    const result = await run(
      'prune',
      makeCtx({}, { prune: () => Promise.reject(new Error('HTTP 500')) })
    )
    expect(result).toEqual({ ok: false, message: '裁剪失败：HTTP 500。' })
  })
})

describe('compact / prune 响应解析', () => {
  it('真实字段齐全时按契约读取', () => {
    const compact = parseSessionCompact({
      ok: true,
      strategy: 'fold',
      before_tokens: 343000,
      after_tokens: 112000,
      folded_turns: 12,
      keep_recent_turns: 12,
      window: 1000000,
      window_source: 'model_catalog',
      handoff_used: false,
    })
    expect(compact.before_tokens).toBe(343000)
    expect(compact.strategy).toBe('fold')

    const prune = parseSessionPrune({
      ok: true,
      pruned_items: 8,
      pruned_chars: 24120,
      tokens_before: 112000,
      tokens_after: 88000,
      kept_recent_turns: 3,
      by_tool: { web_extract: 5, read_file: 3 },
    })
    expect(prune.by_tool).toEqual({ web_extract: 5, read_file: 3 })
    expect(prune.kept_recent_turns).toBe(3)
  })

  it('缺字段一律 null / 0，不编造结果', () => {
    const compact = parseSessionCompact({})
    expect(compact.ok).toBe(false)
    expect(compact.before_tokens).toBeNull()
    expect(compact.folded_turns).toBeNull()

    const prune = parseSessionPrune({})
    expect(prune.pruned_items).toBe(0)
    expect(prune.pruned_chars).toBeNull()
    expect(prune.by_tool).toEqual({})
  })
})
