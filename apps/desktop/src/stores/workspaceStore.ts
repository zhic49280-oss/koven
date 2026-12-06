/**
 * 工作台轻量 store（P4-03）——不引入 zustand/redux，只用 `useSyncExternalStore`。
 *
 * 职责边界（03 §4.3）：
 * - 服务端真实状态（projects / sessions / snapshot 派生的 messages / anchors / cost）
 *   的**读缓存**：由 `api/client.ts` 拉取后 `hydrateSnapshot()` 写入；
 * - 客户端导航状态：`activeProjectId` / `activeSessionId`；
 * - **原子切换铁律**：`setActiveSession(next)` 一旦改变会话，立即清空所有会话级切片
 *   （messages / turns / anchors / cost / snapshotSeq），P4-04/05 的抽屉与选中态
 *   在同一 action 里复位，杜绝跨会话残留；
 * - store 之外只暴露纯 selector，组件用 `useWorkspace(selector)` 订阅。
 */

import { useRef, useSyncExternalStore } from 'react'
import type { BoardMessage, CardRejection, ChatTurn, Project, SwarmSession } from '@/types/swarm'
import type {
  SessionSnapshot,
  SnapshotAnchorOverview,
  SnapshotRun,
  SnapshotTurnSummary,
} from '@/api/client'

/** 记忆分区单条（`snapshot.memory` 的行，P2-07 后端已只回白名单字段）。 */
export interface MemoryItem {
  id: string
  title: string
  content: string
  status: string
  pinned_by_user: boolean
  source_role: string
  created_at: number
}

/** 四分区记忆：`pinned_fact` / `decision` / `open_question` / `evidence_ledger`。 */
export type SessionMemory = Record<string, MemoryItem[]>

export interface WorkspaceCost {
  /** 当前会话全部 Run 的 `estimated_cost_usd` 之和。 */
  usedUsd: number
  /** 预算上限：Run `max_run_cost_usd` 之和；全部未配置时为 null。 */
  budgetUsd: number | null
}

export interface WorkspaceLoading {
  projects: boolean
  sessions: boolean
  snapshot: boolean
}

export interface WorkspaceState {
  projects: Project[]
  activeProjectId: string | null
  sessions: SwarmSession[]
  activeSessionId: string | null
  activeSession: SwarmSession | null
  /** `snapshot.messages`（chat_turns 原始记录，按 seq 升序）。 */
  messages: ChatTurn[]
  /** `snapshot.board`（board_messages 协作板，与对话流分开的独立切片）。 */
  board: BoardMessage[]
  /** `snapshot.turns`（≤120 字摘要，防幻觉口径）。 */
  turns: SnapshotTurnSummary[]
  anchors: SnapshotAnchorOverview | null
  /** `snapshot.runs`（带 waves/cards）；主线的 Wave 结算卡用它。 */
  runs: SnapshotRun[]
  /** `snapshot.rejections`（B-A4 打回事件，按时间升序独立成卡）。 */
  rejections: CardRejection[]
  /** `snapshot.memory` 归一化后的四分区（P4-04 记忆视图）。 */
  memory: SessionMemory
  cost: WorkspaceCost
  snapshotSeq: number
  loading: WorkspaceLoading
  /** 最近一次请求失败的人类可读说明；成功 hydrate 后清空。 */
  lastError: string | null
}

export const EMPTY_COST: WorkspaceCost = { usedUsd: 0, budgetUsd: null }

const INITIAL_STATE: WorkspaceState = {
  projects: [],
  activeProjectId: null,
  sessions: [],
  activeSessionId: null,
  activeSession: null,
  messages: [],
  board: [],
  turns: [],
  anchors: null,
  runs: [],
  rejections: [],
  memory: {},
  cost: EMPTY_COST,
  snapshotSeq: 0,
  loading: { projects: false, sessions: false, snapshot: false },
  lastError: null,
}

type Listener = () => void

function deriveCost(snapshot: SessionSnapshot): WorkspaceCost {
  let used = 0
  let budget = 0
  let budgeted = false
  for (const run of snapshot.runs) {
    if (typeof run.estimated_cost_usd === 'number' && Number.isFinite(run.estimated_cost_usd)) {
      used += run.estimated_cost_usd
    }
    if (typeof run.max_run_cost_usd === 'number' && run.max_run_cost_usd > 0) {
      budget += run.max_run_cost_usd
      budgeted = true
    }
  }
  return { usedUsd: used, budgetUsd: budgeted ? budget : null }
}

