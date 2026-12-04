/**
 * 输入框 `/` 命令（最小三命令：`/new`、`/model <name>`、`/clear`）。
 *
 * 规则集中在这里，组件只负责画菜单和把结果交回上层：
 * - 只有**以 `/` 开头的单行**文本才算命令输入；命令名之后出现空格即进入参数阶段，
 *   补全菜单收起；
 * - 不认识的 `/xxx` 不拦截，按普通消息发送（绝不吞掉用户输入）；
 * - 命令只在本地执行，永远不会 POST 到引擎。
 */

import type { MessageKey } from '@/i18n/types'

/** 支持的三个命令。 */
export type SlashCommandId = 'new' | 'model' | 'clear'

export interface SlashCommandSpec {
  id: SlashCommandId
  /** 命令名，不含 `/`。 */
  name: string
  /** 是否需要参数（`/model <name>`）。 */
  needsArg: boolean
  /** 菜单里的一行说明。 */
  summaryKey: MessageKey
}

export const SLASH_COMMANDS: readonly SlashCommandSpec[] = [
  { id: 'new', name: 'new', needsArg: false, summaryKey: 'composer.slash.new' },
  { id: 'model', name: 'model', needsArg: true, summaryKey: 'composer.slash.model' },
  { id: 'clear', name: 'clear', needsArg: false, summaryKey: 'composer.slash.clear' },
]

/**
 * 当前草稿应弹出的补全 query：`null` 表示不弹菜单。
 *
 * `/` → `''`（列出全部命令）；`/ne` → `'ne'`；`/model gpt` → `null`（已在写参数）。
 */
export function slashQuery(text: string): string | null {
  if (!text.startsWith('/')) {
    return null
  }
  if (/\s/.test(text)) {
    return null
  }
  return text.slice(1).toLowerCase()
}

/** 按命令名前缀过滤（`''` 返回全部）。 */
export function filterSlashCommands(query: string): SlashCommandSpec[] {
  const needle = query.trim().toLowerCase()
  return SLASH_COMMANDS.filter((command) => command.name.startsWith(needle))
}

export interface SlashCommandInput {
  id: SlashCommandId
  /** 命令后的参数（`/model gpt-4o` → `gpt-4o`）；无参数时为空串。 */
  arg: string
}

/**
 * 发送前识别整行命令：命中已知命令返回 `{id, arg}`，否则返回 `null`
 * （`null` 表示按普通消息发送，包括不认识的 `/hello`）。
 */
export function parseSlashCommand(text: string): SlashCommandInput | null {
  const trimmed = text.trim()
  const match = /^\/([a-zA-Z]+)(?:\s+([\s\S]*))?$/.exec(trimmed)
  if (match === null) {
    return null
  }
  const name = match[1].toLowerCase()
  const spec = SLASH_COMMANDS.find((command) => command.name === name)
  if (spec === undefined) {
    return null
  }
  return { id: spec.id, arg: (match[2] ?? '').trim() }
}

/** 方向键在菜单里的循环位移。 */
export function moveSlashIndex(current: number, delta: number, total: number): number {
  if (total <= 0) {
    return 0
  }
  return (current + delta + total) % total
}

/** `/model <name>` 的候选项（来自当前启用的供应商 + 模型）。 */
export interface SlashModelOption {
  providerId: string
  providerName: string
  model: string
}

export type SlashModelResult =
  | { ok: true; option: SlashModelOption }
  | { ok: false; reason: 'missing' | 'unknown' | 'ambiguous' }

/**
 * 把 `/model` 的参数解析成真实的 (供应商, 模型)。
 * 先精确匹配（忽略大小写），再按唯一子串匹配；多义时要求写全名，不替用户猜。
 */
export function resolveModelOption(
  options: readonly SlashModelOption[],
  arg: string
): SlashModelResult {
  const needle = arg.trim().toLowerCase()
  if (needle.length === 0) {
    return { ok: false, reason: 'missing' }
  }
  const exact = options.filter((option) => option.model.toLowerCase() === needle)
  if (exact.length === 1) {
    return { ok: true, option: exact[0] }
  }
  const partial = options.filter((option) => option.model.toLowerCase().includes(needle))
  if (partial.length === 1) {
    return { ok: true, option: partial[0] }
  }
  return { ok: false, reason: partial.length > 1 ? 'ambiguous' : 'unknown' }
}
