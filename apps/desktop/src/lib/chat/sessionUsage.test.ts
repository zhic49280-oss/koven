/**
 * 用量状态行的纯格式化（规划 C2 / I.5）：8 种 null 组合必须如实反映，
 * 不补 0、不猜窗口、不显示 NaN。
 */

import { describe, expect, it } from 'vitest'
import { zhCN } from '@/i18n/locales/zh-CN'
import type { MessageKey } from '@/i18n/types'
import type { SessionUsage } from '@/api/chat'
import {
  formatCount,
  formatLatency,
  formatTokenCount,
  formatUpdatedAt,
  formatUsageLine,
  usageDetailRows,
  usageParts,
} from './sessionUsage'
import type { UsageTranslate } from './sessionUsage'

const t: UsageTranslate = (key: MessageKey, vars) => {
  let out: string = zhCN[key]
  for (const [name, value] of Object.entries(vars ?? {})) {
    out = out.replaceAll(`{${name}}`, String(value))
  }
  return out
}

function usage(overrides: Partial<SessionUsage> = {}): SessionUsage {
  return {
    context: {
      used_tokens: 335000,
      window: 1000000,
      ratio: 0.335,
      baseline: 'usage',
      anchored_at_seq: 42,
    },
    cache: { prompt_tokens: 12000, cached_tokens: 12000, hit_ratio: 1 },
    speed: { completion_tokens: 640, latency_ms: 10000, tokens_per_second: 64 },
    model: { provider: 'xiaomi', model: 'mimo-v2.6-flash' },
    updated_at: '2026-12-05T12:30:00+08:00',
    sources: { window: 'model_catalog', usage: 'llm_requests' },
    ...overrides,
  }
}

describe('数字格式', () => {
  it('<1000 原样，>=1000 用 k，>=1e6 用 M', () => {
    expect(formatTokenCount(999)).toBe('999')
    expect(formatTokenCount(1500)).toBe('1.5k')
    expect(formatTokenCount(335000)).toBe('335k')
    expect(formatTokenCount(1000000)).toBe('1M')
    expect(formatTokenCount(1250000)).toBe('1.3M')
  })

  it('详情用精确千分位，速度/耗时去尾零', () => {
    expect(formatCount(12000)).toBe('12,000')
    expect(formatLatency(900)).toBe('900ms')
    expect(formatLatency(10000)).toBe('10s')
    expect(formatUpdatedAt('2026-12-05T12:30:00+08:00')).toBe('2026-12-05 12:30')
    expect(formatUpdatedAt('not-a-date')).toBe('not-a-date')
  })
})

