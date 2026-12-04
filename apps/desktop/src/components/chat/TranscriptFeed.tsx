/**
 * 中栏对话流（03 §2.3-3）：
 * - Markdown 安全渲染（`markdown.ts` 先转义再白名单还原）；
 * - 工具调用折叠卡（`<details>`，绝不渲染 `[object Object]`）；
 * - 每条历史 turn 内联「从此检查点 Fork」（from_turn_id）；
 * - Wave 结算卡（来自 snapshot.runs[].waves，带 from_wave Fork）。
 */

import { Fragment, useEffect, useRef, useState } from 'react'
import type { CSSProperties, JSX, ReactNode } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { ChatTurn, ChatTurnSegments, CardRejection } from '@/types/swarm'
import { canonicalToolName } from '@/types/swarm'
import RoleAvatar from '@/components/sprites/RoleAvatar'
import { useRelativeLabel } from '@/components/sidebar/format'
import { renderMarkdown } from './markdown'
import { isKnownRole, knownRoleKey, roleKey } from './roles'
import MessageAttachments from './MessageAttachments'
import { messageAttachmentItems } from './attachmentItems'
import { fetchAttachmentObjectUrl } from './chatApi'
import {
  formatDuration,
  summarizeToolRun,
  toolDurationMs,
  toolParamsSummary,
  toolResultFirstLine,
} from './toolSummary'
import type { ToolGroup } from './toolSummary'
import type { WaveCardData } from './waves'

/** 生产默认：按附件 id 带 Bearer 下载为 objectURL；失败由缩略图组件退回 chip。 */
const defaultLoadAttachment = (id: string): Promise<string | null> => fetchAttachmentObjectUrl(id)

export interface ToolCallView {
  key: string
  name: string
  status: string
  payload: Record<string, unknown>
}

function pickString(row: Record<string, unknown>, keys: string[]): string {
  for (const key of keys) {
    const value = row[key]
    if (typeof value === 'string' && value.length > 0) {
      return value
    }
  }
  return ''
}

/** 收窄 `tool_calls_json`（后端字段未定型），名称/状态缺省用中性占位。 */
export function summarizeToolCalls(raw: Array<Record<string, unknown>> | undefined): ToolCallView[] {
  if (!Array.isArray(raw)) {
    return []
  }
  return raw.map((row, index) => {
    const id = pickString(row, ['id', 'tool_call_id', 'call_id'])
    return {
      key: id.length > 0 ? id : `tool-${String(index)}`,
      name: pickString(row, ['name', 'tool_name', 'tool']) || 'tool',
      status: pickString(row, ['status', 'state']) || 'done',
      payload: row,
    }
  })
}

type Translate = (key: MessageKey, vars?: Record<string, string | number>) => string

/**
 * 一轮消息的渲染段：正文块与工具组按真实顺序交错。
 *
 * 新数据带 `chat_turns.segments_json`（`[{"kind":"text","text":...},
 * {"kind":"tool","name":...,"call_id":...}]`），按段还原「先说一段 → 调工具 →
 * 再接着说」的真实顺序。旧行 / 旧调用该列为空，退回老行为：正文整块在前，
 * 一轮的全部工具调用折叠成后置的一组。
 */
export type TurnBlock =
  | { kind: 'text'; key: string; content: string }
  | { kind: 'tools'; key: string; tools: ToolCallView[] }

/** 解析后的稳定片段：只保留正文与带名称的工具调用，空正文直接丢弃。 */
export type TurnSegment =
  | { kind: 'text'; text: string }
  | { kind: 'tool'; name: string; call_id: string }

function normalizeSegment(value: unknown): TurnSegment | null {
  if (!isRecord(value)) {
    return null
  }
  const kind = typeof value.kind === 'string' ? value.kind.trim().toLowerCase() : ''
  if (kind === 'text') {
    const text = typeof value.text === 'string' ? value.text : ''
    // 空白正文不产生段：连续工具之间夹空文本时不能拆成两组。
    return text.trim().length > 0 ? { kind: 'text', text } : null
  }
  if (kind === 'tool') {
    const name = typeof value.name === 'string' ? value.name.trim() : ''
    if (name.length === 0) {
      return null
    }
    const callId = typeof value.call_id === 'string' ? value.call_id.trim() : ''
    return { kind: 'tool', name, call_id: callId }
  }
  return null
}

