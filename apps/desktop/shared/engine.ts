/**
 * 引擎配置的唯一事实源（主进程 / preload / 渲染层共用）。
 *
 * 桌面端只是壳：后端可以由本机 sidecar 提供（local），也可以指向 Linux 上的
 * `koven serve`（remote）。这里只放**纯函数**（URL 规整、配置校验、健康探测），
 * 不 import electron / node:fs，方便 vitest 直接覆盖；磁盘读写见
 * `electron/engine_config.ts`。
 *
 * 安全约定：
 * - token 只在内存与 `<userData>/engine.json` 之间流动，任何日志/错误消息都不拼接 token；
 * - 地址只接受 http/https，且拒绝带 userinfo（`http://user:pass@host`）的 URL；
 * - 健康探测的错误消息只包含状态码/网络错误文本，绝不回显 Authorization。
 */

export type EngineMode = 'local' | 'remote'

/** `<userData>/engine.json` 的持久化形状。 */
export interface EngineConfig {
  mode: EngineMode
  /** 远程服务根地址（不带尾部斜杠）；本地模式留空。 */
  url: string
  /** 远程 Bearer token；本地模式留空（本地 token 由主进程每次随机生成）。 */
  token: string
}

export type EngineConfigProblem = 'url_required' | 'url_invalid' | 'token_required'

/**
 * 远程探测的三种结论（外加本地配置非法）：
 * - `ok`            服务可达且 Bearer 通过；
 * - `unauthorized`  服务可达（health 200），但需鉴权的端点回 401/403 → 令牌错/缺失；
 * - `unreachable`   地址上没拿到可用响应（网络错误/超时/非 2xx 的 health）。
 */
export type EngineProbeOutcome = 'ok' | 'unauthorized' | 'unreachable' | 'invalid_url'

/** 健康探测结果：status 为 null 表示没拿到 HTTP 响应（网络错误/超时）。 */
export interface EngineTestResult {
  ok: boolean
  /** 机器可读结论；旧调用方不填时用 `probeOutcome()` 按 status 兜底推断。 */
  outcome?: EngineProbeOutcome
  status: number | null
  latencyMs: number
  message: string
}

/**
 * 取探测结论：优先用 `outcome`，否则按 HTTP 状态推断（兼容不填 outcome 的旧结果 /
 * 测试替身）。401/403 一律视为令牌问题，而不是「连不上」。
 */
export function probeOutcome(result: EngineTestResult): EngineProbeOutcome {
  if (result.outcome !== undefined) {
    return result.outcome
  }
  if (result.ok) {
    return 'ok'
  }
  if (result.status === 401 || result.status === 403) {
    return 'unauthorized'
  }
  return 'unreachable'
}

/** 当前生效的引擎状态；**不包含 token**，可安全回传渲染层做展示。 */
export interface EngineStatus {
  mode: EngineMode
  connected: boolean
  /** 已连接时的服务根地址；未连接为空串。 */
  baseUrl: string
  /** 未连接原因（已脱敏）；连接正常时为 null。 */
  error: string | null
  /** 机器可读的错误分类，渲染层据此做文案映射。 */
  errorCode: string | null
}

/** 保存引擎配置的结果：落盘后的配置 + 立即重连后的真实状态。 */
export interface EngineApplyResult {
  config: EngineConfig
  status: EngineStatus
}

export const DEFAULT_ENGINE_CONFIG: EngineConfig = Object.freeze({
  mode: 'local' as EngineMode,
  url: '',
  token: '',
})

/** 单次健康探测的超时时间。 */
export const ENGINE_PROBE_TIMEOUT_MS = 5000

export function isEngineMode(value: unknown): value is EngineMode {
  return value === 'local' || value === 'remote'
}

/**
 * 规整用户输入的地址：去空白、去尾部斜杠、丢弃 hash。
 *
 * 非法/非 http(s)/带 userinfo 的输入**原样返回**（仅 trim），这样用户能在设置里
 * 看到并修正自己填的内容；`engineConfigProblem()` 会把它判为非法。
 */
