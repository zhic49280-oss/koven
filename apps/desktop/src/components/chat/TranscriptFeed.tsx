/**
 * 中栏对话流（03 §2.3-3）：
 * - Markdown 安全渲染（`markdown.ts` 先转义再白名单还原）；
 * - 工具调用折叠卡（`<details>`，绝不渲染 `[object Object]`）；
 * - 每条历史 turn 内联「从此检查点 Fork」（from_turn_id）；
 * - Wave 结算卡（来自 snapshot.runs[].waves，带 from_wave Fork）。
 */

import { useEffect, useRef } from 'react'
import type { JSX, ReactNode } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { ChatTurn } from '@/types/swarm'
import RoleAvatar from '@/components/sprites/RoleAvatar'
import { useRelativeLabel } from '@/components/sidebar/format'
import { renderMarkdown } from './markdown'
import { roleKey } from './roles'
import { formatDuration, summarizeToolRun } from './toolSummary'
import type { ToolGroup } from './toolSummary'
import type { WaveCardData } from './waves'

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

function attachmentLabel(row: Record<string, unknown>, index: number, t: Translate): string {
  const id = typeof row.id === 'string' ? row.id : `#${String(index)}`
  const mime = typeof row.mime === 'string' ? row.mime : ''
  return `${mime.startsWith('image/') ? t('chat.image') : t('chat.file')} · ${id}`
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
  web_fetch: 'tools.web_fetch',
}

function toolNameLabel(name: string, t: Translate): string {
  return t(TOOL_NAME_KEYS[name] ?? 'tools.other')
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

/**
 * 工具调用折叠行（UI_SPEC §5.1）：一条消息一轮只占一行，
 * 点开才逐条展开明细；计数与时长都来自真实 `tool_calls_json`。
 */
function ToolCallSummary({ tools }: { tools: ToolCallView[] }): JSX.Element {
  const t = useT()
  const run = summarizeToolRun(tools)
  const duration = run.durationMs === null ? '' : formatDuration(run.durationMs)
  return (
    <details className="ds-toolsum" data-testid="tool-summary">
      <summary className="ds-toolsum-row" aria-label={t('tool.sum.aria', { count: run.total })}>
        <span className="ds-toolsum-ico" aria-hidden="true">
          ⚙
        </span>
        <span className="ds-toolsum-text">
          {t('tool.sum.count', { count: run.total })}
          {run.groups.map((item) => (
            <span key={item.group}> · {t(TOOL_GROUP_KEYS[item.group], { n: item.count })}</span>
          ))}
          {duration.length > 0 ? <span> · {duration}</span> : null}
        </span>
        <span className="ds-toolsum-caret" aria-hidden="true">
          ›
        </span>
      </summary>
      <div className="ds-tool-rows">
        {tools.map((tool) => (
          <details key={tool.key} className="ds-tool-card">
            <summary className="ds-tool-summary">
              <span className="ds-tool-name">{toolNameLabel(tool.name, t)}</span>
              <span className={`ds-tool-status is-${tool.status}`}>{toolStatusLabel(tool.status, t)}</span>
            </summary>
            <pre className="ds-tool-json">{JSON.stringify(tool.payload, null, 2)}</pre>
          </details>
        ))}
      </div>
    </details>
  )
}

function MessageRow({
  turn,
  onForkTurn,
}: {
  turn: ChatTurn
  onForkTurn?: (turnId: string) => void
}): JSX.Element {
  const t = useT()
  const timeLabel = useRelativeLabel()
  const mine = turn.role === 'user'
  const tools = summarizeToolCalls(turn.tool_calls_json)
  const attachments = Array.isArray(turn.attachments_json) ? turn.attachments_json : []
  return (
    <article className={`ds-msg${mine ? ' is-user' : ''}`} data-testid="message-row">
      {mine ? null : <RoleAvatar role="architect" size={24} activity="idle" />}
      <div className="ds-msg-body">
        <div className="ds-msg-role">
          <span className="ds-msg-who">{roleText(turn.role, t)}</span>
          <span className="ds-msg-seq">#{String(turn.seq)}</span>
          <span className="ds-msg-time">{timeLabel(turn.created_at)}</span>
        </div>

        <div
          className="ds-msg-markdown"
          // 安全前提：renderMarkdown 先全量转义 HTML，再仅还原白名单标签。
          dangerouslySetInnerHTML={{ __html: renderMarkdown(turn.content) }}
        />

        {attachments.length > 0 ? (
          <div className="ds-msg-attachments">
            {attachments.map((row, index) => (
              <span key={attachmentLabel(row, index, t)} className="ds-attachment-chip">
                {attachmentLabel(row, index, t)}
              </span>
            ))}
          </div>
        ) : null}

        {tools.length > 0 ? <ToolCallSummary tools={tools} /> : null}

        {onForkTurn !== undefined ? (
          <div className="ds-msg-actions">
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
          </div>
        ) : null}
      </div>
    </article>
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
  /** 已发出但还没回显的用户消息（乐观气泡）。 */
  pendingText?: string | null
  empty?: ReactNode
  onForkTurn?: (turnId: string) => void
  onForkWave?: (wave: WaveCardData) => void
}

export default function TranscriptFeed({
  messages,
  waves,
  pendingText = null,
  empty,
  onForkTurn,
  onForkWave,
}: TranscriptFeedProps): JSX.Element {
  const t = useT()
  const feedRef = useRef<HTMLDivElement>(null)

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
  }, [messages.length, waves.length, pendingText])

  return (
    <div className="ds-feed" data-testid="transcript-feed" ref={feedRef}>
      <div className="ds-feed__inner">
        {messages.length === 0 && waves.length === 0 ? empty : null}

        {messages.map((turn) => (
          <MessageRow key={turn.id} turn={turn} onForkTurn={onForkTurn} />
        ))}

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
