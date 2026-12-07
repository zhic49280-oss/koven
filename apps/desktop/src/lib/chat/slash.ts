/**
 * 输入框 `/` 命令注册表。
 *
 * 规则集中在这里，组件只负责画菜单、把 `run()` 的结果当**本地系统行**渲染：
 * - 只有**以 `/` 开头的单行**文本才算命令输入；命令名之后出现空格即进入参数阶段，
 *   补全菜单收起；
 * - 不认识的 `/xxx` 不拦截，按普通消息发送（绝不吞掉用户输入）；
 * - `run()` 只调本地 API 或改本地状态，永远不会 POST 成一条 chat turn。
 */

import type { MessageKey } from '@/i18n/types'
import { formatUsageLine } from './sessionUsage'
import type {
  ModelsRefreshResult,
  ProviderModels,
  SessionCompactResult,
  SessionExportFormat,
  SessionExportResult,
  SessionPruneResult,
  SessionUsage,
} from '@/api/chat'

/** 命令只认这些 id；新增命令 = 在 `SLASH_COMMANDS` 里加一条。 */
export type SlashCommandId =
  | 'new'
  | 'model'
  | 'clear'
  | 'usage'
  | 'models'
  | 'refresh'
  | 'export'
  | 'compact'
  | 'prune'
  | 'swarm'

export type SlashTranslate = (key: MessageKey, vars?: Record<string, string | number>) => string

/** 命令结果的一行（本地系统行）；`ok=false` 用错误样式。 */
export interface SlashLine {
  text: string
  ok: boolean
}

/** 命令执行结果：`message` 非空时作为本地反馈显示（ok=false 用错误样式）。 */
export interface SlashResult {
  ok: boolean
  message: string
  /**
   * 可机器判断的失败原因：`not_found` 表示会话/资源还不存在（如新会话没有用量），
   * 调用方据此静默处理，而不是弹一条「失败」。
   */
  code?: 'not_found'
}

/** 命令可以调用的后端能力；单测按需替换其中一项，不必 mock 全局 fetch。 */
export interface SlashApi {
  usage: (sessionId: string) => Promise<SessionUsage>
  providerModels: (providerId: string) => Promise<ProviderModels>
  refresh: () => Promise<ModelsRefreshResult>
  exportSession: (sessionId: string, format: SessionExportFormat) => Promise<SessionExportResult>
  compact: (sessionId: string) => Promise<SessionCompactResult>
  prune: (sessionId: string) => Promise<SessionPruneResult>
}

/** 当前模型下拉的落点（`/model` 写入这里）。 */
export interface SlashModelOption {
  providerId: string
  providerName: string
  model: string
}

export interface SlashContext {
  /** 命令后的参数（`/model gpt-4o` → `gpt-4o`）；无参数时为空串。 */
  arg: string
  sessionId: string | null
  t: SlashTranslate
  /** 当前是否有 run 在流式输出；压缩/裁剪必须等本轮结束。 */
  runActive: boolean
  /** 当前可选的 (供应商, 模型)。 */
  modelOptions: readonly SlashModelOption[]
  /** 当前生效的供应商（`/models` 用）；没有选择时为 null。 */
  currentProvider: { id: string; name: string } | null
  /** `/model` 成功后回写选择。 */
  selectModel: (option: SlashModelOption) => void
  /** `/new`：返回 false 表示上层没有可用的新建入口。 */
  newChat: () => boolean
  /** `/clear`：清空草稿与待发附件。 */
  clearComposer: () => void
  /** `/swarm`: switch session to collab mode and open the Swarm right tab. */
  startSwarm?: (goal: string) => Promise<boolean> | boolean
  api: SlashApi
}

export interface SlashCommandSpec {
  id: SlashCommandId
  /** 命令名，不含 `/`。 */
  name: string
  /** 是否需要参数（`/model <name>`、`/export [jsonl|md]`）。 */
  needsArg: boolean
  /** 菜单里的一行说明。 */
  summaryKey: MessageKey
  run: (ctx: SlashContext) => Promise<SlashResult>
}

/* ------------------------------- 结果格式化 ------------------------------- */

function reasonOf(error: unknown, t: SlashTranslate): string {
  const message = error instanceof Error ? error.message : String(error)
  const trimmed = message.trim()
  return trimmed.length > 0 ? trimmed : t('composer.slash.noDetail')
}

function isNotFound(error: unknown): boolean {
  return (
    typeof error === 'object' &&
    error !== null &&
    (error as { status?: unknown }).status === 404
  )
}

