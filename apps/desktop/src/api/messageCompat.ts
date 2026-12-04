/**
 * 兼容层：`snapshot.messages` → `ChatTurn[]`。
 *
 * 后端快照（`session_manager.snapshot_tree` / `SessionSnapshotOut`）已经拆成两套数据：
 * - `snapshot.messages`：`chat_turns` **全文**（`role` / `content` / `seq` /
 *   `attachments_json` / `tool_calls_json` / `created_at`），中栏对话流直接渲染；
 * - `snapshot.board`：`board_messages` 协作板行（`author` / `body` / `kind` /
 *   `meta_json`），团队面板用，**不再**混进 messages。
 *
 * 这里只做读边界的字段收窄（不改 API、不改服务端、不改 store 字段语义）：
 * - `toChatTurnFromTurn` / `toChatTurnsFromTurns`：chat_turns 行（含 DB 层解析后的
 *   `attachments` / `tool_calls` 别名），缺字段回落空串/0，不伪造内容；
 * - `toChatTurn` / `toChatTurns`：保留旧 board_messages → ChatTurn 映射，供协作板
 *   的展示层继续复用（author→role、body→content、meta.tool_calls→tool_calls_json）。
 */

import type { ChatTurn, ChatTurnSegment, ChatTurnSegments, SegmentedChatTurn } from '@/types/swarm'

type Row = Record<string, unknown>

function pickString(row: Row, keys: readonly string[]): string {
  for (const key of keys) {
    const value = row[key]
    if (typeof value === 'string' && value.length > 0) {
      return value
    }
  }
  return ''
}

function pickNumber(row: Row, keys: readonly string[]): number {
  for (const key of keys) {
    const value = row[key]
    if (typeof value === 'number' && Number.isFinite(value)) {
      return value
    }
  }
  return 0
}

/** 可选数字：缺字段返回 undefined（不把「没有」写成 0 混淆真实值）。 */
function pickOptionalNumber(row: Row, keys: readonly string[]): number | undefined {
  for (const key of keys) {
    const value = row[key]
    if (typeof value === 'number' && Number.isFinite(value)) {
      return value
    }
  }
  return undefined
}

/**
 * `attachments_json` / `tool_calls_json` 收窄为对象数组。
 * 后端快照给的是已解析数组；DB 直出时可能是 JSON 字符串，两种都接受。
 */
function toRecordArray(value: unknown): Array<Record<string, unknown>> | undefined {
  if (Array.isArray(value)) {
    return value.filter(
      (item): item is Record<string, unknown> =>
        typeof item === 'object' && item !== null && !Array.isArray(item)
    )
  }
  if (typeof value === 'string' && value.length > 0) {
    try {
      const parsed: unknown = JSON.parse(value)
      if (Array.isArray(parsed)) {
        return toRecordArray(parsed)
      }
    } catch {
      return undefined
    }
  }
  return undefined
}

/**
 * `segments_json`：后端 `_chat_turn_payload` 可能给已解析数组，DB 直出时是 JSON
 * 字符串；两种都原样保留，由渲染层统一清洗。缺失/空串返回 undefined，触发旧渲染。
 */
function pickSegments(row: Row): ChatTurnSegments['segments_json'] {
  const value = row.segments_json ?? row.segments
  if (typeof value === 'string') {
    return value.trim().length > 0 ? value : undefined
  }
  if (Array.isArray(value)) {
    return value.filter(
      (item): item is ChatTurnSegment =>
        typeof item === 'object' && item !== null && !Array.isArray(item)
    ) as ChatTurnSegment[]
  }
  return undefined
}

/**
 * `chat_turns` 行 → `ChatTurn`（新契约：`snapshot.messages`）。
 *
 * 字段保持后端 `_chat_turn_payload` 的 `*_json` 键名；同时兼容 DB 层的
 * `attachments` / `tool_calls` 别名，避免读边界随实现漂移。
 */
export function toChatTurnFromTurn(row: Row): SegmentedChatTurn {
  const seq = pickNumber(row, ['seq'])
  const turn: SegmentedChatTurn = {
    id: pickString(row, ['id']) || `turn-${String(seq)}`,
    session_id: pickString(row, ['session_id']),
    seq,
    role: pickString(row, ['role']) || 'system',
    content: pickString(row, ['content']),
    attachments_json: toRecordArray(row.attachments_json ?? row.attachments),
    tool_calls_json: toRecordArray(row.tool_calls_json ?? row.tool_calls),
    created_at: pickNumber(row, ['created_at']),
  }

  const segments = pickSegments(row)
  if (segments !== undefined) {
    turn.segments_json = segments
  }

  const runId = pickString(row, ['run_id'])
  if (runId.length > 0) {
    turn.run_id = runId
  }
  const tokenCount = pickOptionalNumber(row, ['token_count'])
  if (tokenCount !== undefined) {
    turn.token_count = tokenCount
  }
  const isCompacted = pickOptionalNumber(row, ['is_compacted'])
  if (isCompacted !== undefined) {
    turn.is_compacted = isCompacted
  }
  const compactedGroupId = pickString(row, ['compacted_group_id'])
  if (compactedGroupId.length > 0) {
    turn.compacted_group_id = compactedGroupId
  }
  const compactedSummary = pickString(row, ['compacted_summary'])
  if (compactedSummary.length > 0) {
    turn.compacted_summary = compactedSummary
  }
  return turn
}

/** chat_turns 行数组 → `ChatTurn[]`：过滤非对象，保留后端 seq 升序。 */
export function toChatTurnsFromTurns(rows: readonly unknown[] | undefined): ChatTurn[] {
  if (!Array.isArray(rows)) {
    return []
  }
  return rows
    .filter((row): row is Row => typeof row === 'object' && row !== null)
    .map(toChatTurnFromTurn)
}

/**
 * 旧映射：`board_messages` 行 → `ChatTurn`（协作板展示仍可能用到）。
 * `snapshot.messages` 已改走 `toChatTurnFromTurn`，这里不再承担对话流。
 */
export function toChatTurn(row: Row): ChatTurn {
  const seq = pickNumber(row, ['seq'])
  const meta = row.meta
  const metaRecord = typeof meta === 'object' && meta !== null ? (meta as Row) : {}
  const toolCalls = row.tool_calls_json ?? metaRecord.tool_calls
  const attachments = row.attachments_json ?? row.attachments

  return {
    id: pickString(row, ['id']) || `msg-${String(seq)}`,
    session_id: pickString(row, ['session_id']),
    seq,
    role: pickString(row, ['role', 'author']) || 'system',
    content: pickString(row, ['content', 'body']),
    attachments_json: Array.isArray(attachments) ? (attachments as Array<Record<string, unknown>>) : undefined,
    tool_calls_json: Array.isArray(toolCalls) ? (toolCalls as Array<Record<string, unknown>>) : undefined,
    created_at: pickNumber(row, ['created_at']),
  }
}

export function toChatTurns(rows: readonly unknown[] | undefined): ChatTurn[] {
  if (!Array.isArray(rows)) {
    return []
  }
  return rows
    .filter((row): row is Row => typeof row === 'object' && row !== null)
    .map(toChatTurn)
}
