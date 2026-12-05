/**
 * 工具调用聚合（P4-04b / UI_SPEC §5.1）。
 *
 * 中栏一条消息一轮的工具调用收敛成**一行**统计：「读 6 · 写 3 · 跑 2 · 2m18s」。
 * 规则：
 * - 只按 `tool_calls_json[].name` 真实归类，计数为 0 的类别不出现；
 * - 时长只在数据里真有 `duration_ms`（或成对的 `started_at`/`finished_at`）时给出，
 *   否则整段省略 —— 绝不编造耗时；
 * - 归类表与 `types/swarm.ts` 的 `ACTIVITY_KIND_BY_TOOL` 同源（读/写/跑/查）；
 *   联网工具已从 `web_fetch` 升级为 `web_extract`，老会话里的旧名由
 *   `types/swarm.ts` 的 `TOOL_NAME_ALIASES` 折叠，见 `canonicalToolName`。
 */

import type { ToolCallView } from './TranscriptFeed'
import type { MessageKey } from '@/i18n/types'
import { canonicalToolName } from '@/types/swarm'

// 历史别名表放在 types/swarm.ts（渲染层共用）；这里转出保持既有调用方可用。
export { canonicalToolName } from '@/types/swarm'

export type ToolGroup = 'read' | 'write' | 'run' | 'orchestrate' | 'search' | 'other'

/** 顺序即渲染顺序：读 → 写 → 跑 → 调度 → 查 → 其他。 */
export const TOOL_GROUP_ORDER: readonly ToolGroup[] = [
  'read',
  'write',
  'run',
  'orchestrate',
  'search',
  'other',
]

const GROUP_BY_TOOL: Record<string, ToolGroup> = {
  read_file: 'read',
  list_dir: 'read',
  git_inspect: 'read',
  write_file: 'write',
  edit_file: 'write',
  delete_file: 'write',
  run_command: 'run',
  search_code: 'search',
  web_search: 'search',
  // 旧名 web_fetch 由 canonicalToolName 折叠到这里，表里只留当前名。
  web_extract: 'search',
}

/**
 * 协作编排工具的统一前缀（`koven_init_run` / `koven_lock_contract` /
 * `koven_dispatch_wave` / `koven_advance` …）。
 *
 * 按前缀归类而不是逐个登记：后端加一个 `koven_*` 工具时这里不用改，
 * 否则每加一个工具折叠行就会掉进「其它」。
 */
export function isOrchestrateTool(name: string): boolean {
  return canonicalToolName(name).startsWith('koven_')
}

export interface ToolRunSummary {
  total: number
  /** 只含 count > 0 的类别，按 TOOL_GROUP_ORDER 排列。 */
  groups: Array<{ group: ToolGroup; count: number }>
  /** 真实耗时（毫秒）；数据里没有就是 null。 */
  durationMs: number | null
}

export function groupOfTool(name: string): ToolGroup {
  if (isOrchestrateTool(name)) {
    return 'orchestrate'
  }
  return GROUP_BY_TOOL[canonicalToolName(name)] ?? 'other'
}

/** Brand labels for the search engines the backend can report. */
const SEARCH_ENGINE_LABELS: Record<string, string> = {
  tavily: 'Tavily',
  brave: 'Brave',
  exa: 'Exa',
  firecrawl: 'Firecrawl',
  builtin: 'Builtin',
  browser: 'Browser',
}

/** Wrappers under which a tool result's `meta` object may be nested. */
const META_WRAPPERS = ['result', 'output', 'data', 'response'] as const

export interface SearchEngineBadge {
  /** Display label for the source that actually returned results. */
  engine: string
  degraded: boolean
  /** Number of failed stages before the hit; `null` when the data cannot tell. */
  levels: number | null
}

/**
 * Locate the `meta` object carrying the real search trace.
 *
 * Accepted shapes: `payload.meta`, `payload.result.meta`, `payload.output.meta`,
 * ... and the payload itself. A candidate only counts when it names a source,
 * so unrelated `source`/`degraded` fields cannot be misread as a search badge.
 */