/** 会话级切片：切换会话时必须整体复位。 */
function sessionSliceReset(): Pick<
  WorkspaceState,
  'messages' | 'board' | 'turns' | 'anchors' | 'runs' | 'rejections' | 'memory' | 'cost' | 'snapshotSeq' | 'lastError'
> {
  return {
    messages: [],
    board: [],
    turns: [],
    anchors: null,
    runs: [],
    rejections: [],
    memory: {},
    cost: EMPTY_COST,
    snapshotSeq: 0,
    lastError: null,
  }
}

function asString(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback
}

function asNumber(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback
}

/**
 * `snapshot.memory` 是 `Record<string, Array<Record<string, unknown>>>`；
 * 这里只做字段收窄（不加假数据）：缺字段回落空串/0，未知分区原样保留。
 */
export function normalizeMemory(raw: Record<string, Array<Record<string, unknown>>>): SessionMemory {
  const memory: SessionMemory = {}
  for (const [partition, rows] of Object.entries(raw)) {
    if (!Array.isArray(rows)) {
      continue
    }
    memory[partition] = rows.map((row) => ({
      id: asString(row.id),
      title: asString(row.title),
      content: asString(row.content),
      status: asString(row.status, 'active'),
      pinned_by_user: row.pinned_by_user === true,
      source_role: asString(row.source_role),
      created_at: asNumber(row.created_at),
    }))
  }
  return memory
}

export class WorkspaceStore {
  private state: WorkspaceState = INITIAL_STATE
  private readonly listeners = new Set<Listener>()

  getState = (): WorkspaceState => this.state

  subscribe = (listener: Listener): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  private emit(): void {
    for (const listener of this.listeners) {
      listener()
    }
  }

  private update(patch: Partial<WorkspaceState>): void {
    this.state = { ...this.state, ...patch }
    this.emit()
  }

  /** 全量重置（登出 / 切换后端 / 测试）。 */
  reset(): void {
    this.state = INITIAL_STATE
    this.emit()
  }

  setProjects(projects: Project[]): void {
    const activeStillExists =
      this.state.activeProjectId !== null &&
      projects.some((project) => project.id === this.state.activeProjectId)
    this.update({
      projects,
      activeProjectId: activeStillExists
        ? this.state.activeProjectId
        : (projects[0]?.id ?? null),
    })
  }

  /** 切换项目：会话列表与当前会话全部作废（防跨项目串台）。 */
  setActiveProject(projectId: string | null): void {
    if (this.state.activeProjectId === projectId) {
      return
    }
    this.update({
      activeProjectId: projectId,
      sessions: [],
      activeSessionId: null,
      activeSession: null,
      ...sessionSliceReset(),
      loading: { ...this.state.loading, sessions: false, snapshot: false },
    })
  }

  setSessions(sessions: SwarmSession[]): void {
    const activeSessionId = this.state.activeSessionId
    const nextActive =
      activeSessionId === null
        ? null
        : (sessions.find((session) => session.id === activeSessionId) ?? null)
    this.update({
      sessions,
      activeSession: nextActive,
      // 会话被删除/归档后不再指向幽灵会话；切片同时复位。
      ...(activeSessionId !== null && nextActive === null
        ? { activeSessionId: null, ...sessionSliceReset() }
        : {}),
    })
  }

  /**
   * 会话级模型写入成功后同步本地缓存：`PATCH /sessions/{id}` 返回的
   * `provider_id/model` 与列表/当前会话保持一致，切走再回来不会回显旧值。
   */
  setSessionModel(sessionId: string, providerId: string, model: string): void {
    const patched = (session: SwarmSession): SwarmSession => ({
      ...session,
      provider_id: providerId,
      model,
    })
    const sessions = this.state.sessions.map((item) =>
      item.id === sessionId ? patched(item) : item
    )
    const activeSession =
      this.state.activeSession?.id === sessionId
        ? patched(this.state.activeSession)
        : this.state.activeSession
    this.update({ sessions, activeSession })
  }

  /**
   * 原子切换 activeSessionId：
   * - 同一个 id → no-op（避免重复清空）；
   * - 不同 id / null → 先落选中态，再整体清空会话级切片。
   */
  setActiveSession(sessionId: string | null): void {
    if (this.state.activeSessionId === sessionId) {
      return
    }
    const activeSession =
      sessionId === null
        ? null
        : (this.state.sessions.find((session) => session.id === sessionId) ?? null)
    this.update({
      activeSessionId: sessionId,
      activeSession,
      ...sessionSliceReset(),
    })
  }

