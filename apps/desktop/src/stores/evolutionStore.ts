/**
 * 团队进化提案 store（P4-08 / OD-07）。
 *
 * 职责边界：
 * - **只读缓存 + 动作转发**：数据来自 `GET /api/v1/evolution/proposals?status=all`，
 *   写操作只调用 `POST /{id}/apply|dismiss|rollback`，不在这里拼 Diff / 不写文件；
 * - **30s 轮询**：标题栏红点必须在任何页面可见，因此轮询由本 store 自己持有，
 *   不依赖某个会话的 WS 连接；`ingestEvent()` 是 WS 事件接入点，收到
 *   `evolution.proposal.ready / applied / rolled_back` 立即刷新（无 socket 时退化为轮询）；
 * - **错误语义**：后端 `code` 是唯一分支依据。`409 BASE_SHA_MISMATCH` 记录
 *   expected/current SHA 供弹窗提示「刷新 Diff」；`EVOLUTION_TARGET_FORBIDDEN`
 *   记录 `target_path` 供红色拦截条展示；
 * - 所有文案留在组件/i18n 层，store 只存 code 与结构化字段，便于测试与英文界面。
 */

import { useSyncExternalStore } from 'react'
import { ApiError, apiRequest } from '@/api/client'
import type { EvolutionProposal } from '@/types/swarm'

/** 轮询间隔：30s（03 §4.3 的「状态类数据低频轮询」约定）。 */
export const EVOLUTION_POLL_MS = 30_000

/** WS 上与本 store 相关的事件；其余事件直接忽略。 */
export const EVOLUTION_EVENT_TYPES = [
  'evolution.proposal.ready',
  'evolution.proposal.applied',
  'evolution.proposal.rolled_back',
] as const

export type EvolutionAction = 'apply' | 'dismiss' | 'rollback'
export type EvolutionNoticeCode = 'applied' | 'dismissed' | 'rolledBack'

export interface EvolutionNotice {
  code: EvolutionNoticeCode
  /** 触发通知的提案标题，用于 toast 副文案（可为空）。 */
  title: string
  at: number
}

/** 结构化失败：组件据此选择黄条 / 红条 / 普通错误行。 */
export interface EvolutionProblem {
  code: string
  status: number
  message: string
  targetPath: string | null
  expectedSha256: string | null
  currentSha256: string | null
}

export interface EvolutionState {
  /** 待处理提案（created_at 倒序）。 */
  pending: EvolutionProposal[]
  /** applied / rolled_back 历史（最近在前），dismissed 不回填。 */
  history: EvolutionProposal[]
  open: boolean
  selectedId: string | null
  /** 首次加载 / 显式刷新时为 true；后台轮询失败不打断界面。 */
  loading: boolean
  /** 正在执行的动作；同时间只允许一个，避免重复点击造成 409。 */
  busy: EvolutionAction | null
  problem: EvolutionProblem | null
  notice: EvolutionNotice | null
  lastLoadedAt: number | null
}

const PROPOSALS_PATH = '/evolution/proposals'

const initialState: EvolutionState = {
  pending: [],
  history: [],
  open: false,
  selectedId: null,
  loading: false,
  busy: null,
  problem: null,
  notice: null,
  lastLoadedAt: null,
}

let state: EvolutionState = initialState
const listeners = new Set<() => void>()

let pollTimer: ReturnType<typeof setInterval> | null = null
let noticeTimer: ReturnType<typeof setTimeout> | null = null
let started = false
let inFlight: Promise<void> | null = null

function emit(): void {
  for (const listener of listeners) {
    listener()
  }
}

function setState(next: EvolutionState): void {
  state = next
  emit()
}

