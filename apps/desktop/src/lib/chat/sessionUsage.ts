/**
 * 会话用量的**纯格式化**（组件不直接 fetch，也不在这里读网络）。
 *
 * 规则来自规划 C2：后端 null 一律不补 0，也不猜窗口：
 * - `used_tokens=null` → 不渲染上下文段（不是 `0/0`）；
 * - `window=null` → `上下文 未知`（不加分母）；
 * - `baseline=estimated` → 数字前加 `~`；
 * - `hit_ratio=null` → 不渲染缓存段（不是 `0%`）；`hit_ratio=0` 是真 0，照实显示；
 * - `tokens_per_second=null` → 不渲染速度段；
 * - 全部缺数据 → 返回空串，由调用方整行隐藏。
 *
 * 模型名由调用方传入（输入区当前选择），**不**取 `usage.model`：
 * 那条只代表上一次真实调用，显示在详情弹层里。
 */

import type { MessageKey } from '@/i18n/types'
import type { SessionUsage } from '@/api/chat'

export type UsageTranslate = (key: MessageKey, vars?: Record<string, string | number>) => string

/** 段与段之间的分隔符；和 i18n 保持一致（中英都是 `·`）。 */
export const USAGE_SEPARATOR = ' · '

/** 去掉 `toFixed` 留下的 `.0`：`64.0` → `64`。 */
function trimFixed(value: number, digits: number): string {
  const fixed = value.toFixed(digits)
  return fixed.endsWith('.0') ? fixed.slice(0, -2) : fixed
}

/**
 * 紧凑数字：`<1000` 原样，`>=1000` 用 `k`，`>=1e6` 用 `M`。
 * 例：`999` → `999`；`1500` → `1.5k`；`335000` → `335k`；`1000000` → `1M`。
 */
export function formatTokenCount(value: number): string {
  const abs = Math.abs(value)
  if (abs < 1000) {
    return String(Math.round(value))
  }
  if (abs < 1_000_000) {
    return `${trimFixed(value / 1000, 1)}k`
  }
  return `${trimFixed(value / 1_000_000, 1)}M`
}

