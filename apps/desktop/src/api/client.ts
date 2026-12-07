/**
 * 本地 FastAPI REST 客户端（P4-03）。
 *
 * 约定（docs/design/03 §4.3）：
 * - 所有请求都走 `window.ds.getRuntime()` 拿 `{baseUrl, token}`（本地 token 只在主进程
 *   内存，远程 token 由主进程存在本机 engine.json；两者都不落 localStorage）；
 *   渲染层绝不拼接端口或读取环境变量；
 * - 统一错误类型 `ApiError`：HTTP 状态 + 后端 `detail.code/message/hint`（见
 *   `backend/koven/api/errors.py`），调用方只需 catch 一种；
 * - 全部返回类型显式声明，禁止 `any`；后端字段保持 snake_case（与 `types/swarm.ts`
 *   及 `schemas.py` 一致）。
 */

import type {
  ApiErrorDetail,
  BoardMessage,
  Card,
  CardRejection,
  ChatTurn,
  Project,
  Run,
  SwarmSession,
} from '@/types/swarm'

export const API_PREFIX = '/api/v1'

/** preload 暴露的运行时信息；`baseUrl` 形如 `http://127.0.0.1:51234`。 */
export interface RuntimeInfo {
  baseUrl: string
  token: string
  /** 当前引擎形态；旧版主进程可能不返回该字段。 */
  mode?: 'local' | 'remote'
}

/** 统一 REST 错误。`status === 0` 表示请求还没发出（无 runtime / 网络层失败）。 */
export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly hint: string
  readonly path: string
  /**
   * 后端 `detail` 里的附加字段（如 409 的 `expected_sha256` / `current_sha256`、
   * 目标拦截的 `target_path`）。仅用于展示，调用方仍以 `code` 为唯一分支依据。
   */
  readonly details: Record<string, unknown>

  constructor(
    status: number,
    code: string,
    message: string,
    path: string,
    hint = '',
    details: Record<string, unknown> = {}
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.hint = hint
    this.path = path
    this.details = details
  }
}

function runtimeUnavailable(path: string, reason: string): ApiError {
  return new ApiError(
    0,
    'RUNTIME_UNAVAILABLE',
    `后端运行时不可用：${reason}`,
    path,
    '请确认 Sidecar 已启动；桌面端外（纯浏览器）仅用于 UI 冒烟。'
  )
}

/**
 * 主进程明确告知引擎不可用时（远程地址不可达 / 本地 sidecar 启动失败），
 * 不再用「空 baseUrl」这种模糊说法，直接把真实原因抛给调用方。
 */
function engineUnavailable(path: string, runtime: DsRuntimeLike): ApiError {
  const remote = runtime.mode === 'remote'
  return new ApiError(
    0,
    runtime.errorCode ?? (remote ? 'ENGINE_UNREACHABLE' : 'ENGINE_START_FAILED'),
    runtime.error ?? (remote ? '远程引擎不可用' : '本地引擎不可用'),
    path,
    remote
      ? '请在 设置 → 通用 → 引擎 检查远程地址与访问令牌。'
      : '请确认 Sidecar 已启动；桌面端外（纯浏览器）仅用于 UI 冒烟。'
  )
}

