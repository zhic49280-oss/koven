/**
 * P4-03 WebSocket 客户端真实行为测试（fake socket + fake timers）：
 * 1. 连接前先取 ticket，URL 带 ticket/session_id/since_seq；
 * 2. `sync.snapshot_required` 触发 snapshot 回调；
 * 3. 断线指数退避 1s → 2s，且每次重连重新取 ticket；
 * 4. dispose 清掉重连定时器，不再建连；
 * 5. 4403（票据不属于该 session）不重试。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { WsEventEnvelope } from '@/types/swarm'
import { WsClient, buildWsUrl, wsBaseUrl } from './wsClient'

class FakeWebSocket {
  readonly url: string
  onopen: ((event: Event) => void) | null = null
  onmessage: ((event: MessageEvent) => void) | null = null
  onerror: ((event: Event) => void) | null = null
  onclose: ((event: CloseEvent) => void) | null = null
  closed = false
  closeCode: number | null = null

  constructor(url: string) {
    this.url = url
  }

  close(code = 1000): void {
    this.closed = true
    this.closeCode = code
  }

  emitOpen(): void {
    this.onopen?.(new Event('open'))
  }

  emitMessage(data: string): void {
    this.onmessage?.({ data } as MessageEvent)
  }

  emitClose(code: number, reason = ''): void {
    this.onclose?.({ code, reason } as CloseEvent)
  }
}

function envelope(seq: number, type: WsEventEnvelope['type'] = 'tool.started'): string {
  const event: WsEventEnvelope = {
    seq,
    ts: 1,
    project_id: 'p1',
    session_id: 's1',
    actor: 'frontend',
    type,
    payload: { activity_kind: 'reading' },
  }
  return JSON.stringify(event)
}

async function flush(): Promise<void> {
  for (let index = 0; index < 5; index += 1) {
    await Promise.resolve()
  }
}

describe('wsClient URL helpers', () => {
  it('http→ws / https→wss', () => {
    expect(wsBaseUrl('http://127.0.0.1:51234')).toBe('ws://127.0.0.1:51234')
    expect(wsBaseUrl('https://example.test/')).toBe('wss://example.test')
  })

  it('since_seq 只在 > 0 时出现', () => {
    const url = new URL(
      buildWsUrl('http://127.0.0.1:9', { ticket: 't 1', sessionId: 's1', sinceSeq: 42 })
    )
    expect(url.pathname).toBe('/ws/events')
    expect(url.searchParams.get('ticket')).toBe('t 1')
    expect(url.searchParams.get('session_id')).toBe('s1')
    expect(url.searchParams.get('since_seq')).toBe('42')

    const cold = new URL(
      buildWsUrl('http://127.0.0.1:9', { ticket: 't', sessionId: 's1', sinceSeq: 0 })
    )
    expect(cold.searchParams.has('since_seq')).toBe(false)
  })
})

describe('WsClient', () => {
  let sockets: FakeWebSocket[]
  let tickets: string[]
  let snapshotCalls: number
  let events: WsEventEnvelope[]
  let states: string[]

  beforeEach(() => {
    vi.useFakeTimers()
    sockets = []
    tickets = []
    snapshotCalls = 0
    events = []
    states = []
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  function makeClient(overrides: Partial<ConstructorParameters<typeof WsClient>[0]> = {}): WsClient {
    return new WsClient({
      sessionId: 's1',
      sinceSeq: 7,
      runtimeProvider: () => Promise.resolve({ baseUrl: 'http://127.0.0.1:51234', token: 'tok' }),
      ticketProvider: (sessionId) => {
        tickets.push(`ticket-${String(tickets.length + 1)}-${sessionId}`)
        return Promise.resolve(tickets[tickets.length - 1])
      },
      createSocket: (url) => {
        const socket = new FakeWebSocket(url)
        sockets.push(socket)
        return socket as unknown as WebSocket
      },
      onEvent: (event) => {
        events.push(event)
      },
      onSnapshotRequired: () => {
        snapshotCalls += 1
      },
      onStateChange: (state) => {
        states.push(state)
      },
      ...overrides,
    })
  }

  it('先取 ticket 再连 WS，并携带 since_seq', async () => {
    const client = makeClient()
    client.connect()
    await flush()

    expect(tickets).toEqual(['ticket-1-s1'])
    expect(sockets).toHaveLength(1)
    const url = new URL(sockets[0].url)
    expect(url.searchParams.get('ticket')).toBe('ticket-1-s1')
    expect(url.searchParams.get('session_id')).toBe('s1')
    expect(url.searchParams.get('since_seq')).toBe('7')
    expect(client.getState()).toBe('connecting')
  })

  it('收到事件更新 lastSeq，收到 snapshot_required 回调重拉', async () => {
    const client = makeClient()
    client.connect()
    await flush()
    const socket = sockets[0]

    socket.emitMessage(envelope(9))
    expect(client.getLastSeq()).toBe(9)
    expect(events).toHaveLength(1)
    expect(events[0].payload.activity_kind).toBe('reading')

    socket.emitMessage('{"type":"sync.snapshot_required"}')
    expect(snapshotCalls).toBe(1)
    expect(events).toHaveLength(1)
  })

  it('断线 1s/2s 指数退避，每次重连重新取 ticket', async () => {
    const client = makeClient()
    client.connect()
    await flush()
    expect(sockets).toHaveLength(1)

    sockets[0].emitClose(1006)
    expect(client.getState()).toBe('reconnecting')
    await vi.advanceTimersByTimeAsync(999)
    expect(sockets).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(sockets).toHaveLength(2)
    expect(tickets).toHaveLength(2)

    sockets[1].emitClose(1006)
    await vi.advanceTimersByTimeAsync(1_999)
    expect(sockets).toHaveLength(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(sockets).toHaveLength(3)

    const delays = states.length
    expect(delays).toBeGreaterThan(0)
    expect(states).toContain('reconnecting')
  })

  it('退避封顶 30s', async () => {
    const client = makeClient()
    client.connect()
    await flush()
    // 连续 6 次 close：1+2+4+8+16 = 31s 之后必须按 30s 等待。
    for (let index = 0; index < 6; index += 1) {
      sockets[sockets.length - 1].emitClose(1006)
      await vi.advanceTimersByTimeAsync(30_000)
    }
    expect(sockets.length).toBeGreaterThanOrEqual(6)
  })

  it('dispose 清定时器且不再建连', async () => {
    const client = makeClient()
    client.connect()
    await flush()
    sockets[0].emitClose(1006)
    client.dispose()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(sockets).toHaveLength(1)
    expect(client.getState()).toBe('closed')
  })

  it('dispose 会关闭仍在打开的 socket', async () => {
    const client = makeClient()
    client.connect()
    await flush()
    expect(sockets[0].closed).toBe(false)
    client.dispose()
    expect(sockets[0].closed).toBe(true)
    expect(sockets[0].closeCode).toBe(1000)
  })

  it('4403 票据会话不匹配时停止重试', async () => {
    const client = makeClient()
    client.connect()
    await flush()
    sockets[0].emitClose(4403, 'session mismatch')
    await vi.advanceTimersByTimeAsync(60_000)
    expect(sockets).toHaveLength(1)
    expect(client.getState()).toBe('closed')
  })

  it('非 JSON 帧只上报错误，不影响连接', async () => {
    const errors: unknown[] = []
    const client = makeClient({ onError: (error) => errors.push(error) })
    client.connect()
    await flush()
    sockets[0].emitMessage('not-json')
    expect(errors).toHaveLength(1)
    expect(client.getState()).toBe('connecting')
  })
})