export function getEvolutionState(): EvolutionState {
  return state
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** 后端字段保 snake_case；这里只做「缺字段安全降级」，不改写内容。 */
function normalizeProposal(raw: unknown): EvolutionProposal | null {
  if (!isRecord(raw) || typeof raw.id !== 'string' || raw.id.length === 0) {
    return null
  }
  const base = typeof raw.base_sha256 === 'string' ? raw.base_sha256 : ''
  return {
    id: raw.id,
    version: typeof raw.version === 'number' ? raw.version : 1,
    status: typeof raw.status === 'string' ? raw.status : 'pending',
    title: typeof raw.title === 'string' ? raw.title : '',
    summary: typeof raw.summary === 'string' ? raw.summary : '',
    target_path: typeof raw.target_path === 'string' ? raw.target_path : '',
    base_sha256: base,
    unified_diff: typeof raw.unified_diff === 'string' ? raw.unified_diff : '',
    risk_note: typeof raw.risk_note === 'string' ? raw.risk_note : '',
    source_signal_ids: Array.isArray(raw.source_signal_ids)
      ? raw.source_signal_ids.map((item) => Number(item))
      : [],
    created_at: typeof raw.created_at === 'number' ? raw.created_at : 0,
    applied_at: typeof raw.applied_at === 'number' ? raw.applied_at : null,
    rolled_back_at: typeof raw.rolled_back_at === 'number' ? raw.rolled_back_at : null,
  }
}

function timeOf(proposal: EvolutionProposal): number {
  return proposal.applied_at ?? proposal.created_at
}

function splitProposals(proposals: EvolutionProposal[]): {
  pending: EvolutionProposal[]
  history: EvolutionProposal[]
} {
  const pending: EvolutionProposal[] = []
  const history: EvolutionProposal[] = []
  for (const proposal of proposals) {
    if (proposal.status === 'pending') {
      pending.push(proposal)
    } else if (proposal.status === 'applied' || proposal.status === 'rolled_back') {
      history.push(proposal)
    }
  }
  pending.sort((a, b) => b.created_at - a.created_at)
  history.sort((a, b) => timeOf(b) - timeOf(a))
  return { pending, history }
}

function pickString(details: Record<string, unknown>, key: string): string | null {
  const value = details[key]
  return typeof value === 'string' && value.length > 0 ? value : null
}

/** 把任意异常映射成结构化 problem；未知异常保留原始 message 便于排查。 */
export function toProblem(error: unknown, fallbackTargetPath: string | null): EvolutionProblem {
  if (error instanceof ApiError) {
    return {
      code: error.code,
      status: error.status,
      message: error.message,
      targetPath: pickString(error.details, 'target_path') ?? fallbackTargetPath,
      expectedSha256: pickString(error.details, 'expected_sha256'),
      currentSha256: pickString(error.details, 'current_sha256'),
    }
  }
  const message = error instanceof Error ? error.message : String(error)
  return {
    code: 'UNKNOWN_ERROR',
    status: 0,
    message,
    targetPath: fallbackTargetPath,
    expectedSha256: null,
    currentSha256: null,
  }
}

function clearNoticeTimer(): void {
  if (noticeTimer !== null) {
    clearTimeout(noticeTimer)
    noticeTimer = null
  }
}

function scheduleNoticeExpiry(): void {
  clearNoticeTimer()
  noticeTimer = setTimeout(() => {
    noticeTimer = null
    if (state.notice !== null) {
      setState({ ...state, notice: null })
    }
  }, 6_000)
}

function selectedOf(next: EvolutionState): EvolutionProposal | null {
  return next.pending.find((item) => item.id === next.selectedId) ?? null
}

function applySelection(
  pending: EvolutionProposal[],
  preferredId: string | null
): { selectedId: string | null; open: boolean } {
  if (pending.length === 0) {
    return { selectedId: null, open: false }
  }
  const keep = preferredId !== null && pending.some((item) => item.id === preferredId)
  return { selectedId: keep ? preferredId : pending[0].id, open: true }
}

async function fetchAll(signal?: AbortSignal): Promise<EvolutionProposal[]> {
  const rows = await apiRequest<unknown[]>({
    method: 'GET',
    path: `${PROPOSALS_PATH}?status=all`,
    signal,
  })
  if (!Array.isArray(rows)) {
    return []
  }
  return rows
    .map(normalizeProposal)
    .filter((item): item is EvolutionProposal => item !== null)
}

function refresh(options: { silent?: boolean } = {}): Promise<void> {
  if (inFlight !== null) {
    return inFlight
  }
  const silent = options.silent === true
  const firstLoad = state.lastLoadedAt === null
  if (!silent || firstLoad) {
    setState({ ...state, loading: true })
  }
  inFlight = (async () => {
    try {
      const proposals = await fetchAll()
      const { pending, history } = splitProposals(proposals)
      const preferred = state.selectedId
      const selection = applySelection(pending, preferred)
      setState({
        ...state,
        pending,
        history,
        selectedId: selection.selectedId,
        // 刷新不替用户关弹窗：空列表由弹窗显示空态，收起只由关闭/应用最后一条触发。
        open: state.open,
        loading: false,
        problem: null,
        lastLoadedAt: Date.now(),
      })
    } catch (error) {
      setState({ ...state, loading: false, problem: toProblem(error, null) })
    } finally {
      inFlight = null
    }
  })()
  return inFlight
}

function stopPolling(): void {
  if (pollTimer !== null) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

function onVisibilityChange(): void {
  if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
    void refresh({ silent: true })
  }
}

async function runAction(
  action: EvolutionAction,
  proposalId: string,
  pathSuffix: string
): Promise<void> {
  const target = state.pending.find((item) => item.id === proposalId)
  setState({ ...state, busy: action, problem: null })
  try {
    const response = await apiRequest<{ proposal?: unknown }>({
      method: 'POST',
      path: `${PROPOSALS_PATH}/${encodeURIComponent(proposalId)}/${pathSuffix}`,
      body: {},
    })
    const updated = normalizeProposal(response?.proposal) ?? target ?? null
    const current = getEvolutionState()
    const pending = current.pending.filter((item) => item.id !== proposalId)
    // dismissed 不进历史列表：历史只展示 applied / rolled_back，忽略是「不再打扰」。
    const entersHistory =
      updated !== null && (updated.status === 'applied' || updated.status === 'rolled_back')
    const history = entersHistory
      ? [updated, ...current.history.filter((item) => item.id !== updated.id)]
      : current.history
    const selection = applySelection(pending, current.selectedId)
    const notice: EvolutionNotice = {
      code: action === 'apply' ? 'applied' : action === 'dismiss' ? 'dismissed' : 'rolledBack',
      title: updated?.title ?? target?.title ?? '',
      at: Date.now(),
    }
    setState({
      ...current,
      pending,
      history,
      busy: null,
      problem: null,
      selectedId: selection.selectedId,
      // 应用/忽略最后一条后弹窗自动收起；回滚不改变当前正在看的提案。
      open: action === 'rollback' ? current.open : current.open && selection.open,
      notice,
    })
    scheduleNoticeExpiry()
  } catch (error) {
    setState({
      ...getEvolutionState(),
      busy: null,
      problem: toProblem(error, target?.target_path ?? null),
    })
  }
}

export interface EvolutionEventLike {
  type: string
  payload?: Record<string, unknown>
}

export const evolutionStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener)
    return () => listeners.delete(listener)
  },
  getSnapshot(): EvolutionState {
    return state
  },

  /** 开始 30s 轮询；幂等。标题栏挂载时调用一次即可。 */
  start(): void {
    if (started) {
      return
    }
    started = true
    void refresh({ silent: true })
    pollTimer = setInterval(() => {
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
        return // 窗口不可见时不打网络；回到前台由 visibilitychange 补一次。
      }
      void refresh({ silent: true })
    }, EVOLUTION_POLL_MS)
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVisibilityChange)
    }
  },

  stop(): void {
    started = false
    stopPolling()
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  },

  refresh(): Promise<void> {
    return refresh()
  },

  /** WS 事件接入：只认 evolution.* 三类事件，收到即刷新列表。 */
  ingestEvent(event: EvolutionEventLike | null | undefined): void {
    if (event === null || event === undefined) {
      return
    }
    if (!(EVOLUTION_EVENT_TYPES as readonly string[]).includes(event.type)) {
      return
    }
    void refresh({ silent: true })
  },

  open(): void {
    setState({ ...state, open: true })
    if (state.pending.length === 0) {
      void refresh()
    }
  },

  close(): void {
    // 关掉弹窗即清掉这一次的失败提示；下次打开从干净状态开始。
    setState({ ...state, open: false, problem: null })
  },

  /** 直接注入已拉取提案（快照恢复 / 测试用）；不触发网络。 */
  hydrate(proposals: EvolutionProposal[]): void {
    const { pending, history } = splitProposals(proposals)
    const selection = applySelection(pending, state.selectedId)
    setState({
      ...state,
      pending,
      history,
      selectedId: selection.selectedId,
      loading: false,
      problem: null,
      lastLoadedAt: Date.now(),
    })
  },

  select(proposalId: string | null): void {
    const exists = proposalId === null || state.pending.some((item) => item.id === proposalId)
    setState({ ...state, selectedId: exists ? proposalId : state.selectedId })
  },

  step(offset: number): void {
    const count = state.pending.length
    if (count === 0) {
      return
    }
    const index = Math.max(0, state.pending.findIndex((item) => item.id === state.selectedId))
    const next = (index + offset + count) % count
    setState({ ...state, selectedId: state.pending[next].id })
  },

  apply(proposalId?: string): Promise<void> {
    const id = proposalId ?? state.selectedId
    if (id === null || state.busy !== null) {
      return Promise.resolve()
    }
    return runAction('apply', id, 'apply')
  },

  dismiss(proposalId?: string): Promise<void> {
    const id = proposalId ?? state.selectedId
    if (id === null || state.busy !== null) {
      return Promise.resolve()
    }
    return runAction('dismiss', id, 'dismiss')
  },

  rollback(proposalId?: string): Promise<void> {
    const id = proposalId ?? latestAppliedOf(state)?.id ?? null
    if (id === null || state.busy !== null) {
      return Promise.resolve()
    }
    return runAction('rollback', id, 'rollback')
  },

  dismissNotice(): void {
    clearNoticeTimer()
    setState({ ...state, notice: null })
  },

  /** 409 后「刷新 Diff」：重新拉列表并清掉冲突条。 */
  refreshDiff(): Promise<void> {
    setState({ ...state, problem: null })
    return refresh()
  },

  /** 测试隔离：清空状态与定时器（不清理订阅者）。 */
  reset(): void {
    evolutionStore.stop()
    clearNoticeTimer()
    inFlight = null
    setState(initialState)
  },
}

