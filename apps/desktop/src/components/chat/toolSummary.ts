/**
 * 工具调用聚合（P4-04b / UI_SPEC §5.1）。
 *
 * 中栏一条消息一轮的工具调用收敛成**一行**统计：「读 6 · 写 3 · 跑 2 · 2m18s」。
 * 规则：
 * - 只按 `tool_calls_json[].name` 真实归类，计数为 0 的类别不出现；
 * - 时长只在数据里真有 `duration_ms`（或成对的 `started_at`/`finished_at`）时给出，
 *   否则整段省略 —— 绝不编造耗时；
 * - 归类表与 `types/swarm.ts` 的 `ACTIVITY_KIND_BY_TOOL` 同源（读/写/跑/查）。
 */

import type { ToolCallView } from './TranscriptFeed'

export type ToolGroup = 'read' | 'write' | 'run' | 'search' | 'other'

/** 顺序即渲染顺序：读 → 写 → 跑 → 查 → 其他。 */
export const TOOL_GROUP_ORDER: readonly ToolGroup[] = ['read', 'write', 'run', 'search', 'other']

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
  web_fetch: 'search',
}

export interface ToolRunSummary {
  total: number
  /** 只含 count > 0 的类别，按 TOOL_GROUP_ORDER 排列。 */
  groups: Array<{ group: ToolGroup; count: number }>
  /** 真实耗时（毫秒）；数据里没有就是 null。 */
  durationMs: number | null
}

export function groupOfTool(name: string): ToolGroup {
  return GROUP_BY_TOOL[name] ?? 'other'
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