interface DsRuntimeLike {
  baseUrl: string
  token: string
  mode?: 'local' | 'remote'
  error?: string | null
  errorCode?: string | null
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isApiErrorDetail(value: unknown): value is ApiErrorDetail {
  return (
    isRecord(value) &&
    typeof value.code === 'string' &&
    typeof value.message === 'string' &&
    (typeof value.hint === 'string' || value.hint === undefined)
  )
}

/**
 * 解析一次 runtime 并缓存；Sidecar 崩溃重启会换端口，`resetRuntimeCache()` 由
 * 重连逻辑在你确认端口失效后调用。
 */
let cachedRuntime: Promise<RuntimeInfo> | null = null

export function resetRuntimeCache(): void {
  cachedRuntime = null
}

export const WEB_GATEWAY_STORAGE_KEY = 'koven-web-gateway'

export interface WebRuntimeConfig {
  baseUrl: string
  token: string
}

function readEnvGateway(): WebRuntimeConfig | null {
  const env = (import.meta as ImportMeta & { env?: Record<string, string | undefined> }).env
  if (!env) {
    return null
  }
  const baseUrl = typeof env.VITE_KOVEN_API_URL === 'string' ? env.VITE_KOVEN_API_URL.trim() : ''
  const token = typeof env.VITE_KOVEN_TOKEN === 'string' ? env.VITE_KOVEN_TOKEN.trim() : ''
  if (!baseUrl) {
    return null
  }
  return { baseUrl: baseUrl.replace(/\/+$/, ''), token }
}

function consumeHashGatewayToken(): WebRuntimeConfig | null {
  if (typeof window === 'undefined' || !window.location) {
    return null
  }
  const hash = typeof window.location.hash === 'string' ? window.location.hash : ''
  if (!hash.startsWith('#') || hash.length <= 1) {
    return null
  }
  const params = new URLSearchParams(hash.slice(1))
  const token = (params.get('gateway_token') ?? '').trim()
  const origin = (window.location.origin ?? '').trim()
  if (!token || !origin || origin === 'null') {
    return null
  }
  const config: WebRuntimeConfig = { baseUrl: origin.replace(/\/+$/, ''), token }
  if (typeof window.sessionStorage !== 'undefined') {
    try {
      window.sessionStorage.setItem(WEB_GATEWAY_STORAGE_KEY, JSON.stringify(config))
    } catch {
      // Ignore storage failures and still return the active config.
    }
  }
  try {
    const cleanUrl = `${window.location.pathname ?? '/'}${window.location.search ?? ''}`
    window.history?.replaceState?.(null, '', cleanUrl)
  } catch {
    // Ignore history API errors in restricted environments.
  }
  return config
}

/** Read Web gateway credentials from URL hash bootstrap, sessionStorage, or Vite env. */
export function getWebRuntimeConfig(): WebRuntimeConfig | null {
  const fromHash = consumeHashGatewayToken()
  if (fromHash !== null) {
    return fromHash
  }
  if (typeof window !== 'undefined' && typeof window.sessionStorage !== 'undefined') {
    try {
      const raw = window.sessionStorage.getItem(WEB_GATEWAY_STORAGE_KEY)
      if (raw) {
        const parsed: unknown = JSON.parse(raw)
        if (isRecord(parsed) && typeof parsed.baseUrl === 'string' && parsed.baseUrl.trim().length > 0) {
          return {
            baseUrl: parsed.baseUrl.trim().replace(/\/+$/, ''),
            token: typeof parsed.token === 'string' ? parsed.token.trim() : '',
          }
        }
      }
    } catch {
      // Ignore malformed sessionStorage payload and fall through to env / unavailable.
    }
  }
  return readEnvGateway()
}

export function setWebRuntimeConfig(config: WebRuntimeConfig): void {
  const normalized: WebRuntimeConfig = {
    baseUrl: config.baseUrl.trim().replace(/\/+$/, ''),
    token: config.token.trim(),
  }
  if (typeof window !== 'undefined' && typeof window.sessionStorage !== 'undefined') {
    window.sessionStorage.setItem(WEB_GATEWAY_STORAGE_KEY, JSON.stringify(normalized))
  }
  resetRuntimeCache()
}

export function clearWebRuntimeConfig(): void {
  if (typeof window !== 'undefined' && typeof window.sessionStorage !== 'undefined') {
    window.sessionStorage.removeItem(WEB_GATEWAY_STORAGE_KEY)
  }
  resetRuntimeCache()
}

export function resolveRuntime(): Promise<RuntimeInfo> {
  if (cachedRuntime !== null) {
    return cachedRuntime
  }
  const path = '/runtime'
  const started = (async (): Promise<RuntimeInfo> => {
    if (typeof window === 'undefined') {
      throw runtimeUnavailable(path, '当前不在渲染进程')
    }
    const bridge = window.ds
    if (bridge !== undefined) {
      if (typeof bridge.getRuntime !== 'function') {
        throw runtimeUnavailable(path, 'preload 桥未注入（window.ds.getRuntime 缺失）')
      }
      const runtime = await bridge.getRuntime()
      if (runtime !== null && typeof runtime.error === 'string' && runtime.error.length > 0) {
        throw engineUnavailable(path, runtime)
      }
      if (runtime === null || typeof runtime.baseUrl !== 'string' || runtime.baseUrl.length === 0) {
        throw runtimeUnavailable(path, 'getRuntime() 返回空 baseUrl')
      }
      return {
        baseUrl: runtime.baseUrl.replace(/\/+$/, ''),
        token: runtime.token,
        mode: runtime.mode,
      }
    }
    const web = getWebRuntimeConfig()
    if (web !== null) {
      return { baseUrl: web.baseUrl, token: web.token, mode: 'remote' }
    }
    throw runtimeUnavailable(path, 'Web gateway is not configured')
  })()
  cachedRuntime = started
  // Clear cached promise on rejection so callers can retry.
  started.catch(() => {
    if (cachedRuntime === started) {
      cachedRuntime = null
    }
  })
  return started
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  /** `/api/v1` 之后的部分，如 `/projects`。 */
  path: string
  body?: unknown
  signal?: AbortSignal
  /** Explicit gateway target (used by GatewayModal before saving to engine.json). */
  runtimeOverride?: RuntimeInfo
}

function extractErrorDetail(payload: unknown): {
  code: string
  message: string
  hint: string
  details: Record<string, unknown>
} {
  if (isRecord(payload)) {
    const detail = payload.detail
    if (isApiErrorDetail(detail)) {
      const { code, message, hint, ...rest } = detail
      return { code, message, hint: hint ?? '', details: rest }
    }
    if (typeof detail === 'string') {
      return { code: 'HTTP_ERROR', message: detail, hint: '', details: {} }
    }
    if (typeof payload.message === 'string') {
      return { code: 'HTTP_ERROR', message: payload.message, hint: '', details: {} }
    }
  }
  if (typeof payload === 'string' && payload.length > 0) {
    return { code: 'HTTP_ERROR', message: payload, hint: '', details: {} }
  }
  return { code: 'HTTP_ERROR', message: '请求失败（响应体不可解析）', hint: '', details: {} }
}

async function readJson(response: Response): Promise<unknown> {
  const text = await response.text()
  if (text.length === 0) {
    return null
  }
  try {
    return JSON.parse(text) as unknown
  } catch {
    return text
  }
}

/**
 * 唯一请求入口：注入 Bearer token、统一错误、JSON 编解码。
 * `T` 由调用方按后端契约声明；不做运行时 schema 校验（P4-03 范围）。
 */
export async function apiRequest<T>(options: RequestOptions): Promise<T> {
  const { method = 'GET', path, body, signal, runtimeOverride } = options
  const fullPath = `${API_PREFIX}${path}`
  const runtime = runtimeOverride
    ? {
        baseUrl: runtimeOverride.baseUrl.trim().replace(/\/+$/, ''),
        token: runtimeOverride.token.trim(),
        mode: runtimeOverride.mode,
      }
    : await resolveRuntime()

  const headers: Record<string, string> = {
    Accept: 'application/json',
    Authorization: `Bearer ${runtime.token}`,
  }
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
  }

