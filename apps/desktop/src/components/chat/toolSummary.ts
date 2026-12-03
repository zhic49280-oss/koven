/**
 * 工具调用聚合（P4-04b / UI_SPEC §5.1）。
 *
 * 中栏一条消息一轮的工具调用收敛成**一行**统计：「读 6 · 写 3 · 跑 2 · 2m18s」。
 * 规则：
 * - 只按 `tool_calls_json[].name` 真实归类，计数为 0 的类别不出现；
 * - 时长只在数据里真有 `duration_ms`（或成对的 `started_at`/`finished_at`）时给出，
 *   否则整段省略 —— 绝不编造耗时；
 * - 归类表与 `types/swarm.ts` 的 `ACTIVITY_KIND_BY_TOOL` 同源（读/写/跑/查）；
 *   联网工具已从 `web_fetch` 升级为 `web_extract`，老会话里的旧名按别名折叠，见 `TOOL_ALIASES`。
 */

import type { ToolCallView } from './TranscriptFeed'

export type ToolGroup = 'read' | 'write' | 'run' | 'search' | 'other'

/** 顺序即渲染顺序：读 → 写 → 跑 → 查 → 其他。 */
export const TOOL_GROUP_ORDER: readonly ToolGroup[] = ['read', 'write', 'run', 'search', 'other']

/**
 * 工具名别名：后端把 `web_fetch` 升级成 `web_extract` 之后，历史会话里仍然是旧名。
 * 归类与取名前先折叠成新名，两边都能认。
 */
const TOOL_ALIASES: Readonly<Record<string, string>> = {
  web_fetch: 'web_extract',
}

/** 把历史工具名折叠成当前名（没有别名就原样返回）。 */
export function canonicalToolName(name: string): string {
  return TOOL_ALIASES[name] ?? name
}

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
  // 旧名 web_fetch 由 TOOL_ALIASES 折叠到这里，表里只留当前名。
  web_extract: 'search',
}

/**
 * 两个联网工具的用户语言名。前端标签表原先只有 `web_fetch`，升级成 `web_extract` 后
 * 会掉到「执行工具」兜底文案；这里把「搜索网络」与「提取网页」分开，别把抓取/打开
 * 这类实现动作直接摆给用户。其余工具名仍由 i18n 的 `tools.*` 提供。
 */
export const NETWORK_TOOL_LABELS_ZH: Readonly<Record<string, string>> = {
  web_search: '搜索网络',
  web_extract: '提取网页',
}

/** 联网工具的中文名；旧名 `web_fetch` 按 `web_extract` 取，非联网工具返回 null。 */
export function networkToolLabelZh(name: string): string | null {
  return NETWORK_TOOL_LABELS_ZH[canonicalToolName(name)] ?? null
}

export interface ToolRunSummary {
  total: number
  /** 只含 count > 0 的类别，按 TOOL_GROUP_ORDER 排列。 */
  groups: Array<{ group: ToolGroup; count: number }>
  /** 真实耗时（毫秒）；数据里没有就是 null。 */
  durationMs: number | null
}

export function groupOfTool(name: string): ToolGroup {
  return GROUP_BY_TOOL[canonicalToolName(name)] ?? 'other'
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