function searchMetaOf(payload: Record<string, unknown>): Record<string, unknown> | null {
  const candidates: unknown[] = [payload.meta]
  for (const wrapper of META_WRAPPERS) {
    const nested = payload[wrapper]
    if (isRecord(nested)) {
      candidates.push(nested.meta, nested)
    }
  }
  candidates.push(payload)
  for (const candidate of candidates) {
    if (!isRecord(candidate)) {
      continue
    }
    const used = typeof candidate.used_source === 'string' ? candidate.used_source.trim() : ''
    const fallback = typeof candidate.source === 'string' ? candidate.source.trim() : ''
    if (used === '' && fallback === '') {
      continue
    }
    return candidate
  }
  return null
}

/**
 * Engine badge for a `web_search` row: `Brave` / `Brave · 降 1 级`.
 *
 * Returns `null` when the payload carries no search meta, so the row falls back
 * to the plain tool name instead of inventing a source.
 */
export function searchEngineBadge(payload: Record<string, unknown>): SearchEngineBadge | null {
  const meta = searchMetaOf(payload)
  if (meta === null) {
    return null
  }
  const used = typeof meta.used_source === 'string' ? meta.used_source.trim() : ''
  const fallback = typeof meta.source === 'string' ? meta.source.trim() : ''
  const id = (used !== '' ? used : fallback).toLowerCase()
  if (id === '') {
    return null
  }
  const degraded = meta.degraded === true
  let levels: number | null = null
  if (degraded) {
    if (Array.isArray(meta.attempt_details)) {
      let failed = 0
      for (const item of meta.attempt_details) {
        if (isRecord(item) && item.status === 'failed') {
          failed += 1
        }
      }
      levels = failed > 0 ? failed : null
    } else if (Array.isArray(meta.failures)) {
      const failed = meta.failures.filter((item) => isRecord(item)).length
      levels = failed > 0 ? failed : null
    }
  }
  return {
    engine: SEARCH_ENGINE_LABELS[id] ?? id,
    degraded,
    levels,
  }
}

/** 参数可能被后端包在这些字段里；找不到时退回顶层字段。 */
const PARAM_WRAPPERS = ['args', 'input', 'params', 'parameters', 'arguments'] as const

/** 逐条明细里「结果首行」的候选字段，按可信度排序。 */
const RESULT_KEYS = [
  'result',
  'output',
  'stdout',
  'stderr',
  'content',
  'message',
  'error',
  'summary',
  'text',
  'response',
] as const

/** 这些字段是工具调用的元数据 / 结果，不能当成参数再展示一遍。 */
const NON_PARAM_KEYS: ReadonlySet<string> = new Set([
  'kind',
  'name',
  'tool_name',
  'tool',
  'id',
  'call_id',
  'tool_call_id',
  'status',
  'state',
  'duration_ms',
  'durationMs',
  'started_at',
  'finished_at',
  'startedAt',
  'finishedAt',
  'created_at',
  'updated_at',
  'meta',
  'data',
  'results',
  'ok',
  'success',
  ...RESULT_KEYS,
])

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function clip(text: string, maxLength: number): string {
  return text.length > maxLength ? `${text.slice(0, Math.max(1, maxLength - 1))}…` : text
}

/** 单值压成一行；对象用 JSON，数组逐项拼接；空值返回空串（调用方据此省略整段）。 */
function compactValue(value: unknown): string {
  if (typeof value === 'string') {
    return value.replace(/\s+/g, ' ').trim()
  }
  if (typeof value === 'number') {
    return Number.isFinite(value) ? String(value) : ''
  }
  if (typeof value === 'boolean') {
    return value ? 'true' : 'false'
  }
  if (Array.isArray(value)) {
    return value
      .map((item) => compactValue(item))
      .filter((item) => item.length > 0)
      .join(', ')
  }
  if (isRecord(value)) {
    try {
      return JSON.stringify(value)
    } catch {
      return ''
    }
  }
  return ''
}

/**
 * 参数摘要：`path=a.py · cmd=pytest -q`。
 * 只取真实存在的字段（最多 3 个），没有参数就是空串，绝不补占位。
 */