/**
 * `segments_json` 适配：数组或 JSON 字符串都接受；缺失、空串、坏 JSON 一律
 * 返回空数组，调用方据此回退旧渲染，绝不把整轮正文变空。
 */
export function parseTurnSegments(value: unknown): TurnSegment[] {
  let raw = value
  if (typeof raw === 'string') {
    if (raw.trim().length === 0) {
      return []
    }
    try {
      raw = JSON.parse(raw) as unknown
    } catch {
      return []
    }
  }
  if (!Array.isArray(raw)) {
    return []
  }
  const segments: TurnSegment[] = []
  for (const item of raw) {
    const segment = normalizeSegment(item)
    if (segment !== null) {
      segments.push(segment)
    }
  }
  return segments
}

type TurnBlockSource = Pick<ChatTurn, 'id' | 'content' | 'tool_calls_json'> & ChatTurnSegments

/** 旧格式：正文整块在前，扁平 `tool_calls_json` 折叠成后置的一组。 */
function legacyTurnBlocks(turn: TurnBlockSource): TurnBlock[] {
  const blocks: TurnBlock[] = []
  if (turn.content.length > 0) {
    blocks.push({ kind: 'text', key: `${turn.id}:text`, content: turn.content })
  }
  const tools = summarizeToolCalls(turn.tool_calls_json)
  if (tools.length > 0) {
    blocks.push({ kind: 'tools', key: `${turn.id}:tools`, tools })
  }
  return blocks
}

export function buildTurnBlocks(turn: TurnBlockSource): TurnBlock[] {
  const segments = parseTurnSegments(turn.segments_json ?? turn.segments)
  if (segments.length === 0) {
    return legacyTurnBlocks(turn)
  }

  // 片段里只有 name/call_id；若扁平 tool_calls_json 有同 call_id 的明细，
  // 沿用其真实状态与参数，避免展开时只看到占位 JSON。
  const detailsByCallId = new Map<string, ToolCallView>()
  for (const tool of summarizeToolCalls(turn.tool_calls_json)) {
    detailsByCallId.set(tool.key, tool)
  }

  const blocks: TurnBlock[] = []
  let pending: ToolCallView[] = []
  const flushTools = (): void => {
    if (pending.length === 0) {
      return
    }
    blocks.push({
      kind: 'tools',
      key: `${turn.id}:segtools${String(blocks.length)}`,
      tools: pending,
    })
    pending = []
  }

  segments.forEach((segment, index) => {
    if (segment.kind === 'text') {
      flushTools()
      blocks.push({
        kind: 'text',
        key: `${turn.id}:segtext${String(index)}`,
        content: segment.text,
      })
      return
    }
    const detail = segment.call_id.length > 0 ? detailsByCallId.get(segment.call_id) : undefined
    pending.push({
      key: segment.call_id.length > 0 ? segment.call_id : `tool-seg-${String(index)}`,
      name: segment.name,
      status: detail?.status ?? 'done',
      payload:
        detail?.payload ??
        ({ kind: 'tool', name: segment.name, ...(segment.call_id ? { call_id: segment.call_id } : {}) } as Record<
          string,
          unknown
        >),
    })
  })
  flushTools()

  // 防御：片段存在但没有任何正文段时，正文不能丢（旧数据之外的坏行也显示出来）。
  if (turn.content.length > 0 && !blocks.some((block) => block.kind === 'text')) {
    blocks.unshift({ kind: 'text', key: `${turn.id}:text`, content: turn.content })
  }
  return blocks
}

const TOOL_STATUS_KEYS: Record<string, MessageKey> = {
  done: 'tool.done',
  completed: 'tool.done',
  success: 'tool.done',
  running: 'tool.running',
  started: 'tool.running',
  blocked: 'tool.blocked',
  error: 'tool.error',
  failed: 'tool.error',
}

const TOOL_NAME_KEYS: Record<string, MessageKey> = {
  read_file: 'tools.read_file',
  list_dir: 'tools.list_dir',
  git_inspect: 'tools.git_inspect',
  write_file: 'tools.write_file',
  edit_file: 'tools.edit_file',
  delete_file: 'tools.delete_file',
  run_command: 'tools.run_command',
  search_code: 'tools.search_code',
  web_search: 'tools.web_search',
  web_extract: 'tools.web_extract',
}