/** `/usage` 的一行文本（纯格式化在 `sessionUsage.ts`，这里只保留 command 出口）。 */
export function formatUsage(usage: SessionUsage, t: SlashTranslate): string {
  return formatUsageLine(usage, '', t)
}

/** `/models` 一行最多列 10 个，超出只报总数，避免把对话撑爆。 */
const MODELS_IN_LINE = 10

/** 模型列表：`openai：gpt-4o、o3…（共 20 个）`。 */
export function formatModelList(
  providerName: string,
  models: readonly string[],
  t: SlashTranslate
): string {
  if (models.length === 0) {
    return t('composer.slash.modelsEmpty')
  }
  const separator = t('composer.slash.listSeparator')
  const shown = models.slice(0, MODELS_IN_LINE).join(separator)
  const list =
    models.length > MODELS_IN_LINE
      ? t('composer.slash.modelsMore', { models: shown, count: models.length })
      : shown
  return t('composer.slash.modelsLine', { provider: providerName, models: list })
}

/** `/export [jsonl|md]`：空参数默认 jsonl；其它值如实拒绝。 */
export function parseExportFormat(arg: string): SessionExportFormat | null {
  const needle = arg.trim().toLowerCase()
  if (needle.length === 0) {
    return 'jsonl'
  }
  return needle === 'jsonl' || needle === 'md' ? needle : null
}

/** 刷新结果：更新条数 + 失败 provider（去重）；一条都没动也没失败就直说。 */
export function formatRefreshResult(
  result: ModelsRefreshResult,
  t: SlashTranslate
): SlashResult {
  if (result.errors.length === 0) {
    return result.updated > 0
      ? { ok: true, message: t('composer.slash.refreshDone', { count: result.updated }) }
      : { ok: true, message: t('composer.slash.refreshNone') }
  }
  const separator = t('composer.slash.listSeparator')
  // 顶层采集来源（如 models-dev）失败时没有 provider 归属，退回报来源名。
  const failedIds = result.errors
    .map((item) => item.provider.trim())
    .filter((id) => id.length > 0)
  const failedNames =
    failedIds.length > 0
      ? failedIds
      : result.errors.map((item) => item.source.trim()).filter((name) => name.length > 0)
  const failed = Array.from(new Set(failedNames)).join(separator)
  return {
    ok: result.updated > 0,
    message: t('composer.slash.refreshFailed', {
      count: result.updated,
      providers: failed.length > 0 ? failed : t('composer.slash.noDetail'),
    }),
  }
}

/* -------------------------------- 压缩 / 裁剪 -------------------------------- */

/** 数字缺省显示未知；估算基线加 `~`。 */
function usageNumber(value: number | null, estimated: boolean, t: SlashTranslate): string {
  if (value === null) {
    return t('composer.slash.unknown')
  }
  return estimated ? `~${String(value)}` : String(value)
}

/** 压缩结果必须说清：压缩前 / 压缩后 / 折叠几轮 / 保留几轮。 */
export function formatCompact(result: SessionCompactResult, t: SlashTranslate): string {
  const estimated = result.baseline === 'estimated'
  return t('composer.slash.compactLine', {
    before: usageNumber(result.before_tokens, estimated, t),
    after: usageNumber(result.after_tokens, estimated, t),
    folded: usageNumber(result.folded_turns, false, t),
    keep: usageNumber(result.keep_recent_turns, false, t),
  })
}

/** `pruned_items=0` 时说明「最近 N 轮内没有可裁剪的工具输出」，不说已完成。 */
export function formatPrune(result: SessionPruneResult, t: SlashTranslate): string {
  if (result.pruned_items === 0) {
    return t('composer.slash.pruneEmpty', {
      turns: usageNumber(result.kept_recent_turns, false, t),
    })
  }
  const estimated = result.baseline === 'estimated'
  return t('composer.slash.pruneLine', {
    items: result.pruned_items,
    chars: usageNumber(result.pruned_chars, false, t),
    before: usageNumber(result.tokens_before, estimated, t),
    after: usageNumber(result.tokens_after, estimated, t),
  })
}

/* -------------------------------- 命令实现 -------------------------------- */