export function normalizeEngineUrl(raw: unknown): string {
  if (typeof raw !== 'string') {
    return ''
  }
  const trimmed = raw.trim()
  if (trimmed.length === 0) {
    return ''
  }
  let parsed: URL
  try {
    parsed = new URL(trimmed)
  } catch {
    return trimmed
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return trimmed
  }
  if (parsed.username.length > 0 || parsed.password.length > 0) {
    return trimmed
  }
  const base = `${parsed.protocol}//${parsed.host}${parsed.pathname}${parsed.search}`
  return base.replace(/\/+$/, '')
}

export function isValidEngineUrl(url: string): boolean {
  const trimmed = url.trim()
  if (trimmed.length === 0) {
    return false
  }
  let parsed: URL
  try {
    parsed = new URL(trimmed)
  } catch {
    return false
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return false
  }
  if (parsed.username.length > 0 || parsed.password.length > 0) {
    return false
  }
  return parsed.host.length > 0
}

/**
 * 远程模式的必填校验；本地模式永远返回 null。
 * 返回的是稳定 code，渲染层负责翻译，主进程负责映射成可读消息。
 */
export function engineConfigProblem(config: EngineConfig): EngineConfigProblem | null {
  if (config.mode !== 'remote') {
    return null
  }
  if (config.url.trim().length === 0) {
    return 'url_required'
  }
  if (!isValidEngineUrl(config.url)) {
    return 'url_invalid'
  }
  if (config.token.trim().length === 0) {
    return 'token_required'
  }
  return null
}

/** 把任意来源（磁盘 JSON / IPC 入参）收窄成 EngineConfig，不抛错。 */
export function normalizeEngineConfig(input: unknown): EngineConfig {
  const record =
    typeof input === 'object' && input !== null && !Array.isArray(input)
      ? (input as Record<string, unknown>)
      : {}
  return {
    mode: isEngineMode(record.mode) ? record.mode : 'local',
    url: normalizeEngineUrl(record.url),
    token: typeof record.token === 'string' ? record.token.trim() : '',
  }
}

/** 解析 engine.json 文本；损坏/非对象返回 null（调用方回退默认本地）。 */
export function parseEngineConfig(text: string): EngineConfig | null {
  let parsed: unknown
  try {
    parsed = JSON.parse(text) as unknown
  } catch {
    return null
  }
  if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
    return null
  }
  return normalizeEngineConfig(parsed)
}

/** 固定字段顺序 + 2 空格缩进，方便用户手工检查（不含任何额外字段）。 */
export function serializeEngineConfig(config: EngineConfig): string {
  const normalized = normalizeEngineConfig(config)
  return `${JSON.stringify(
    { mode: normalized.mode, url: normalized.url, token: normalized.token },
    null,
    2
  )}\n`
}

/** 健康检查 URL：配置里存服务根地址，端点统一在这里拼。 */
export function engineHealthUrl(baseUrl: string): string {
  return `${baseUrl.trim().replace(/\/+$/, '')}/api/v1/health`
}

/**
 * 带鉴权的探测 URL。
 *
 * 不能用 `/health`：那条路径在服务端永久豁免 Bearer，错 Token 也会 200。
 * `/system/ping` 走正常校验且开销极小（`/capabilities` 是重聚合，探测别用它），
 * 「测试连接」据此区分 401 与「连不上」。
 */
export function engineProbeUrl(baseUrl: string): string {
  return `${baseUrl.trim().replace(/\/+$/, '')}/api/v1/system/ping`
}

export interface EngineProbeOptions {
  timeoutMs?: number
  /** 测试注入点；默认全局 fetch。 */
  fetchImpl?: typeof fetch
  /** 测试注入点；默认 Date.now。 */
  now?: () => number
}