function toolNameLabel(name: string, t: Translate): string {
  // 历史消息可能仍是 web_fetch；先归一成注册名再取文案。
  return t(TOOL_NAME_KEYS[canonicalToolName(name)] ?? 'tools.other')
}

function toolStatusLabel(status: string, t: Translate): string {
  return t(TOOL_STATUS_KEYS[status] ?? 'tool.done')
}

const WAVE_STATUS_KEYS: Record<string, MessageKey> = {
  done: 'task.done',
  completed: 'task.done',
  running: 'task.doing',
  active: 'task.doing',
  pending: 'task.todo',
  blocked: 'task.blocked',
}

function waveStatusLabel(status: string, t: Translate): string {
  return t(WAVE_STATUS_KEYS[status] ?? 'task.recorded')
}

function roleText(role: string, t: Translate): string {
  return role === 'user' ? t('roles.you') : t(roleKey(role))
}

const TOOL_GROUP_KEYS: Record<ToolGroup, MessageKey> = {
  read: 'tool.sum.read',
  write: 'tool.sum.write',
  run: 'tool.sum.run',
  search: 'tool.sum.search',
  other: 'tool.sum.other',
}

/** 后端 `web_extract` 把逐 URL 结果放在 `meta.results[]`；历史名先经 canonicalToolName 归一。 */
const WEB_EXTRACT_TOOLS: ReadonlySet<string> = new Set(['web_extract'])