async function runUsage(ctx: SlashContext): Promise<SlashResult> {
  const sessionId = ctx.sessionId
  if (sessionId === null) {
    return { ok: false, message: ctx.t('composer.slash.noSession') }
  }
  try {
    const usage = await ctx.api.usage(sessionId)
    return { ok: true, message: formatUsage(usage, ctx.t) }
  } catch (error) {
    if (isNotFound(error)) {
      // 还没产生过用量：不是错误，交给界面静默隐藏状态行。
      return { ok: false, code: 'not_found', message: '' }
    }
    return { ok: false, message: ctx.t('composer.slash.usageFailed', { reason: reasonOf(error, ctx.t) }) }
  }
}

async function runModels(ctx: SlashContext): Promise<SlashResult> {
  const provider = ctx.currentProvider
  if (provider === null) {
    return { ok: true, message: ctx.t('composer.slash.modelsEmpty') }
  }
  try {
    const payload = await ctx.api.providerModels(provider.id)
    return { ok: true, message: formatModelList(provider.name, payload.models, ctx.t) }
  } catch (error) {
    return { ok: false, message: ctx.t('composer.slash.modelsFailed', { reason: reasonOf(error, ctx.t) }) }
  }
}

async function runRefresh(ctx: SlashContext): Promise<SlashResult> {
  try {
    return formatRefreshResult(await ctx.api.refresh(), ctx.t)
  } catch (error) {
    return {
      ok: false,
      message: ctx.t('composer.slash.refreshError', { reason: reasonOf(error, ctx.t) }),
    }
  }
}

async function runExport(ctx: SlashContext): Promise<SlashResult> {
  const format = parseExportFormat(ctx.arg)
  if (format === null) {
    return { ok: false, message: ctx.t('composer.slash.exportUsage') }
  }
  const sessionId = ctx.sessionId
  if (sessionId === null) {
    return { ok: false, message: ctx.t('composer.slash.noSession') }
  }
  try {
    const result = await ctx.api.exportSession(sessionId, format)
    if (result.path === null) {
      return result.reason === 'no_turns'
        ? { ok: true, message: ctx.t('composer.slash.exportEmpty') }
        : {
            ok: false,
            message: ctx.t('composer.slash.exportFailed', {
              reason: result.reason.length > 0 ? result.reason : ctx.t('composer.slash.noDetail'),
            }),
          }
    }
    return {
      ok: true,
      message: ctx.t('composer.slash.exportDone', { turns: result.turns, path: result.path }),
    }
  } catch (error) {
    return {
      ok: false,
      message: isNotFound(error)
        ? ctx.t('composer.slash.exportNotReady')
        : ctx.t('composer.slash.exportFailed', { reason: reasonOf(error, ctx.t) }),
    }
  }
}

async function runCompact(ctx: SlashContext): Promise<SlashResult> {
  if (ctx.runActive) {
    return { ok: false, message: ctx.t('composer.slash.busy') }
  }
  const sessionId = ctx.sessionId
  if (sessionId === null) {
    return { ok: false, message: ctx.t('composer.slash.noSession') }
  }
  try {
    const result = await ctx.api.compact(sessionId)
    if (!result.ok) {
      return { ok: false, message: ctx.t('composer.slash.compactFailed', { reason: ctx.t('composer.slash.noDetail') }) }
    }
    return { ok: true, message: formatCompact(result, ctx.t) }
  } catch (error) {
    return {
      ok: false,
      message: ctx.t('composer.slash.compactFailed', { reason: reasonOf(error, ctx.t) }),
    }
  }
}

async function runPrune(ctx: SlashContext): Promise<SlashResult> {
  if (ctx.runActive) {
    return { ok: false, message: ctx.t('composer.slash.busy') }
  }
  const sessionId = ctx.sessionId
  if (sessionId === null) {
    return { ok: false, message: ctx.t('composer.slash.noSession') }
  }
  try {
    const result = await ctx.api.prune(sessionId)
    if (!result.ok) {
      return { ok: false, message: ctx.t('composer.slash.pruneFailed', { reason: ctx.t('composer.slash.noDetail') }) }
    }
    return { ok: true, message: formatPrune(result, ctx.t) }
  } catch (error) {
    return {
      ok: false,
      message: ctx.t('composer.slash.pruneFailed', { reason: reasonOf(error, ctx.t) }),
    }
  }
}

async function runNew(ctx: SlashContext): Promise<SlashResult> {
  return ctx.newChat()
    ? { ok: true, message: '' }
    : { ok: false, message: ctx.t('composer.slash.newNeedsFolder') }
}

async function runClear(ctx: SlashContext): Promise<SlashResult> {
  ctx.clearComposer()
  return { ok: true, message: '' }
}