describe('formatUsageLine 的 null 规则', () => {
  it('完整数据：模型名 · 上下文 · 缓存 · 速度', () => {
    expect(formatUsageLine(usage(), '小米 MiMo', t)).toBe(
      '小米 MiMo · 上下文 335k/1M (34%) · 缓存 100% · 64 t/s'
    )
  })

  it('1) used_tokens=null → 整段上下文隐藏，不显示 0/0', () => {
    const line = formatUsageLine(
      usage({ context: { ...usage().context, used_tokens: null, ratio: null } }),
      'M',
      t
    )
    expect(line).toBe('M · 缓存 100% · 64 t/s')
    expect(line).not.toContain('上下文')
    expect(line).not.toContain('0/')
  })

  it('2) window=null → 上下文 未知（不加分母）', () => {
    const line = formatUsageLine(
      usage({
        context: { ...usage().context, window: null, ratio: null },
        sources: { window: 'unavailable', usage: 'llm_requests' },
      }),
      'M',
      t
    )
    expect(line).toContain('上下文 未知')
    expect(line).not.toContain('/1M')
    expect(line).not.toContain('335k/')
  })

  it('3) baseline=estimated → 数字前加 ~（窗口仍是真实值）', () => {
    const line = formatUsageLine(
      usage({ context: { ...usage().context, baseline: 'estimated', used_tokens: 500 } }),
      'M',
      t
    )
    expect(line).toContain('上下文 ~500/1M')
  })

  it('4) hit_ratio=null → 缓存段隐藏（不是 0%）', () => {
    const line = formatUsageLine(
      usage({ cache: { prompt_tokens: 12000, cached_tokens: 0, hit_ratio: null } }),
      'M',
      t
    )
    expect(line).not.toContain('缓存')
    expect(line).toContain('64 t/s')
  })

  it('5) hit_ratio=0 且 prompt>0 → 缓存 0%（真 0 如实显示）', () => {
    const line = formatUsageLine(
      usage({ cache: { prompt_tokens: 12000, cached_tokens: 0, hit_ratio: 0 } }),
      'M',
      t
    )
    expect(line).toContain('缓存 0%')
  })

  it('6) tokens_per_second=null → 速度段隐藏', () => {
    const line = formatUsageLine(
      usage({ speed: { completion_tokens: 640, latency_ms: 10000, tokens_per_second: null } }),
      'M',
      t
    )
    expect(line).not.toContain('t/s')
    expect(line).toContain('缓存 100%')
  })

  it('7) 全部 null → 返回空串（状态行整体不渲染）', () => {
    const empty = usage({
      context: {
        used_tokens: null,
        window: null,
        ratio: null,
        baseline: null,
        anchored_at_seq: null,
      },
      cache: { prompt_tokens: null, cached_tokens: null, hit_ratio: null },
      speed: { completion_tokens: null, latency_ms: null, tokens_per_second: null },
      sources: { window: 'unavailable', usage: 'llm_requests' },
    })
    expect(formatUsageLine(empty, 'M', t)).toBe('')
    expect(usageParts(empty, t)).toEqual([])
    expect(formatUsageLine(null, 'M', t)).toBe('')
  })

  it('没有模型名时只输出数据段，任何组合都不出现 NaN / undefined / null', () => {
    expect(formatUsageLine(usage(), '', t)).toBe('上下文 335k/1M (34%) · 缓存 100% · 64 t/s')
    const weird = usage({
      context: { ...usage().context, ratio: null },
      cache: { prompt_tokens: null, cached_tokens: null, hit_ratio: 0.5 },
      speed: { completion_tokens: null, latency_ms: null, tokens_per_second: 0 },
    })
    const line = formatUsageLine(weird, 'M', t)
    expect(line).toBe('M · 上下文 335k/1M (34%) · 缓存 50% · 0 t/s')
    for (const bad of ['NaN', 'undefined', 'null']) {
      expect(line).not.toContain(bad)
    }
  })
})

describe('详情行', () => {
  it('窗口未知时注明「模型窗口不在目录中」', () => {
    const rows = usageDetailRows(
      usage({
        context: { ...usage().context, window: null, ratio: null },
        sources: { window: 'unavailable', usage: 'llm_requests' },
      }),
      t
    )
    expect(rows.find((row) => row.key === 'context')?.value).toBe('未知')
    expect(rows.find((row) => row.key === 'window')?.value).toBe('模型窗口不在目录中')
  })

  it('明细：输入 / 缓存 / 输出 / 耗时 / 上次调用 / 更新于 / 来源', () => {
    const rows = usageDetailRows(usage(), t)
    const byKey = new Map(rows.map((row) => [row.key, row.value]))
    expect(byKey.get('context')).toBe('335,000/1,000,000 (34%)')
    expect(byKey.get('prompt')).toBe('12,000')
    expect(byKey.get('cached')).toBe('12,000')
    expect(byKey.get('completion')).toBe('640')
    expect(byKey.get('latency')).toBe('10s')
    expect(byKey.get('model')).toBe('xiaomi · mimo-v2.6-flash')
    expect(byKey.get('updated')).toBe('2026-12-05 12:30')
    expect(byKey.get('sources')).toBe('模型目录 · 调用记录')
  })

  it('没有数据时没有行可展示', () => {
    expect(usageDetailRows(null, t)).toEqual([])
  })
})