export function toolParamsSummary(payload: Record<string, unknown>, maxLength = 96): string {
  let source: Record<string, unknown> = payload
  for (const wrapper of PARAM_WRAPPERS) {
    const nested = payload[wrapper]
    if (isRecord(nested)) {
      source = nested
      break
    }
  }

  const pairs: string[] = []
  for (const [key, value] of Object.entries(source)) {
    if (NON_PARAM_KEYS.has(key)) {
      continue
    }
    const text = compactValue(value)
    if (text.length === 0) {
      continue
    }
    pairs.push(`${key}=${text}`)
    if (pairs.length >= 3) {
      break
    }
  }
  return clip(pairs.join(' · '), maxLength)
}

/** 从任意结果结构里找第一段可读文本；找不到返回空串。 */
function firstReadableText(value: unknown, depth = 0): string {
  if (depth > 3 || value === null || value === undefined) {
    return ''
  }
  if (typeof value === 'string') {
    return value
  }
  if (typeof value === 'number') {
    return Number.isFinite(value) ? String(value) : ''
  }
  if (typeof value === 'boolean') {
    return String(value)
  }
  if (Array.isArray(value)) {
    for (const item of value) {
      const text = firstReadableText(item, depth + 1)
      if (text.trim().length > 0) {
        return text
      }
    }
    return ''
  }
  if (isRecord(value)) {
    for (const key of ['text', 'content', 'output', 'stdout', 'message', 'error', 'summary', 'result', 'data']) {
      if (key in value) {
        const text = firstReadableText(value[key], depth + 1)
        if (text.trim().length > 0) {
          return text
        }
      }
    }
    for (const item of Object.values(value)) {
      const text = firstReadableText(item, depth + 1)
      if (text.trim().length > 0) {
        return text
      }
    }
  }
  return ''
}

/**
 * 结果首行：优先 `result/output/stdout/error...`，取第一段非空文本的第一行。
 * 没有结果字段时返回空串（明细行不渲染结果段，不造假）。
 */
export function toolResultFirstLine(payload: Record<string, unknown>, maxLength = 140): string {
  for (const key of RESULT_KEYS) {
    if (!(key in payload)) {
      continue
    }
    const text = firstReadableText(payload[key])
    const line = text
      .split(/\r?\n/)
      .map((item) => item.replace(/\s+/g, ' ').trim())
      .find((item) => item.length > 0)
    if (line !== undefined) {
      return clip(line, maxLength)
    }
  }
  return ''
}

/** 单次调用的耗时（毫秒）：优先 `duration_ms`，否则用成对起止时间；没有就 null。 */
export function toolDurationMs(payload: Record<string, unknown>): number | null {
  const explicit = singleDuration(payload)
  if (explicit !== null) {
    return explicit
  }
  const span = spanOf(payload)
  if (span !== null && span.end >= span.start) {
    return span.end - span.start
  }
  return null
}

/**
 * 「会改动工作区」的工具：写 / 改 / 删文件，以及跑命令（命令也可能写文件）。
 * 只有这几类才属于「停止后文件已保留」需要提醒的写操作；读、查、联网不算。
 */
export const WORKSPACE_WRITE_TOOLS: ReadonlySet<string> = new Set([
  'write_file',
  'edit_file',
  'delete_file',
  'run_command',
])

/** 工具名是否为工作区写操作（未知 / 空名一律 false，不猜）。 */
export function isWorkspaceWriteTool(name: string): boolean {
  return WORKSPACE_WRITE_TOOLS.has(canonicalToolName(name))
}

/** `tool_calls_json` 行的工具名：兼容后端 `name` 与旧名 `tool_name` / `tool`。 */
export function toolNameOf(row: Record<string, unknown>): string {
  for (const key of ['name', 'tool_name', 'tool']) {
    const value = row[key]
    if (typeof value === 'string' && value.trim().length > 0) {
      return value.trim()
    }
  }
  return ''
}

