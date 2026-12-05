/**
 * 本轮结果卡（P3）。
 *
 * 中栏在 run 结束（completed / interrupted / blocked / failed）后给一句结论、
 * 改动文件、依据数与失败原因；数据全部来自 `snapshot.runs`，**缺什么就写什么**：
 * 没有总结写「本次没有生成总结」，没有文件写「没有文件改动」，没有错误码/原因
 * 就不显示那一行——不补 0、不合成结论。
 *
 * 视觉复用对话流已有的 `ds-wave-card` 结算卡（同一套 token / 卡片密度），
 * 只按 phase 改左条颜色，不新造一套卡片。
 */

import { useMemo } from 'react'
import type { JSX } from 'react'
import type { SnapshotRun } from '@/api/client'
import type { Card, ChatTurn } from '@/types/swarm'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { isWorkspaceWriteTool, toolNameOf } from './toolSummary'
import { selectToolLogs, useTeam } from '@/stores/teamStore'

export const TERMINAL_PHASES = ['completed', 'interrupted', 'blocked', 'failed'] as const
export type TerminalPhase = (typeof TERMINAL_PHASES)[number]

export const PHASE_KEYS: Record<TerminalPhase, MessageKey> = {
  completed: 'chat.runSummary.phase.completed',
  interrupted: 'chat.runSummary.phase.interrupted',
  blocked: 'chat.runSummary.phase.blocked',
  failed: 'chat.runSummary.phase.failed',
}

/** 卡片可能来自旧快照；未知字段一律按缺失处理。 */
type UnknownRecord = Record<string, unknown>

const FILE_KEYS = ['changed_files', 'files_touched'] as const
/** run 行上 v8 收口摘要拍平后的文件字段名（`files`）；卡片仍只认 FILE_KEYS。 */
const RUN_FILE_KEYS = [...FILE_KEYS, 'files'] as const
const SUMMARY_KEYS = ['summary', 'final_summary', 'result_summary', 'outcome_summary'] as const

function asRecord(value: unknown): UnknownRecord | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as UnknownRecord)
    : null
}

function readText(record: UnknownRecord | null, keys: readonly string[]): string | null {
  if (record === null) {
    return null
  }
  for (const key of keys) {
    const value = record[key]
    if (typeof value === 'string' && value.trim().length > 0) {
      return value.trim()
    }
  }
  return null
}

function readStringList(record: UnknownRecord | null, keys: readonly string[]): string[] {
  if (record === null) {
    return []
  }
  const out: string[] = []
  for (const key of keys) {
    const value = record[key]
    if (!Array.isArray(value)) {
      continue
    }
    for (const item of value) {
      if (typeof item === 'string' && item.trim().length > 0) {
        out.push(item.trim())
      }
    }
  }
  return out
}

/** 同一文件可能同时出现在 run / 多张卡 / handle 里：保序去重。 */
function uniqueFiles(lists: readonly string[][]): string[] {
  const seen = new Set<string>()
  const files: string[] = []
  for (const list of lists) {
    for (const file of list) {
      if (!seen.has(file)) {
        seen.add(file)
        files.push(file)
      }
    }
  }
  return files
}

export function terminalPhaseOf(phase: string | undefined | null): TerminalPhase | null {
  const value = String(phase ?? '').trim().toLowerCase()
  return (TERMINAL_PHASES as readonly string[]).includes(value) ? (value as TerminalPhase) : null
}

function runClock(run: SnapshotRun): number {
  const updated = typeof run.updated_at === 'number' ? run.updated_at : 0
  const created = typeof run.created_at === 'number' ? run.created_at : 0
  return Math.max(updated, created)
}

/** 会话里「最近一轮」；它若还在跑就不出结果卡（否则会展示上一轮的旧结果）。 */
export function selectFinishedRun(runs: readonly SnapshotRun[]): SnapshotRun | null {
  let latest: SnapshotRun | null = null
  for (const run of runs) {
    if (latest === null || runClock(run) >= runClock(latest)) {
      latest = run
    }
  }
  return latest !== null && terminalPhaseOf(latest.phase) !== null ? latest : null
}

function cardsOf(run: SnapshotRun): Card[] {
  const cards: Card[] = []
  for (const wave of run.waves ?? []) {
    for (const card of wave.cards ?? []) {
      cards.push(card)
    }
  }
  return cards
}

function cardFiles(card: Card): string[] {
  const record = card as unknown as UnknownRecord
  const handle = asRecord(record.handle_json)
  return [...readStringList(record, FILE_KEYS), ...readStringList(handle, FILE_KEYS)]
}