  let response: Response
  try {
    response = await fetch(`${runtime.baseUrl}${fullPath}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error
    }
    const reason = error instanceof Error ? error.message : String(error)
    throw new ApiError(0, 'NETWORK_ERROR', `无法连接本地引擎：${reason}`, fullPath, '请确认 Sidecar 仍在运行。')
  }

  const payload = await readJson(response)
  if (!response.ok) {
    const detail = extractErrorDetail(payload)
    throw new ApiError(
      response.status,
      detail.code,
      detail.message,
      fullPath,
      detail.hint,
      detail.details
    )
  }
  return payload as T
}

export function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  return apiRequest<T>({ method: 'GET', path, signal })
}

/** 二进制下载（诊断 zip 等）：不经过 JSON 解析，保留原始字节与附件文件名。 */
export interface BinaryResponse {
  bytes: Uint8Array
  filename: string
}

/** 从 `Content-Disposition` 取安全文件名；缺失/损坏时回退到调用方给的默认名。 */
export function attachmentFilename(header: string | null, fallback: string): string {
  const match = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(header ?? '')
  if (match === null) {
    return fallback
  }
  try {
    const decoded = decodeURIComponent(match[1].trim())
    const base = decoded.split(/[\\/]/).pop() ?? ''
    return base.length > 0 ? base : fallback
  } catch {
    return fallback
  }
}

export async function getBinary(
  path: string,
  fallbackFilename: string,
  signal?: AbortSignal
): Promise<BinaryResponse> {
  const fullPath = `${API_PREFIX}${path}`
  const runtime = await resolveRuntime()

  let response: Response
  try {
    response = await fetch(`${runtime.baseUrl}${fullPath}`, {
      method: 'GET',
      headers: { Accept: 'application/zip', Authorization: `Bearer ${runtime.token}` },
      signal,
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error
    }
    throw runtimeUnavailable(fullPath, error instanceof Error ? error.message : String(error))
  }

  if (!response.ok) {
    const detail = extractErrorDetail(await readJson(response))
    throw new ApiError(
      response.status,
      detail.code,
      detail.message,
      fullPath,
      detail.hint,
      detail.details
    )
  }

  return {
    bytes: new Uint8Array(await response.arrayBuffer()),
    filename: attachmentFilename(response.headers.get('content-disposition'), fallbackFilename),
  }
}

export function postJson<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  return apiRequest<T>({ method: 'POST', path, body, signal })
}

export function putJson<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  return apiRequest<T>({ method: 'PUT', path, body, signal })
}

export function patchJson<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  return apiRequest<T>({ method: 'PATCH', path, body, signal })
}

export function deleteJson<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  return apiRequest<T>({ method: 'DELETE', path, ...(body !== undefined ? { body } : {}), signal })
}

/* ---------------------------------------------------------------------------
   领域端点（只声明 P4-03 需要的读写；P4-04/05 在此之上扩展 queries）
   ------------------------------------------------------------------------- */

export function listProjects(signal?: AbortSignal): Promise<Project[]> {
  return getJson<Project[]>('/projects', signal)
}

/*
 * 会话列表不在这里：唯一入口是 `components/sidebar/sidebarApi.ts` 的
 * `listSessions(projectId)`（按项目取数，P3）。同一个端点不保留第二份实现。
 */

/** `GET /sessions/{id}` 单会话详情（左侧列表点选后补全 activeSession 用）。 */
export function getSession(sessionId: string, signal?: AbortSignal): Promise<SwarmSession> {
  return getJson<SwarmSession>(`/sessions/${encodeURIComponent(sessionId)}`, signal)
}

/* ------------------------------ snapshot 形状 ----------------------------- */

export interface SnapshotTurnSummary {
  seq: number
  role: string
  excerpt: string
  truncated: boolean
}

export type SnapshotAnchorStatus = 'fresh' | 'stale' | 'missing' | 'unknown'

/** `SessionSnapshotOut.anchors`：计数 + 最多 5000 条概览（不含哈希正文）。 */
export interface SnapshotAnchorOverview {
  fresh: number
  stale: number
  missing: number
  unknown: number
  total: number
  items: SnapshotAnchorItem[]
}

export interface SnapshotAnchorItem {
  target_path: string
  workspace_key: string
  anchor_type: string
  status: string
  stale_reason: string
}

export interface SnapshotWave {
  wave: number
  status: string
  advance_claimed: boolean
  created_at: number | null
  updated_at: number | null
  cards: Card[]
}

export interface SnapshotRun extends Run {
  waves: SnapshotWave[]
}

/**
 * `GET /api/v1/sessions/{id}/snapshot` 的 `members[]` 契约（F6 团队面板）。
 *
 * `presence` 由后端判定：architect 恒 online，其余角色在会话有 Run 或
 * `agent_mode=collab` 时 online；`last_active_at` 是 epoch 秒，无真实活动记录时为
 * `null`（前端显示「未知」，不补 0）。
 */
export interface MemberState {
  role: string
  presence: 'online' | 'offline'
  last_active_at: number | null
}

/**
 * `GET /api/v1/sessions/{id}/snapshot` 的 TS 镜像（`schemas_api.SessionSnapshotOut`）。
 *
 * `messages` 是后端契约 `SnapshotMessageOut`：至少含 `id` / `role` / `content` /
 * `created_at`，不再有 board 行的 `author` / `body` 形状。前端**不再做改名**，
 * 只兜底缺失字段（旧后端没有 `board`）。
 */
export interface SessionSnapshot {
  project: Project
  session: SwarmSession
  runs: SnapshotRun[]
  /** 对话历史：`chat_turns` 全文（中栏对话流，按 seq 升序）。 */
  messages: ChatTurn[]
  /**
   * 协作板：`board_messages` 行（团队面板），与对话流是两张表。
   * 旧后端没有该字段，因此可选、缺省按空数组处理。
   */
  board?: BoardMessage[]
  since_seq: number
  snapshot_seq: number
  turns: SnapshotTurnSummary[]
  anchors: SnapshotAnchorOverview
  memory: Record<string, Array<Record<string, unknown>>>
  /** B-A4：本会话打回事件；旧后端没有该字段，缺省按空数组处理。 */
  rejections?: CardRejection[]
  /** F6：成员 presence / last_active_at；旧后端没有该字段，缺省按空数组处理。 */
  members?: MemberState[]
}

export function fetchSessionSnapshot(
  sessionId: string,
  sinceSeq = 0,
  signal?: AbortSignal
): Promise<SessionSnapshot> {
  const params = new URLSearchParams()
  if (sinceSeq > 0) {
    params.set('since_seq', String(sinceSeq))
  }
  const query = params.toString()
  const path = `/sessions/${encodeURIComponent(sessionId)}/snapshot${query.length > 0 ? `?${query}` : ''}`
  return getJson<SessionSnapshot>(path, signal).then((snapshot) => ({
    ...snapshot,
    // 后端契约直接透传：messages 已是 chat_turns 全文（id/role/content/created_at），
    // 前端不做字段改名。只兜底旧后端缺失/非数组的情况。
    messages: Array.isArray(snapshot.messages) ? snapshot.messages : [],
    // board 是独立的协作板数据，原样透传，不与对话流混用。
    board: Array.isArray(snapshot.board) ? snapshot.board : [],
    // B-A4：旧后端没有 rejections 字段，按空数组处理，前端不渲染空卡。
    rejections: Array.isArray(snapshot.rejections) ? snapshot.rejections : [],
    // F6：旧后端没有 members 字段，按空数组处理，团队面板回退到本地推导。
    members: Array.isArray(snapshot.members) ? snapshot.members : [],
  }))
}

/* ------------------------------ WS ticket ------------------------------ */

export interface WsTicketResponse {
  ticket: string
  session_id: string
  expires_in: number
}

/** `POST /api/v1/auth/ws-ticket`：一次性 30s 票据，只能消费一次。 */
export function createWsTicket(sessionId: string, signal?: AbortSignal): Promise<WsTicketResponse> {
  return postJson<WsTicketResponse>('/auth/ws-ticket', { session_id: sessionId }, signal)
}
/** 手动推进 Run：启动 verifier / 收口（B-D12：界面上原来没有入口）。 */
export async function advanceRun(
  sessionId: string,
  runId: string,
  signal?: AbortSignal
): Promise<{ ok: boolean; phase: string; launched_verifiers: number }> {
  return postJson<{ ok: boolean; phase: string; launched_verifiers: number }>(
    `/sessions/${encodeURIComponent(sessionId)}/runs/${encodeURIComponent(runId)}/advance`,
    {},
    signal
  )
}

/** 把会话 worktree 合回 base 分支。 */
export async function mergeSession(
  sessionId: string,
  runId: string,
  signal?: AbortSignal
): Promise<{ id: number; status: string; detail?: string }> {
  return postJson<{ id: number; status: string; detail?: string }>(
    `/sessions/${encodeURIComponent(sessionId)}/merges`,
    { merge_level: 'session_to_base', run_id: runId },
    signal
  )
}
/** 停止当前运行（后端会取消本会话所有 worker，并把未收口的卡标 interrupted）。 */
export async function interruptRun(
  sessionId: string,
  runId: string,
  signal?: AbortSignal
): Promise<{ ok: boolean; phase: string; cancelled_workers: number; stopped_cards: string[] }> {
  return postJson<{ ok: boolean; phase: string; cancelled_workers: number; stopped_cards: string[] }>(
    `/sessions/${encodeURIComponent(sessionId)}/runs/${encodeURIComponent(runId)}/interrupt`,
    {},
    signal
  )
}
/** 运行中继续发消息 = 引导当前 worker（不会新开一轮）。 */
export async function steerSession(
  sessionId: string,
  text: string,
  cardId = '',
  signal?: AbortSignal
): Promise<{ ok: boolean; delivered: number; text: string }> {
  return postJson<{ ok: boolean; delivered: number; text: string }>(
    `/sessions/${encodeURIComponent(sessionId)}/steer`,
    { text, card_id: cardId },
    signal
  )
}