export interface ExtractResultRow {
  key: string
  url: string
  /** 实际交付的正文字数；后端没给就是 null（不补 0）。 */
  chars: number | null
  /** 截断前的原始字数；后端没给就是 null。 */
  charCount: number | null
  truncated: boolean
  /** 全文落盘路径；空串表示没有。 */
  fullTextPath: string
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function finiteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function nonEmptyString(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

/** 兼容 `payload.meta`、`payload.result.meta`、`payload.output.meta` 三种包裹。 */
function extractResults(payload: Record<string, unknown>): ExtractResultRow[] {
  const candidates: unknown[] = [payload.meta]
  for (const wrapper of ['result', 'output', 'data']) {
    const nested = payload[wrapper]
    if (isRecord(nested)) {
      candidates.push(nested.meta, nested)
    }
  }
  candidates.push(payload)

  for (const candidate of candidates) {
    if (!isRecord(candidate) || !Array.isArray(candidate.results)) {
      continue
    }
    return candidate.results.filter(isRecord).map((item, index) => ({
      key: `${String(index)}:${nonEmptyString(item.url)}`,
      url: nonEmptyString(item.url),
      chars: finiteNumber(item.chars),
      charCount: finiteNumber(item.char_count ?? item.charCount),
      truncated: item.truncated === true,
      fullTextPath: nonEmptyString(item.full_text_path),
    }))
  }
  return []
}

/**
 * `web_extract` 明细说人话：逐个结果展示「提取 N 字 / 已截断（原 M 字） / 全文路径」。
 * 缺哪个字段就整段不渲染，绝不补 0；结果结构不存在时返回空数组，由调用方回退原始 JSON。
 */
function ExtractResultList({ rows }: { rows: ExtractResultRow[] }): JSX.Element {
  const t = useT()
  return (
    <div className="ds-tool-json" data-testid="web-extract-results">
      {rows.map((row, index) => (
        <div
          key={row.key}
          data-testid="web-extract-row"
          style={index === 0 ? undefined : { marginTop: 'var(--sp-2)' }}
        >
          {row.url.length > 0 ? (
            <div style={{ wordBreak: 'break-all' }}>{row.url}</div>
          ) : null}
          {row.chars !== null || row.truncated ? (
            <div>
              {row.chars !== null ? t('tool.extract.chars', { n: row.chars }) : null}
              {row.chars !== null && row.truncated ? ' · ' : null}
              {row.truncated
                ? row.charCount !== null
                  ? t('tool.extract.truncated', { n: row.charCount })
                  : t('tool.extract.truncatedShort')
                : null}
            </div>
          ) : null}
          {row.fullTextPath.length > 0 ? (
            <div>
              <span>{t('tool.extract.fullText')} </span>
              {/* select-all on click so the path can be copied; the file is not opened */}
              <code
                data-testid="web-extract-full-text-path"
                style={{ userSelect: 'all', wordBreak: 'break-all' }}
              >
                {row.fullTextPath}
              </code>
            </div>
          ) : null}
        </div>
      ))}
    </div>
  )
}

/** 工具明细单行：名称 / 参数摘要 / 结果首行 / 耗时，顺序固定；缺失字段整段省略。 */
const TOOL_NAME_STYLE: CSSProperties = {
  flex: 'none',
  maxWidth: '30%',
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
}

const TOOL_PARAMS_STYLE: CSSProperties = {
  flex: '0 1 auto',
  minWidth: 0,
  maxWidth: '34%',
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
  color: 'var(--ds-text-muted)',
}

const TOOL_RESULT_STYLE: CSSProperties = {
  flex: '1 1 0',
  minWidth: 0,
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
  color: 'var(--ds-text-secondary)',
}

const TOOL_DURATION_STYLE: CSSProperties = {
  flex: 'none',
  color: 'var(--ds-text-muted)',
  fontVariantNumeric: 'tabular-nums',
}

function ToolCallRow({ tool }: { tool: ToolCallView }): JSX.Element {
  const t = useT()
  const params = toolParamsSummary(tool.payload)
  const result = toolResultFirstLine(tool.payload)
  const durationMs = toolDurationMs(tool.payload)
  const duration = durationMs === null ? '' : formatDuration(durationMs)
  const extractRows =
    WEB_EXTRACT_TOOLS.has(canonicalToolName(tool.name)) && isRecord(tool.payload)
      ? extractResults(tool.payload)
      : []

  return (
    <details
      className="ds-tool-card"
      data-testid="tool-call-row"
      data-tool={canonicalToolName(tool.name)}
    >
      <summary className="ds-tool-summary">
        <span className="ds-tool-name" style={TOOL_NAME_STYLE} title={tool.name}>
          {toolNameLabel(tool.name, t)}
        </span>
        {params.length > 0 ? (
          <span data-testid="tool-params" title={params} style={TOOL_PARAMS_STYLE}>
            {params}
          </span>
        ) : null}
        {result.length > 0 ? (
          <span data-testid="tool-result" title={result} style={TOOL_RESULT_STYLE}>
            {result}
          </span>
        ) : null}
        {duration.length > 0 ? (
          <span data-testid="tool-duration" style={TOOL_DURATION_STYLE}>
            {duration}
          </span>
        ) : null}
        <span className={`ds-tool-status is-${tool.status}`}>{toolStatusLabel(tool.status, t)}</span>
      </summary>
      {extractRows.length > 0 ? (
        <ExtractResultList rows={extractRows} />
      ) : (
        <pre className="ds-tool-json" data-testid="tool-raw">
          {JSON.stringify(tool.payload, null, 2)}
        </pre>
      )}
    </details>
  )
}

/**
 * 同一轮连续工具调用折叠成一组（UI_SPEC §5.1）：默认收起，只占一行；
 * 点开才逐条展开明细。计数、顺序与耗时都来自真实 `tool_calls_json`。
 * 没有调用时显式显示「暂无工具调用」，不渲染假的条目。
 */
export function ToolCallGroup({ tools }: { tools: ToolCallView[] }): JSX.Element {
  const t = useT()
  // 展开状态是纯本地 UI 状态：不进全局 store，轮询刷新消息列表时也不会丢。
  const [expanded, setExpanded] = useState(false)
  const run = summarizeToolRun(tools)
  const duration = run.durationMs === null ? '' : formatDuration(run.durationMs)
  return (
    <details
      className="ds-toolsum"
      data-testid="tool-summary"
      data-expanded={expanded ? 'true' : 'false'}
      open={expanded}
      onToggle={(event) => {
        const next = event.currentTarget.open
        if (next !== expanded) {
          setExpanded(next)
        }
      }}
    >
      <summary
        className="ds-toolsum-row"
        aria-label={t(expanded ? 'chat.toolGroup.collapse' : 'chat.toolGroup.expand')}
        aria-expanded={expanded}
      >
        <span className="ds-toolsum-ico" aria-hidden="true">
          ⚙
        </span>
        <span className="ds-toolsum-text">
          {t('chat.toolGroup.summary', { count: run.total })}
          {run.groups.map((item) => (
            <span key={item.group}> · {t(TOOL_GROUP_KEYS[item.group], { n: item.count })}</span>
          ))}
          {duration.length > 0 ? <span> · {duration}</span> : null}
        </span>
        <span className="ds-toolsum-caret" aria-hidden="true">
          ›
        </span>
      </summary>
      <div className="ds-tool-rows" data-testid="tool-detail-list">
        {tools.length === 0 ? (
          <div className="ds-muted" data-testid="tool-empty">
            {t('chat.toolGroup.empty')}
          </div>
        ) : (
          tools.map((tool) => <ToolCallRow key={tool.key} tool={tool} />)
        )}
      </div>
    </details>
  )
}

/**
 * 压缩组：同一 `compacted_group_id` 的真实折叠轮数 + 可选摘要。
 * `id` 为空串表示旧行没有组 id（不伪造 id，同组展示）。
 */
export interface CompactionGroup {
  id: string
  count: number
  summary: string
}

function compactedGroupKey(turn: ChatTurn): string | null {
  if ((turn.is_compacted ?? 0) <= 0) {
    return null
  }
  return (turn.compacted_group_id ?? '').trim()
}

/**
 * 每个压缩组只在**首个**压缩轮位置出现一次分隔行；N = 该组真实折叠轮数。
 * 返回 `turn.id -> group`，调用方按消息顺序取用即可。
 */
export function compactionDividerMap(
  messages: readonly ChatTurn[]
): Map<string, CompactionGroup> {
  const groups = new Map<string, CompactionGroup>()
  const firstTurnByGroup = new Map<string, string>()
  for (const turn of messages) {
    const key = compactedGroupKey(turn)
    if (key === null) {
      continue
    }
    const existing = groups.get(key)
    if (existing === undefined) {
      groups.set(key, {
        id: key,
        count: 1,
        summary: (turn.compacted_summary ?? '').trim(),
      })
      firstTurnByGroup.set(key, turn.id)
      continue
    }
    existing.count += 1
    if (existing.summary.length === 0) {
      existing.summary = (turn.compacted_summary ?? '').trim()
    }
  }
  const dividers = new Map<string, CompactionGroup>()
  for (const [key, group] of groups) {
    const firstTurnId = firstTurnByGroup.get(key)
    if (firstTurnId !== undefined) {
      dividers.set(firstTurnId, group)
    }
  }
  return dividers
}

/**
 * 「更早 N 轮已压缩为索引」分隔行：有摘要才可展开，没有摘要就只是分隔线。
 */
function CompactionDivider({ group }: { group: CompactionGroup }): JSX.Element {
  const t = useT()
  const label = t('chat.compaction.divider', { n: group.count })
  if (group.summary.length === 0) {
    return (
      <div className="ds-compaction" data-testid="compaction-divider" role="separator">
        <span className="ds-compaction-rule" aria-hidden="true" />
        <span className="ds-compaction-label">{label}</span>
        <span className="ds-compaction-rule" aria-hidden="true" />
      </div>
    )
  }
  return (
    <details className="ds-compaction is-expandable" data-testid="compaction-divider">
      <summary className="ds-compaction-row">
        <span className="ds-compaction-rule" aria-hidden="true" />
        <span className="ds-compaction-label">{label}</span>
        <span className="ds-compaction-rule" aria-hidden="true" />
        <span className="ds-compaction-caret" aria-hidden="true">
          ›
        </span>
      </summary>
      <div className="ds-compaction-body" data-testid="compaction-summary">
        {group.summary}
      </div>
    </details>
  )
}

/** 每条消息的操作收进 hover 菜单：默认只有一个省略号，点开才是 Fork。 */
const MSG_MENU_TOGGLE_STYLE: CSSProperties = {
  cursor: 'pointer',
  listStyle: 'none',
  color: 'var(--ds-text-muted)',
  fontSize: 'var(--fs-body)',
  lineHeight: 1,
  padding: '0 var(--sp-1)',
}

function MessageRow({
  turn,
  onForkTurn,
  attachmentUrls,
  loadAttachment,
}: {
  turn: ChatTurn
  onForkTurn?: (turnId: string) => void
  attachmentUrls?: Record<string, string>
  loadAttachment?: (id: string) => Promise<string | null>
}): JSX.Element {
  const t = useT()
  const timeLabel = useRelativeLabel()
  const mine = turn.role === 'user'
  const blocks = buildTurnBlocks(turn)
  const attachments = messageAttachmentItems(turn.attachments_json)
  // Role label comes straight from `turn.role`: known roles get a label, unknown/empty
  // roles get none (never fall back to a fake "unknown role" badge).
  const roleLabel = knownRoleKey(turn.role)
  const avatarRole = isKnownRole(turn.role) ? turn.role : null
  return (
    <article className={`ds-msg${mine ? ' is-user' : ''}`} data-testid="message-row">
      {avatarRole === null ? null : <RoleAvatar role={avatarRole} size={24} activity="idle" />}
      <div className="ds-msg-body">
        <div className="ds-msg-role">
          {roleLabel === null ? null : (
            <span className="ds-msg-who" data-testid="message-role-label">
              {t(roleLabel)}
            </span>
          )}
          <span className="ds-msg-seq">#{String(turn.seq)}</span>
          <span className="ds-msg-time">{timeLabel(turn.created_at)}</span>
        </div>

        {/* body block first, then the tool group: body stays whole, group follows it */}
        {blocks.map((block) =>
          block.kind === 'text' ? (
            <div
              key={block.key}
              className="ds-msg-markdown"
              // 安全前提：renderMarkdown 先全量转义 HTML，再仅还原白名单标签。
              dangerouslySetInnerHTML={{ __html: renderMarkdown(block.content) }}
            />
          ) : (
            <ToolCallGroup key={block.key} tools={block.tools} />
          )
        )}

        {attachments.length > 0 ? (
          <MessageAttachments
            items={attachments}
            urls={attachmentUrls}
            load={loadAttachment ?? defaultLoadAttachment}
          />
        ) : null}

        {onForkTurn !== undefined ? (
          <div className="ds-msg-actions">
            <details className="ds-msg-menu" data-testid="message-actions-menu">
              <summary
                className="ds-msg-menu-toggle"
                aria-label={t('chat.messageActions')}
                title={t('chat.messageActionsHint')}
                style={MSG_MENU_TOGGLE_STYLE}
              >
                ⋯
              </summary>
              <button
                type="button"
                className="ds-btn-quiet ds-btn-sm"
                onClick={() => {
                  onForkTurn(turn.id)
                }}
                data-testid="fork-from-turn"
              >
                {t('chat.newChatFromTurn')}
              </button>
            </details>
          </div>
        ) : null}
      </div>
    </article>
  )
}

function RejectionCard({
  rejection,
  onLocateCard,
}: {
  rejection: CardRejection
  onLocateCard?: (cardId: string) => void
}): JSX.Element {
  const t = useT()
  const timeLabel = useRelativeLabel()
  const reason = (rejection.reason ?? '').trim()
  const by = (rejection.by ?? '').trim()
  const cardId = rejection.card_id
  return (
    <button
      type="button"
      className="ds-rejection-card"
      data-testid="rejection-card"
      data-card-id={cardId}
      aria-label={t('chat.rejectionAria', { id: cardId })}
      onClick={() => {
        if (onLocateCard !== undefined && cardId.length > 0) {
          onLocateCard(cardId)
        }
      }}
    >
      <span className="ds-rejection-head">
        <span className="ds-rejection-badge">{t('chat.rejected')}</span>
        <span className="ds-rejection-id">#{cardId}</span>
        <span className="ds-rejection-time">{timeLabel(rejection.at)}</span>
      </span>
      {reason.length > 0 ? <span className="ds-rejection-reason">{reason}</span> : null}
      <span className="ds-rejection-foot">
        {by.length > 0 ? <span>{t('chat.rejectionBy', { who: by })}</span> : null}
        {onLocateCard !== undefined ? (
          <span className="ds-rejection-locate">{t('chat.rejectionLocate')}</span>
        ) : null}
      </span>
    </button>
  )
}

function WaveCard({
  wave,
  onForkWave,
}: {
  wave: WaveCardData
  onForkWave?: (wave: WaveCardData) => void
}): JSX.Element {
  const t = useT()
  const duration = wave.durationMs === null || wave.durationMs === undefined ? '' : formatDuration(wave.durationMs)
  const hasStats = (wave.rejected !== undefined && wave.totalCards > 0) || duration.length > 0
  return (
    <article className="ds-wave-card" data-testid="wave-card">
      <div className="ds-wave-head">
        <span className="ds-wave-badge">{t('chat.stage', { n: wave.wave })}</span>
        <span className="ds-wave-title">{wave.runTitle}</span>
        <span className={`ds-wave-status is-${wave.status}`}>{waveStatusLabel(wave.status, t)}</span>
      </div>
      <div className="ds-wave-meta">
        <span>{t('chat.tasksDone', { done: wave.doneCards, total: wave.totalCards })}</span>
        {onForkWave !== undefined ? (
          <button
            type="button"
            className="ds-btn-quiet ds-btn-sm"
            onClick={() => {
              onForkWave(wave)
            }}
            data-testid="fork-from-wave"
          >
            {t('chat.newChatFromStage')}
          </button>
        ) : null}
      </div>
      {hasStats ? (
        <div className="ds-wave-stats">
          {wave.rejected !== undefined && wave.totalCards > 0 ? (
            <div className="ds-wave-stat">
              <span>{t('chat.rejected')}</span>
              <b>{String(wave.rejected)}</b>
            </div>
          ) : null}
          {duration.length > 0 ? (
            <div className="ds-wave-stat">
              <span>{t('chat.elapsed')}</span>
              <b>{duration}</b>
            </div>
          ) : null}
        </div>
      ) : null}
    </article>
  )
}

export interface TranscriptFeedProps {
  messages: ChatTurn[]
  waves: WaveCardData[]
  /** B-A4：打回事件（按时间升序）；空数组/缺省时不渲染任何打回卡。 */
  rejections?: CardRejection[]
  /** 已发出但还没回显的用户消息（乐观气泡）。 */
  pendingText?: string | null
  empty?: ReactNode
  onForkTurn?: (turnId: string) => void
  onForkWave?: (wave: WaveCardData) => void
  /** 点击打回卡：切到任务板并打开对应卡片抽屉。 */
  onLocateCard?: (cardId: string) => void
  /** 已解析好的附件 objectURL（按附件 id）；缺省时按 id 自行下载。 */
  attachmentUrls?: Record<string, string>
  /** 单测注入点；生产默认走 `fetchAttachmentObjectUrl`。 */
  loadAttachment?: (id: string) => Promise<string | null>
}

export default function TranscriptFeed({
  messages,
  waves,
  rejections = [],
  pendingText = null,
  empty,
  onForkTurn,
  onForkWave,
  onLocateCard,
  attachmentUrls,
  loadAttachment,
}: TranscriptFeedProps): JSX.Element {
  const t = useT()
  const feedRef = useRef<HTMLDivElement>(null)
  const compactionDividers = compactionDividerMap(messages)

  // 新消息到达时贴底；用户向上翻阅历史时不打断（距底 < 80px 才算"在底部"）。
  useEffect(() => {
    const el = feedRef.current
    if (el === null) {
      return
    }
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight
    if (distance < 80) {
      el.scrollTop = el.scrollHeight
    }
  }, [messages.length, waves.length, rejections.length, pendingText])

  return (
    <div className="ds-feed" data-testid="transcript-feed" ref={feedRef}>
      <div className="ds-feed__inner">
        {messages.length === 0 && waves.length === 0 && rejections.length === 0 ? empty : null}

        {messages.map((turn) => {
          const group = compactionDividers.get(turn.id)
          return (
            <Fragment key={turn.id}>
              {group === undefined ? null : <CompactionDivider group={group} />}
              <MessageRow
                turn={turn}
                onForkTurn={onForkTurn}
                attachmentUrls={attachmentUrls}
                loadAttachment={loadAttachment}
              />
            </Fragment>
          )
        })}

        {pendingText === null ? null : (
          <article className="ds-msg is-user is-pending" data-testid="message-row-pending">
            <div className="ds-msg-body">
              <div className="ds-msg-role">
                <span className="ds-msg-who">{roleText('user', t)}</span>
                <span className="ds-msg-seq">{t('chat.sending')}</span>
              </div>
              <div className="ds-msg-text">{pendingText}</div>
            </div>
          </article>
        )}

        {rejections.length > 0 ? (
          <div className="ds-rejection-list" aria-label={t('chat.rejected')}>
            {rejections.map((rejection, index) => (
              <RejectionCard
                key={`${rejection.card_id}:${String(index)}`}
                rejection={rejection}
                onLocateCard={onLocateCard}
              />
            ))}
          </div>
        ) : null}

        {waves.length > 0 ? (
          <div className="ds-wave-list" aria-label={t('chat.stageSummary')}>
            {waves.map((wave) => (
              <WaveCard key={wave.key} wave={wave} onForkWave={onForkWave} />
            ))}
          </div>
        ) : null}
      </div>
    </div>
  )
}
