/**
 * 兼容层：`snapshot.messages` → `ChatTurn[]`（P4-04b）。
 *
 * 现状（需上游统一）：后端 `GET /sessions/{id}/snapshot` 的 `messages` 字段返回的是
 * `board_messages` 行（`author` / `body` / `kind` / `meta_json`），而渲染层与 store
 * 声明的类型是 `ChatTurn`（`role` / `content` / `tool_calls_json`）。字段对不上时
 * 中栏会渲染成空白气泡——这是「看起来空」的直接原因之一。
 *
 * 这里只在**读边界**做字段改名（不改 API、不改服务端、不改 store 字段语义）：
 * - `author` → `role`，`body` → `content`；
 * - `meta.tool_calls`（若存在）→ `tool_calls_json`；
 * - 已经是 ChatTurn 形状的行（有 `content`）原样透传。
 *
 * 等契约统一后，本文件整份删除即可。
 */

import type { ChatTurn } from '@/types/swarm'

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