function cardEvidenceCount(card: Card): number {
  const record = card as unknown as UnknownRecord
  const direct = record.evidence_count
  if (typeof direct === 'number' && Number.isFinite(direct)) {
    return Math.max(0, Math.round(direct))
  }
  const handle = asRecord(record.handle_json)
  const fromHandle = handle?.evidence_count
  if (typeof fromHandle === 'number' && Number.isFinite(fromHandle)) {
    return Math.max(0, Math.round(fromHandle))
  }
  return 0
}

/** 解析后端返回的 JSON 字符串字段（v8 的 `summary_json` 就是字符串）。失败返回 null。 */
function parseJsonRecord(value: unknown): UnknownRecord | null {
  if (typeof value !== 'string' || value.trim() === '') {
    return null
  }
  try {
    return asRecord(JSON.parse(value))
  } catch {
    return null
  }
}

function summaryRecordOf(run: SnapshotRun): UnknownRecord | null {
  // 后端 snapshot 现在会拍平 `summary/files/error_code`；`summary_json` 仅作旧后端兜底。
  return parseJsonRecord((run as unknown as UnknownRecord).summary_json)
}

function runConclusion(run: SnapshotRun): string | null {
  const record = run as unknown as UnknownRecord
  // 后端 `list_runs` 返回的是 `summary_json`（JSON 文本）：旧后端也要能读出结论。
  const summary = summaryRecordOf(run)
  const direct = readText(record, SUMMARY_KEYS) ?? readText(summary, SUMMARY_KEYS)
  if (direct !== null) {
    return direct
  }
  // 兼容 `result: { summary }` 形状；没有就是没有。
  return readText(asRecord(record.result), ['summary', 'message', 'conclusion'])
}

function runFiles(run: SnapshotRun, cards: readonly Card[]): string[] {
  const record = run as unknown as UnknownRecord
  const summary = summaryRecordOf(run)
  return uniqueFiles([
    readStringList(record, RUN_FILE_KEYS),
    readStringList(summary, RUN_FILE_KEYS),
    ...cards.map(cardFiles),
  ])
}

function runError(
  run: SnapshotRun,
  cards: readonly Card[]
): { code: string | null; reason: string | null } {
  const record = run as unknown as UnknownRecord
  const summary = summaryRecordOf(run)
  const errorRecord = asRecord(record.error)
  let code = readText(record, ['error_code', 'failure_code', 'blocked_code']) ?? readText(summary, ['error_code'])
  let reason = readText(record, ['error_message', 'blocked_reason', 'failure_reason', 'error'])
  if (errorRecord !== null) {
    code = code ?? readText(errorRecord, ['code', 'error_code'])
    reason = reason ?? readText(errorRecord, ['message', 'detail', 'reason'])
  }
  if (reason === null) {
    // run 上没写原因时，退回卡片上的真实 blocked / 打回原因。
    for (const card of cards) {
      const cardReason = readText(card as unknown as UnknownRecord, [
        'blocked_reason',
        'last_rejection_reason',
      ])
      if (cardReason !== null) {
        reason = cardReason
        break
      }
    }
  }
  return { code, reason }
}

export interface RunSummaryData {
  phase: TerminalPhase
  /** null = 快照里没有总结字段（渲染时写「本次没有生成总结」）。 */
  conclusion: string | null
  files: string[]
  evidenceCount: number
  errorCode: string | null
  errorReason: string | null
}

/** 实时工具日志的最小形状（`ToolLogView` 结构兼容，测试只需给这两个字段）。 */
export interface RoundToolLog {
  tool: string
  cardId: string | null
}

const EMPTY_MESSAGES: readonly ChatTurn[] = []

/**
 * 本轮是否真的产生过写操作（写/改/删文件或跑命令）。
 *
 * 两个来源都只认「属于本轮」的记录，宁可漏报也不把别的轮次算进来：
 * - `chat_turns`：只看 `run_id` 与本轮相同的 turn 的 `tool_calls_json`；
 * - 实时工具日志：只看 `cardId` 属于本轮卡片的条目（worker 的写操作走这里）。
 * 归属缺失一律不算。
 */
export function runHasWorkspaceWrites(
  run: SnapshotRun,
  messages: readonly ChatTurn[],
  toolLogs: readonly RoundToolLog[]
): boolean {
  const runId = String(run.id ?? '')
  if (runId.length > 0) {
    for (const turn of messages) {
      if (String(turn.run_id ?? '') !== runId) {
        continue
      }
      for (const call of turn.tool_calls_json ?? []) {
        if (isWorkspaceWriteTool(toolNameOf(call))) {
          return true
        }
      }
    }
  }

  const cardIds = new Set(cardsOf(run).map((card) => String(card.id)))
  for (const log of toolLogs) {
    if (log.cardId === null || !cardIds.has(String(log.cardId))) {
      continue
    }
    if (isWorkspaceWriteTool(log.tool)) {
      return true
    }
  }
  return false
}