/** 最近一条 applied 历史（底部「回滚」按钮的目标）。 */
export function latestAppliedOf(current: EvolutionState = state): EvolutionProposal | null {
  return current.history.find((item) => item.status === 'applied') ?? null
}

export function selectPendingCount(current: EvolutionState): number {
  return current.pending.length
}

export function selectPending(current: EvolutionState): EvolutionProposal[] {
  return current.pending
}

export function selectHistory(current: EvolutionState): EvolutionProposal[] {
  return current.history
}

export function selectSelected(current: EvolutionState): EvolutionProposal | null {
  return selectedOf(current)
}

export function selectOpen(current: EvolutionState): boolean {
  return current.open
}

export function selectLoading(current: EvolutionState): boolean {
  return current.loading
}

export function selectBusy(current: EvolutionState): EvolutionAction | null {
  return current.busy
}

export function selectProblem(current: EvolutionState): EvolutionProblem | null {
  return current.problem
}

export function selectNotice(current: EvolutionState): EvolutionNotice | null {
  return current.notice
}

export function selectLatestApplied(current: EvolutionState): EvolutionProposal | null {
  return latestAppliedOf(current)
}

/** 是否还有可回滚的 applied 历史（决定标题栏是否保留「更新历史」入口）。 */
export function selectHasAppliedHistory(current: EvolutionState): boolean {
  return current.history.some((item) => item.status === 'applied')
}

/** 订阅 store 的任意派生切片；桌面端纯客户端渲染，服务端快照与真实状态一致。 */
export function useEvolution<T>(selector: (current: EvolutionState) => T): T {
  return useSyncExternalStore(
    evolutionStore.subscribe,
    () => selector(state),
    () => selector(state)
  )
}