  /** 用 `GET /sessions/{id}/snapshot` 的结果校准整个工作台。 */
  hydrateSnapshot(snapshot: SessionSnapshot): void {
    const project = snapshot.project
    const projectExists = this.state.projects.some((item) => item.id === project.id)
    const projects = projectExists
      ? this.state.projects.map((item) => (item.id === project.id ? project : item))
      : [project, ...this.state.projects]

    const session = snapshot.session
    const sessionExists = this.state.sessions.some((item) => item.id === session.id)
    const sessions = sessionExists
      ? this.state.sessions.map((item) => (item.id === session.id ? session : item))
      : [session, ...this.state.sessions]

    this.update({
      projects,
      activeProjectId: session.project_id,
      sessions,
      activeSessionId: session.id,
      activeSession: session,
      messages: snapshot.messages,
      board: snapshot.board ?? [],
      turns: snapshot.turns,
      anchors: snapshot.anchors,
      runs: snapshot.runs,
      rejections: snapshot.rejections ?? [],
      memory: normalizeMemory(snapshot.memory ?? {}),
      cost: deriveCost(snapshot),
      snapshotSeq: snapshot.snapshot_seq,
      loading: { ...this.state.loading, snapshot: false },
      lastError: null,
    })
  }

  /** 局部写入 cost（例如 Run 实时预算事件）；`null` 表示未知预算。 */
  setCost(cost: WorkspaceCost): void {
    this.update({ cost })
  }

  setLoading(patch: Partial<WorkspaceLoading>): void {
    this.update({ loading: { ...this.state.loading, ...patch } })
  }

  setError(message: string | null): void {
    this.update({ lastError: message })
  }
}

export const workspaceStore = new WorkspaceStore()

/* ------------------------------- selectors ------------------------------- */

export const selectProjects = (state: WorkspaceState): Project[] => state.projects
export const selectActiveProjectId = (state: WorkspaceState): string | null =>
  state.activeProjectId
export const selectSessions = (state: WorkspaceState): SwarmSession[] => state.sessions
export const selectActiveSessionId = (state: WorkspaceState): string | null =>
  state.activeSessionId
export const selectActiveSession = (state: WorkspaceState): SwarmSession | null =>
  state.activeSession
export const selectMessages = (state: WorkspaceState): ChatTurn[] => state.messages
export const selectBoard = (state: WorkspaceState): BoardMessage[] => state.board
export const selectTurns = (state: WorkspaceState): SnapshotTurnSummary[] => state.turns
export const selectAnchors = (state: WorkspaceState): SnapshotAnchorOverview | null =>
  state.anchors
export const selectRuns = (state: WorkspaceState): SnapshotRun[] => state.runs
export const selectRejections = (state: WorkspaceState): CardRejection[] => state.rejections
export const selectMemory = (state: WorkspaceState): SessionMemory => state.memory
export const selectCost = (state: WorkspaceState): WorkspaceCost => state.cost
export const selectSnapshotSeq = (state: WorkspaceState): number => state.snapshotSeq
export const selectLoading = (state: WorkspaceState): WorkspaceLoading => state.loading
export const selectLastError = (state: WorkspaceState): string | null => state.lastError

/** 当前项目下未归档会话（纯函数；组件里配合 useMemo 使用）。 */
export function selectVisibleSessions(state: WorkspaceState): SwarmSession[] {
  return state.sessions.filter((session) => session.archived_at === null || session.archived_at === undefined)
}

/** 当前项目下已归档会话（左栏底部折叠区）。 */
export function selectArchivedSessions(state: WorkspaceState): SwarmSession[] {
  return state.sessions.filter(
    (session) => session.archived_at !== null && session.archived_at !== undefined
  )
}

/**
 * 订阅 hook。selector 必须是模块级纯函数（返回 state 里的稳定引用或原始值），
 * 避免每次 render 生成新对象导致无限重渲染。
 */
export function useWorkspace<T>(selector: (state: WorkspaceState) => T): T {
  const cache = useRef<{
    state: WorkspaceState
    selector: (state: WorkspaceState) => T
    value: T
  } | null>(null)

  const getSnapshot = (): T => {
    const state = workspaceStore.getState()
    const current = cache.current
    if (current !== null && current.state === state && current.selector === selector) {
      return current.value
    }
    const value = selector(state)
    cache.current = { state, selector, value }
    return value
  }

  return useSyncExternalStore(workspaceStore.subscribe, getSnapshot, getSnapshot)
}