export function summarizeRun(run: SnapshotRun): RunSummaryData | null {
  const phase = terminalPhaseOf(run.phase)
  if (phase === null) {
    return null
  }
  const cards = cardsOf(run)
  const evidenceCount = cards.reduce((sum, card) => sum + cardEvidenceCount(card), 0)
  const failure = phase === 'completed' ? { code: null, reason: null } : runError(run, cards)
  return {
    phase,
    conclusion: runConclusion(run),
    files: runFiles(run, cards),
    evidenceCount,
    errorCode: failure.code,
    errorReason: failure.reason,
  }
}

export interface RunSummaryProps {
  run: SnapshotRun
  /** 会话对话流：只取 `run_id` 与本轮相同的 turn 的 `tool_calls_json`。 */
  messages?: readonly ChatTurn[]
  /** 覆盖实时工具日志来源（测试用）；缺省读团队 store 里本会话的真实日志。 */
  toolLogs?: readonly RoundToolLog[]
}

/**
 * 结果卡本体。非终态 run 直接不渲染（调用方也可用 `selectFinishedRun` 先过滤）。
 */
export default function RunSummary({
  run,
  messages = EMPTY_MESSAGES,
  toolLogs,
}: RunSummaryProps): JSX.Element | null {
  const t = useT()
  // 只在本轮结束后才挂载：在这里订阅实时工具日志，避免整棵 App 随工具事件重渲染。
  const liveToolLogs = useTeam(selectToolLogs)
  const effectiveToolLogs = toolLogs ?? liveToolLogs
  const data = useMemo(() => summarizeRun(run), [run])
  // 停止后是否要说明「文件还在」：只有本轮真的写过才说，纯对话保持安静。
  const hasWrites = useMemo(
    () => runHasWorkspaceWrites(run, messages, effectiveToolLogs),
    [run, messages, effectiveToolLogs]
  )
  if (data === null) {
    return null
  }
  const phaseLabel = t(PHASE_KEYS[data.phase])
  const hasError = data.errorCode !== null || data.errorReason !== null
  const showRetained = data.phase === 'interrupted' && hasWrites
  return (
    <div className="ds-run-summary-slot">
      <section
        className="ds-wave-card ds-run-summary"
        data-testid="run-summary"
        data-phase={data.phase}
        aria-label={t('chat.runSummary.aria')}
      >
        <header className="ds-wave-head">
          <h2 className="ds-run-summary__title">
            {t('chat.runSummary.title', { phase: phaseLabel })}
          </h2>
        </header>

        <p className="ds-run-summary__conclusion" data-testid="run-summary-conclusion">
          {data.conclusion ?? t('chat.runSummary.noSummary')}
        </p>

        {showRetained ? (
          <p className="ds-run-summary__retained" data-testid="run-summary-retained" role="status">
            {t('chat.runSummary.stoppedFilesRetained')}
          </p>
        ) : null}

        {hasError ? (
          <p className="ds-run-summary__error" data-testid="run-summary-error">
            <span className="ds-run-summary__error-label">{t('chat.runSummary.error')}</span>
            {data.errorCode !== null ? (
              <code className="ds-run-summary__code">{data.errorCode}</code>
            ) : null}
            {data.errorReason !== null ? (
              <span className="ds-run-summary__error-text">{data.errorReason}</span>
            ) : null}
          </p>
        ) : null}

        <div className="ds-run-summary__row">
          <span className="ds-run-summary__label">{t('chat.runSummary.files')}</span>
          <span data-testid="run-summary-files">
            {data.files.length > 0
              ? t('chat.runSummary.fileCount', { count: data.files.length })
              : t('chat.runSummary.noFiles')}
          </span>
        </div>

        {data.files.length > 0 ? (
          <details className="ds-run-summary__evidence" data-testid="run-summary-evidence">
            <summary className="ds-run-summary__evidence-summary">
              <span>{t('chat.runSummary.evidence', { count: data.evidenceCount })}</span>
              <span className="ds-run-summary__caret" aria-hidden="true">
                ›
              </span>
            </summary>
            <div className="ds-run-summary__evidence-body">
              <span className="ds-run-summary__label">{t('chat.runSummary.files')}</span>
              <ul className="ds-run-summary__file-list">
                {data.files.map((file) => (
                  <li key={file}>{file}</li>
                ))}
              </ul>
            </div>
          </details>
        ) : (
          <span className="ds-run-summary__evidence is-quiet">
            {t('chat.runSummary.evidence', { count: data.evidenceCount })}
          </span>
        )}
      </section>
    </div>
  )
}