/** 详情里的精确数字：`12000` → `12,000`（不缩写成 12k）。 */
export function formatCount(value: number): string {
  return String(Math.round(value)).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

/** 耗时：`>=1000ms` 换成秒，`900` → `900ms`，`10000` → `10s`。 */
export function formatLatency(ms: number): string {
  return ms >= 1000 ? `${trimFixed(ms / 1000, 1)}s` : `${Math.round(ms)}ms`
}

/** `updated_at` 只保留到分钟：`2026-12-05T12:30:00+08:00` → `2026-12-05 12:30`。 */
export function formatUpdatedAt(value: string): string {
  const match = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/.exec(value)
  return match === null ? value : `${match[1]} ${match[2]}`
}

function percent(value: number): string {
  return `${String(Math.round(value * 100))}%`
}

/**
 * 状态行的分段（不含模型名）：上下文 / 缓存 / 速度。
 * 数据缺失的段整段不出现，绝不落成 `0` 或 `NaN`。
 */
export function usageParts(usage: SessionUsage, t: UsageTranslate): string[] {
  const parts: string[] = []
  const context = usage.context
  if (context.used_tokens !== null) {
    if (context.window === null || context.window <= 0) {
      parts.push(t('composer.usage.contextUnknown'))
    } else {
      const estimated = context.baseline === 'estimated'
      const ratio =
        context.ratio !== null && Number.isFinite(context.ratio)
          ? context.ratio
          : context.used_tokens / context.window
      parts.push(
        t('composer.usage.context', {
          used: `${estimated ? '~' : ''}${formatTokenCount(context.used_tokens)}`,
          window: formatTokenCount(context.window),
          percent: percent(ratio),
        })
      )
    }
  }

  const hit = usage.cache.hit_ratio
  if (hit !== null && Number.isFinite(hit)) {
    parts.push(t('composer.usage.cache', { percent: percent(hit) }))
  }

  const speed = usage.speed.tokens_per_second
  if (speed !== null && Number.isFinite(speed)) {
    parts.push(t('composer.usage.speed', { speed: trimFixed(speed, 1) }))
  }

  return parts
}

/**
 * 一行状态：`小米 MiMo · 上下文 335k/1M (32%) · 缓存 100% · 64 t/s`。
 * 全部缺数据（新会话）时返回空串，调用方整行不渲染。
 */
export function formatUsageLine(
  usage: SessionUsage | null,
  modelName: string,
  t: UsageTranslate
): string {
  if (usage === null) {
    return ''
  }
  const parts = usageParts(usage, t)
  if (parts.length === 0) {
    return ''
  }
  const name = modelName.trim()
  return (name.length > 0 ? [name, ...parts] : parts).join(USAGE_SEPARATOR)
}

/** 详情弹层的一行；`key` 只用于 `data-testid`，不展示。 */
export interface UsageDetailRow {
  key: string
  label: string
  value: string
}

/** 后端来源标识 → 用户能看懂的说法；没登记的原样显示，不编含义。 */
const SOURCE_KEYS: Record<string, MessageKey> = {
  model_catalog: 'composer.usage.source.catalogue',
  llm_requests: 'composer.usage.source.calls',
  unavailable: 'composer.usage.source.unavailable',
}

function sourceLabel(value: string, t: UsageTranslate): string {
  const key = SOURCE_KEYS[value.trim()]
  return key === undefined ? value : t(key)
}

/**
 * 详情弹层的数据行：上下文 / 输入 / 缓存命中 / 输出 / 耗时 / 上次调用 / 更新于 / 来源。
 * 每一行只在后端真的有值（或必须说明“未知”）时出现。
 */
export function usageDetailRows(usage: SessionUsage | null, t: UsageTranslate): UsageDetailRow[] {
  if (usage === null) {
    return []
  }
  const rows: UsageDetailRow[] = []
  const context = usage.context
  if (context.used_tokens === null) {
    if (context.window === null) {
      rows.push({
        key: 'window',
        label: t('composer.usage.detail.context'),
        value: t('composer.usage.detail.windowMissing'),
      })
    }
  } else if (context.window === null || context.window <= 0) {
    rows.push({
      key: 'context',
      label: t('composer.usage.detail.context'),
      value: t('composer.usage.detail.unknownValue'),
    })
    rows.push({
      key: 'window',
      label: t('composer.usage.detail.window'),
      value: t('composer.usage.detail.windowMissing'),
    })
  } else {
    const ratio =
      context.ratio !== null && Number.isFinite(context.ratio)
        ? context.ratio
        : context.used_tokens / context.window
    rows.push({
      key: 'context',
      label: t('composer.usage.detail.context'),
      value: t('composer.usage.detail.contextValue', {
        used: `${context.baseline === 'estimated' ? '~' : ''}${formatCount(context.used_tokens)}`,
        window: formatCount(context.window),
        percent: percent(ratio),
      }),
    })
  }
  if (usage.cache.prompt_tokens !== null) {
    rows.push({
      key: 'prompt',
      label: t('composer.usage.detail.prompt'),
      value: formatCount(usage.cache.prompt_tokens),
    })
  }
  if (usage.cache.cached_tokens !== null) {
    rows.push({
      key: 'cached',
      label: t('composer.usage.detail.cached'),
      value: formatCount(usage.cache.cached_tokens),
    })
  }
  if (usage.speed.completion_tokens !== null) {
    rows.push({
      key: 'completion',
      label: t('composer.usage.detail.completion'),
      value: formatCount(usage.speed.completion_tokens),
    })
  }
  if (usage.speed.latency_ms !== null) {
    rows.push({
      key: 'latency',
      label: t('composer.usage.detail.latency'),
      value: formatLatency(usage.speed.latency_ms),
    })
  }
  if (usage.model.model.trim().length > 0) {
    const provider = usage.model.provider.trim()
    rows.push({
      key: 'model',
      label: t('composer.usage.detail.lastCall'),
      value: provider.length > 0 ? `${provider}${USAGE_SEPARATOR}${usage.model.model}` : usage.model.model,
    })
  }
  if (usage.updated_at !== null) {
    rows.push({
      key: 'updated',
      label: t('composer.usage.detail.updated'),
      value: formatUpdatedAt(usage.updated_at),
    })
  }
  rows.push({
    key: 'sources',
    label: t('composer.usage.detail.sources'),
    value: [sourceLabel(usage.sources.window, t), sourceLabel(usage.sources.usage, t)].join(
      USAGE_SEPARATOR
    ),
  })
  return rows
}
