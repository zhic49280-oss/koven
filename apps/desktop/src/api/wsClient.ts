/**
 * 会话事件 WebSocket 客户端（P4-03 / 03 §4.3）。
 *
 * 连接协议（backend/dev_swarm/api/ws.py）：
 * 1. 先 `POST /api/v1/auth/ws-ticket` 换一次性 30s ticket（Bearer 保护）；
 * 2. 连 `ws(s)://<host>/ws/events?ticket=...&session_id=...&since_seq=<lastSeq>`；
 * 3. `since_seq` 让后端从 2000 条环形缓冲补推；超窗时后端先发
 *    `{"type":"sync.snapshot_required"}`，本客户端立刻回调 `onSnapshotRequired`
 *    让上层重拉 `GET /sessions/{id}/snapshot` 全量校准，**绝不静默丢更新**；
 * 4. 断线指数退避：1s → 2s → 4s → … → 30s 封顶，每次重连重新取 ticket；
 * 5. `dispose()` 清定时器、摘事件、关闭 socket，可安全重复调用。
 *
 * 不依赖 React；测试可注入 socket 工厂 / ticket 提供者 / runtime 提供者。
 */

import { createWsTicket, resolveRuntime, type RuntimeInfo } from './client'
import type { WsEventEnvelope, WsEventType } from '@/types/swarm'

export type WsConnectionState = 'idle' | 'connecting' | 'open' | 'reconnecting' | 'closed'

/** 后端超窗信号：无 seq/actor 的裸控制帧。 */
export interface WsControlEvent {
  type: 'sync.snapshot_required'
}

export interface WsConnectInfo {
  attempt: number
  delayMs: number
  code?: number
  reason?: string
}

export interface WsClientOptions {
  sessionId: string
  /** 应用层已处理的最大 seq；用于首次连接的 `since_seq`。 */
  sinceSeq?: number
  onEvent: (event: WsEventEnvelope) => void
  /** 收到 `sync.snapshot_required` 时调用（通常重拉 snapshot 并 hydrate store）。 */
  onSnapshotRequired: () => void | Promise<void>
  onStateChange?: (state: WsConnectionState, info?: WsConnectInfo) => void
  onError?: (error: unknown) => void
  /** 测试注入点；缺省走 client.ts 的真实实现。 */
  runtimeProvider?: () => Promise<RuntimeInfo>
  ticketProvider?: (sessionId: string) => Promise<string>
  createSocket?: (url: string) => WebSocket
  baseDelayMs?: number
  maxDelayMs?: number
}

interface ResolvedOptions extends WsClientOptions {
  runtimeProvider: () => Promise<RuntimeInfo>
  ticketProvider: (sessionId: string) => Promise<string>
  createSocket: (url: string) => WebSocket
  baseDelayMs: number
  maxDelayMs: number
}

const DEFAULT_BASE_DELAY_MS = 1_000
const DEFAULT_MAX_DELAY_MS = 30_000
/** 票据不属于该 session：重试也不会成功，直接停。 */
const CLOSE_SESSION_MISMATCH = 4403

export function wsBaseUrl(baseUrl: string): string {
  const trimmed = baseUrl.replace(/\/+$/, '')
  if (trimmed.startsWith('https://')) {
    return `wss://${trimmed.slice('https://'.length)}`
  }
  if (trimmed.startsWith('http://')) {
    return `ws://${trimmed.slice('http://'.length)}`
  }
  return trimmed
}

export interface WsUrlParams {
  ticket: string
  sessionId: string
  sinceSeq?: number
}