function probeErrorMessage(error: unknown, timeoutMs: number): string {
  const timedOut =
    error instanceof Error && (error.name === 'TimeoutError' || error.name === 'AbortError')
  const reason = error instanceof Error ? error.message : String(error)
  return timedOut ? `timeout after ${timeoutMs}ms` : reason
}

/**
 * 两段式探测远程引擎（每段独立超时，错误消息绝不含 token）：
 *
 * 1. `GET {url}/api/v1/health`（匿名，服务端豁免 Bearer）——先确认这个地址上
 *    真的是 Koven 且在响应。拿不到响应 / 非 2xx → `unreachable`；
 * 2. `GET {url}/api/v1/system/ping`（带 Bearer，走正常鉴权）——401/403 →
 *    `unauthorized`（地址对、令牌错），2xx → `ok`，其余 → `unreachable`。
 *
 * 返回**真实** HTTP 状态码与两段合计耗时；任何失败都不会被伪装成成功。
 */
export async function probeEngine(
  input: { url: string; token: string },
  options: EngineProbeOptions = {}
): Promise<EngineTestResult> {
  const fetchImpl = options.fetchImpl ?? fetch
  const now = options.now ?? ((): number => Date.now())
  const timeoutMs = options.timeoutMs ?? ENGINE_PROBE_TIMEOUT_MS
  if (!isValidEngineUrl(input.url)) {
    return { ok: false, outcome: 'invalid_url', status: null, latencyMs: 0, message: 'invalid_url' }
  }

  const started = now()
  const elapsed = (): number => Math.max(0, Math.round(now() - started))
  const signal = (): AbortSignal => AbortSignal.timeout(timeoutMs)

  // 第一段：匿名健康检查，只判断「地址上有没有活着的 Koven」。
  let health: Response
  try {
    health = await fetchImpl(engineHealthUrl(input.url), {
      method: 'GET',
      headers: { Accept: 'application/json' },
      cache: 'no-store',
      signal: signal(),
    })
  } catch (error) {
    return {
      ok: false,
      outcome: 'unreachable',
      status: null,
      latencyMs: elapsed(),
      message: probeErrorMessage(error, timeoutMs),
    }
  }
  if (!health.ok) {
    return {
      ok: false,
      outcome: 'unreachable',
      status: health.status,
      latencyMs: elapsed(),
      message: `health HTTP ${health.status}`,
    }
  }

  // 第二段：带 Bearer 的端点，401/403 才能说明令牌问题。
  let ping: Response
  try {
    ping = await fetchImpl(engineProbeUrl(input.url), {
      method: 'GET',
      headers: {
        Accept: 'application/json',
        Authorization: `Bearer ${input.token}`,
      },
      cache: 'no-store',
      signal: signal(),
    })
  } catch (error) {
    return {
      ok: false,
      outcome: 'unreachable',
      status: null,
      latencyMs: elapsed(),
      message: probeErrorMessage(error, timeoutMs),
    }
  }

  const latencyMs = elapsed()
  if (ping.status === 401 || ping.status === 403) {
    return {
      ok: false,
      outcome: 'unauthorized',
      status: ping.status,
      latencyMs,
      message: `unauthorized (HTTP ${ping.status})`,
    }
  }
  if (!ping.ok) {
    return {
      ok: false,
      outcome: 'unreachable',
      status: ping.status,
      latencyMs,
      message: `HTTP ${ping.status}`,
    }
  }

  let bodyStatus = ''
  try {
    const payload: unknown = await ping.json()
    if (typeof payload === 'object' && payload !== null && !Array.isArray(payload)) {
      const status = (payload as Record<string, unknown>).status
      bodyStatus = typeof status === 'string' ? status : ''
    }
  } catch {
    // 响应体不是 JSON：仍然以 HTTP 状态码为准。
  }

  return {
    ok: true,
    outcome: 'ok',
    status: ping.status,
    latencyMs,
    message: bodyStatus.length > 0 ? `status=${bodyStatus}` : 'ok',
  }
}