/** 后端时间戳是 Unix 秒（float），渲染层是毫秒；与 sidebar/format.ts 同一套判定。 */
function toMillis(value: number): number {
  return value > 0 && value < 1_000_000_000_000 ? value * 1000 : value
}

function numberFrom(row: Record<string, unknown>, keys: readonly string[]): number | null {
  for (const key of keys) {
    const value = row[key]
    if (typeof value === 'number' && Number.isFinite(value)) {
      return value
    }
  }
  return null
}

function singleDuration(row: Record<string, unknown>): number | null {
  const ms = numberFrom(row, ['duration_ms', 'durationMs'])
  return ms !== null && ms >= 0 ? ms : null
}

function spanOf(row: Record<string, unknown>): { start: number; end: number } | null {
  const start = numberFrom(row, ['started_at', 'startedAt'])
  const end = numberFrom(row, ['finished_at', 'finishedAt', 'ended_at', 'endedAt'])
  if (start === null || end === null) {
    return null
  }
  return { start: toMillis(start), end: toMillis(end) }
}

export function summarizeToolRun(calls: readonly ToolCallView[]): ToolRunSummary {
  const counts = new Map<ToolGroup, number>()
  let explicitMs = 0
  let hasExplicitMs = false
  let spanStart: number | null = null
  let spanEnd: number | null = null

  for (const call of calls) {
    const group = groupOfTool(call.name)
    counts.set(group, (counts.get(group) ?? 0) + 1)

    const ms = singleDuration(call.payload)
    if (ms !== null) {
      explicitMs += ms
      hasExplicitMs = true
      continue
    }
    const span = spanOf(call.payload)
    if (span !== null && span.end >= span.start) {
      spanStart = spanStart === null ? span.start : Math.min(spanStart, span.start)
      spanEnd = spanEnd === null ? span.end : Math.max(spanEnd, span.end)
    }
  }

  const groups = TOOL_GROUP_ORDER.filter((group) => (counts.get(group) ?? 0) > 0).map((group) => ({
    group,
    count: counts.get(group) ?? 0,
  }))

  const durationMs = hasExplicitMs
    ? explicitMs
    : spanStart !== null && spanEnd !== null && spanEnd > spanStart
      ? spanEnd - spanStart
      : null

  return { total: calls.length, groups, durationMs }
}

/** 分组 → 单行动词文案；只用于渲染一行统计，不参与归类。 */
const GROUP_LABEL_KEYS: Record<ToolGroup, MessageKey> = {
  read: 'chat.toolGroup.read',
  write: 'chat.toolGroup.write',
  run: 'chat.toolGroup.run',
  orchestrate: 'chat.toolGroup.orchestrate',
  search: 'chat.toolGroup.search',
  other: 'chat.toolGroup.other',
}

export type ToolLabel = (key: MessageKey, vars?: Record<string, string | number>) => string

/**
 * 一行工具统计：`读 2 · 写 1 · 跑 1 · 3.4s`。
 * 顺序固定 TOOL_GROUP_ORDER；count=0 的组不出现；`durationMs=null` 时整段不含耗时。
 * 空调用返回空串（调用方显示「暂无工具调用」，不显示 `0`）。
 */
export function summarizeToolRunText(run: ToolRunSummary, t: ToolLabel): string {
  const parts = run.groups.map((item) => t(GROUP_LABEL_KEYS[item.group], { n: item.count }))
  if (run.durationMs !== null) {
    const duration = formatDuration(run.durationMs)
    if (duration.length > 0) {
      parts.push(duration)
    }
  }
  return parts.join(' · ')
}

/** `2m18s` / `18.4s` / `940ms`；负值或非有限值返回空串（调用方据此省略）。 */
export function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) {
    return ''
  }
  if (ms < 1000) {
    return `${String(Math.round(ms))}ms`
  }
  if (ms < 60_000) {
    const seconds = Math.round(ms / 100) / 10
    return `${String(seconds)}s`
  }
  const minutes = Math.floor(ms / 60_000)
  const seconds = Math.round((ms % 60_000) / 1000)
  return `${String(minutes)}m${String(seconds)}s`
}
