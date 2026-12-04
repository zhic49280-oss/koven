/**
 * 渲染层崩溃日志的纯逻辑（B-B4）。
 *
 * 说明：
 * - **只写本机**：日志由 Electron 主进程追加到数据根 `logs/renderer-crash.log`，
 *   不联网、不上报；
 * - 渲染层可能把 URL / 错误消息带进来，落盘前统一脱敏（Bearer、`sk-*`、`AIza*`、
 *   `ghp_*`、`key=value`、URL userinfo），与后端诊断包同一安全边界；
 * - 这里是纯函数（无 Electron / DOM 依赖），主进程与渲染层共用；单测直接验格式与脱敏。
 */

export const RENDERER_CRASH_LOG_NAME = 'renderer-crash.log'
export const CRASH_LOG_MAX_TEXT = 8000

export interface CrashLogEntry {
  timestamp: string
  kind: string
  message: string
  stack: string
  source: string
  line: number | null
  column: number | null
}

const SECRET_VALUE_RULES: readonly [RegExp, string][] = [
  [/(Bearer\s+)(\S+)/gi, '$1[REDACTED]'],
  [/sk-[A-Za-z0-9_-]{4,}/g, 'sk-[REDACTED]'],
  [/AIza[0-9A-Za-z_-]{4,}/g, 'AIza[REDACTED]'],
  [/ghp_[A-Za-z0-9_]{4,}/g, 'ghp_[REDACTED]'],
  [/\b(api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|client[_-]?secret|password|passwd)\b(\s*[:=]\s*)([^\s"',;]+)/gi, '$1$2[REDACTED]'],
  [/\b(https?:\/\/)([^/\s:@]+):([^@\s/]+)@/gi, '$1[REDACTED]@'],
]

/** 任何进入崩溃日志的文本都先截断再脱敏；不假设错误对象一定干净。 */
export function redactCrashText(value: unknown, limit = CRASH_LOG_MAX_TEXT): string {
  const raw = typeof value === 'string' ? value : value === undefined || value === null ? '' : String(value)
  let text = raw.slice(0, limit)
  for (const [pattern, replacement] of SECRET_VALUE_RULES) {
    text = text.replace(pattern, replacement)
  }
  return text
}

function text(value: unknown): string {
  // 错误消息可能含换行/控制字符；压成单行，保证 jsonl 一行一条。
  return redactCrashText(value).replace(/\s+/g, ' ').trim()
}

function finiteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.trunc(value) : null
}

function timestampOf(value: unknown, now: Date): string {
  if (typeof value === 'string' && value.length > 0 && Number.isFinite(Date.parse(value))) {
    return new Date(value).toISOString()
  }
  return now.toISOString()
}

/**
 * 把任意输入收窄成可落盘的崩溃条目；`kind` 与 `message` 至少有一个非空，否则返回 null。
 * 不会因为字段缺失而编造内容。
 */
export function sanitizeCrashEntry(raw: unknown, now = new Date()): CrashLogEntry | null {
  if (typeof raw !== 'object' || raw === null) {
    return null
  }
  const record = raw as Record<string, unknown>
  const kind = text(record.kind).slice(0, 80)
  const message = text(record.message)
  const stack = text(record.stack)
  if (kind.length === 0 || (message.length === 0 && stack.length === 0)) {
    return null
  }
  return {
    timestamp: timestampOf(record.timestamp, now),
    kind,
    message: message.slice(0, 2000),
    stack: stack.slice(0, 6000),
    source: text(record.source).slice(0, 1000),
    line: finiteNumber(record.line),
    column: finiteNumber(record.column),
  }
}

/** JSONL 一行；非法输入返回 null（调用方不应写入空行）。 */
export function formatCrashLogLine(raw: unknown, now = new Date()): string | null {
  const entry = sanitizeCrashEntry(raw, now)
  return entry === null ? null : `${JSON.stringify(entry)}\n`
}