/** `/ws/events?ticket=...&session_id=...&since_seq=...`（sinceSeq<=0 时不带）。 */
export function buildWsUrl(baseUrl: string, params: WsUrlParams): string {
  const query = new URLSearchParams({
    ticket: params.ticket,
    session_id: params.sessionId,
  })
  if (params.sinceSeq !== undefined && params.sinceSeq > 0) {
    query.set('since_seq', String(params.sinceSeq))
  }
  return `${wsBaseUrl(baseUrl)}/ws/events?${query.toString()}`
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isEnvelope(value: unknown): value is WsEventEnvelope {
  return (
    isRecord(value) &&
    typeof value.seq === 'number' &&
    typeof value.ts === 'number' &&
    typeof value.type === 'string' &&
    isRecord(value.payload)
  )
}

function isSnapshotRequired(value: unknown): value is WsControlEvent {
  return isRecord(value) && value.type === 'sync.snapshot_required'
}

/** 后端已实现的全部事件类型；用于日志/调试不乱猜。 */
export function isKnownEventType(type: string): type is WsEventType {
  return EVENT_TYPE_SET.has(type as WsEventType)
}

const EVENT_TYPE_SET = new Set<WsEventType>([
  'llm.delta',
  'llm.done',
  'llm.fallback.used',
  'session.created',
  'session.updated',
  'session.forked',
  'session.archived',
  'git.status.changed',
  'context.health.updated',
  'context.stale.detected',
  'context.grounded',
  'memory.updated',
  'run.updated',
  'wave.updated',
  'card.updated',
  'board.message.created',
  'board.thread.updated',
  'board.question.overdue',
  'tool.started',
  'tool.completed',
  'merge.updated',
  'evolution.proposal.ready',
  'evolution.proposal.applied',
  'evolution.proposal.rolled_back',
  'sync.snapshot_required',
])

export class WsClient {
  private readonly options: ResolvedOptions
  private socket: WebSocket | null = null
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null
  private disposed = false
  private attempt = 0
  private lastSeq: number
  private state: WsConnectionState = 'idle'

  constructor(options: WsClientOptions) {
    this.options = {
      ...options,
      runtimeProvider: options.runtimeProvider ?? resolveRuntime,
      ticketProvider:
        options.ticketProvider ??
        (async (sessionId: string): Promise<string> => {
          const response = await createWsTicket(sessionId)
          return response.ticket
        }),
      createSocket: options.createSocket ?? ((url: string): WebSocket => new WebSocket(url)),
      baseDelayMs: options.baseDelayMs ?? DEFAULT_BASE_DELAY_MS,
      maxDelayMs: options.maxDelayMs ?? DEFAULT_MAX_DELAY_MS,
    }
    this.lastSeq = Math.max(0, options.sinceSeq ?? 0)
  }

  getState(): WsConnectionState {
    return this.state
  }

  /** 已处理的最大 seq；重连时作为 `since_seq`。 */
  getLastSeq(): number {
    return this.lastSeq
  }

  /** 手动发起连接（幂等：已有 socket/重连定时器时直接返回）。 */
  connect(): void {
    if (this.socket !== null || this.reconnectTimer !== null) {
      return
    }
    this.disposed = false
    void this.open()
  }

  dispose(): void {
    this.disposed = true
    this.clearReconnectTimer()
    const socket = this.socket
    this.socket = null
    if (socket !== null) {
      this.detach(socket)
      try {
        socket.close(1000, 'client disposed')
      } catch {
        // 已经 CLOSED 的 socket 再 close 会抛，忽略。
      }
    }
    this.setState('closed')
  }

  private async open(): Promise<void> {
    this.setState('connecting')
    let runtime: RuntimeInfo
    let ticket: string
    try {
      runtime = await this.options.runtimeProvider()
      ticket = await this.options.ticketProvider(this.options.sessionId)
    } catch (error) {
      this.handleFailure(error)
      return
    }
    if (this.disposed) {
      return
    }

    const url = buildWsUrl(runtime.baseUrl, {
      ticket,
      sessionId: this.options.sessionId,
      sinceSeq: this.lastSeq,
    })

    let socket: WebSocket
    try {
      socket = this.options.createSocket(url)
    } catch (error) {
      this.handleFailure(error)
      return
    }

    this.socket = socket
    socket.onopen = () => {
      this.attempt = 0
      this.setState('open')
    }
    socket.onmessage = (event: MessageEvent) => {
      this.handleMessage(event.data)
    }
    socket.onerror = (event: Event) => {
      // 浏览器随后必发 close；重连只在 onclose 里调度，避免双计时器。
      this.options.onError?.(event)
    }
    socket.onclose = (event: CloseEvent) => {
      this.socket = null
      if (this.disposed) {
        return
      }
      if (event.code === CLOSE_SESSION_MISMATCH) {
        this.setState('closed', {
          attempt: this.attempt,
          delayMs: 0,
          code: event.code,
          reason: event.reason,
        })
        return
      }
      this.scheduleReconnect(event.code, event.reason)
    }
  }

  private handleMessage(data: unknown): void {
    if (typeof data !== 'string') {
      this.options.onError?.(new Error('WS 收到非文本帧（协议只发送 JSON 文本）'))
      return
    }
    let parsed: unknown
    try {
      parsed = JSON.parse(data) as unknown
    } catch (error) {
      this.options.onError?.(error)
      return
    }

    if (isSnapshotRequired(parsed)) {
      try {
        const result = this.options.onSnapshotRequired()
        if (result instanceof Promise) {
          result.catch((error: unknown) => {
            this.options.onError?.(error)
          })
        }
      } catch (error) {
        this.options.onError?.(error)
      }
      return
    }

    if (!isEnvelope(parsed)) {
      this.options.onError?.(new Error('WS 收到未知帧结构'))
      return
    }

    if (parsed.seq > this.lastSeq) {
      this.lastSeq = parsed.seq
    }
    this.options.onEvent(parsed)
  }

  private handleFailure(error: unknown): void {
    if (this.disposed) {
      return
    }
    this.options.onError?.(error)
    this.scheduleReconnect(undefined, undefined)
  }

  private scheduleReconnect(code?: number, reason?: string): void {
    if (this.disposed || this.reconnectTimer !== null) {
      return
    }
    const delayMs = Math.min(
      this.options.baseDelayMs * 2 ** this.attempt,
      this.options.maxDelayMs
    )
    this.attempt += 1
    this.setState('reconnecting', { attempt: this.attempt, delayMs, code, reason })
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null
      if (this.disposed) {
        return
      }
      // 每次重连都要新 ticket（一次性 30s），且连接前把旧 socket 引用清掉。
      this.socket = null
      void this.open()
    }, delayMs)
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
  }

  private detach(socket: WebSocket): void {
    socket.onopen = null
    socket.onmessage = null
    socket.onerror = null
    socket.onclose = null
  }

  private setState(state: WsConnectionState, info?: WsConnectInfo): void {
    this.state = state
    this.options.onStateChange?.(state, info)
  }
}
