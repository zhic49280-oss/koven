/** 左栏展示用的纯格式化函数（返回 i18n key，组件里再翻译）。 */

import type { MessageKey } from '@/i18n/types'
import type { SwarmSession } from '@/types/swarm'

export interface BranchChip {
  key: MessageKey
  vars?: Record<string, string>
}

/** 会话分支/隔离标签（不暴露内部模式名）。 */
export function sessionBranchChip(session: SwarmSession | null): BranchChip {
  if (session === null) {
    return { key: 'branch.none' }
  }
  if (session.workspace_mode === 'readonly_head') {
    return { key: 'branch.readonly', vars: { branch: session.base_branch ?? 'main' } }
  }
  if (session.session_branch !== undefined && session.session_branch.length > 0) {
    return { key: 'branch.worktree', vars: { branch: session.session_branch } }
  }
  return { key: session.workspace_mode === 'direct_workspace' ? 'branch.direct' : 'branch.none' }
}

export interface SessionStatusView {
  /** CSS data-status 值。 */
  tone: string
  key: MessageKey
}

const STATUS_KEYS: Record<string, { tone: string; key: MessageKey }> = {
  live: { tone: 'live', key: 'status.working' },
  running: { tone: 'running', key: 'status.working' },
  planning: { tone: 'planning', key: 'status.planning' },
  active: { tone: 'active', key: 'status.idle' },
  idle: { tone: 'idle', key: 'status.idle' },
  paused: { tone: 'paused', key: 'status.paused' },
  blocked: { tone: 'blocked', key: 'status.blocked' },
  done: { tone: 'done', key: 'status.done' },
  archived: { tone: 'archived', key: 'status.archived' },
}

export function sessionStatus(status: string | undefined): SessionStatusView {
  const key = status !== undefined && status.length > 0 ? status : 'idle'
  return STATUS_KEYS[key] ?? { tone: 'idle', key: 'status.idle' }
}

/**
 * 后端时间戳是 Unix **秒**（float），渲染层 `Date.now()` 是毫秒。
 * 10^12 以下一律视为秒，避免出现 “20769d ago” 这类错误。
 */
function toMillis(timestamp: number): number {
  return timestamp > 0 && timestamp < 1_000_000_000_000 ? timestamp * 1000 : timestamp
}

export function formatRelative(timestamp: number, now = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - toMillis(timestamp)) / 1000))
  if (seconds < 60) {
    return `${String(seconds)}s ago`
  }
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) {
    return `${String(minutes)}m ago`
  }
  const hours = Math.round(minutes / 60)
  if (hours < 24) {
    return `${String(hours)}h ago`
  }
  return `${String(Math.round(hours / 24))}d ago`
}