async function runModel(ctx: SlashContext): Promise<SlashResult> {
  const resolved = resolveModelOption(ctx.modelOptions, ctx.arg)
  if (!resolved.ok) {
    if (resolved.reason === 'missing') {
      return { ok: false, message: ctx.t('composer.slash.modelMissing') }
    }
    if (resolved.reason === 'ambiguous') {
      return { ok: false, message: ctx.t('composer.slash.modelAmbiguous') }
    }
    return { ok: false, message: ctx.t('composer.slash.modelUnknown') }
  }
  ctx.selectModel(resolved.option)
  return { ok: true, message: ctx.t('composer.slash.modelSwitched', { model: resolved.option.model }) }
}

async function runSwarm(ctx: SlashContext): Promise<SlashResult> {
  if (typeof ctx.startSwarm !== 'function') {
    return { ok: false, message: ctx.t('composer.slash.swarmUnavailable') }
  }
  const ok = await ctx.startSwarm(ctx.arg.trim())
  if (!ok) {
    return { ok: false, message: ctx.t('composer.slash.swarmUnavailable') }
  }
  return { ok: true, message: ctx.t('composer.slash.swarmStarted') }
}

/** 命令结果的去向：结构化数据不打印成文字行。 */
export type SlashChannel =
  /** `/usage`：更新状态行并打开详情（结果里的 message 不再展示）。 */
  | 'usage'
  /** 瞬时反馈：1.5s 后消失的 toast。 */
  | 'toast'
  /** 失败：红色 toast + 真实原因（同时保留一条错误输出）。 */
  | 'error'

export interface SlashDelivery {
  channel: SlashChannel
  text: string
}

/** 成功但命令本身不返回文本时，用一句确认（不编数据，只是告知动作已完成）。 */
const OK_FALLBACK_KEYS: Partial<Record<SlashCommandId, MessageKey>> = {
  new: 'composer.toast.newChat',
  clear: 'composer.toast.cleared',
}

/**
 * 按「是否改变上下文 / 是否是结构化数据」分流命令结果。
 *
 * 返回 `null` = 静默（`/usage` 的 404：会话还没有用量，不该弹失败）。
 */
export function routeSlashResult(
  id: SlashCommandId,
  result: SlashResult,
  t: SlashTranslate
): SlashDelivery | null {
  if (!result.ok) {
    if (result.code === 'not_found') {
      return null
    }
    return { channel: 'error', text: result.message.length > 0 ? result.message : t('composer.slash.noDetail') }
  }
  if (id === 'usage') {
    return { channel: 'usage', text: '' }
  }
  const text =
    result.message.length > 0
      ? result.message
      : t(OK_FALLBACK_KEYS[id] ?? 'composer.toast.done')
  return { channel: 'toast', text }
}

/**
 * 注册表：菜单顺序 = 这里的顺序。新增命令只改这张表，`Composer` 不再写 id 分支。
 */
export const SLASH_COMMANDS: readonly SlashCommandSpec[] = [
  { id: 'new', name: 'new', needsArg: false, summaryKey: 'composer.slash.new', run: runNew },
  { id: 'model', name: 'model', needsArg: true, summaryKey: 'composer.slash.model', run: runModel },
  { id: 'clear', name: 'clear', needsArg: false, summaryKey: 'composer.slash.clear', run: runClear },
  { id: 'usage', name: 'usage', needsArg: false, summaryKey: 'composer.slash.usage', run: runUsage },
  { id: 'models', name: 'models', needsArg: false, summaryKey: 'composer.slash.models', run: runModels },
  { id: 'refresh', name: 'refresh', needsArg: false, summaryKey: 'composer.slash.refresh', run: runRefresh },
  { id: 'export', name: 'export', needsArg: true, summaryKey: 'composer.slash.export', run: runExport },
  { id: 'compact', name: 'compact', needsArg: false, summaryKey: 'composer.slash.compact', run: runCompact },
  { id: 'prune', name: 'prune', needsArg: false, summaryKey: 'composer.slash.prune', run: runPrune },
  { id: 'swarm', name: 'swarm', needsArg: false, summaryKey: 'composer.slash.swarm', run: runSwarm },
]

/** id → 命令；找不到返回 null（`Composer` 只走注册表，不再手写分支）。 */
export function findSlashCommand(id: SlashCommandId): SlashCommandSpec | null {
  return SLASH_COMMANDS.find((command) => command.id === id) ?? null
}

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
