/**
 * 进化提案 store 行为测试（P4-08）。
 *
 * 覆盖：列表拆分 / 计数 / 应用后移出 + toast / 409 冲突 / 目标拦截 /
 * 忽略 / 回滚 / 30s 轮询 / WS 事件刷新。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { EvolutionProposal } from '@/types/swarm'

vi.mock('@/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/client')>()
  return { ...actual, apiRequest: vi.fn() }
})

import { ApiError, apiRequest } from '@/api/client'
import {
  EVOLUTION_POLL_MS,
  evolutionStore,
  getEvolutionState,
  selectPendingCount,
} from './evolutionStore'

const apiMock = vi.mocked(apiRequest)

function proposal(overrides: Partial<EvolutionProposal> = {}): EvolutionProposal {
  return {
    id: 'evo_1',
    version: 1,
    status: 'pending',
    title: '补全验收命令',
    summary: '近 7 天 3 次退回',
    target_path: 'role_skills/backend/tdd.md',
    base_sha256: 'a'.repeat(64),
    unified_diff: '@@ -1,1 +1,1 @@\n-旧\n+新',
    risk_note: '',
    source_signal_ids: [],
    created_at: 1_000,
    applied_at: null,
    rolled_back_at: null,
    ...overrides,
  }
}

beforeEach(() => {
  evolutionStore.reset()
  apiMock.mockReset()
})

afterEach(() => {
  evolutionStore.reset()
  vi.useRealTimers()
})

describe('evolutionStore.refresh', () => {
  it('把 pending 与 applied/rolled_back 拆开，dismissed 不出现', async () => {
    apiMock.mockResolvedValueOnce([
      proposal({ id: 'p2', created_at: 300 }),
      proposal({ id: 'p1', created_at: 200 }),
      proposal({ id: 'a1', status: 'applied', applied_at: 600, created_at: 100 }),
      proposal({ id: 'r1', status: 'rolled_back', applied_at: 500, created_at: 90 }),
      proposal({ id: 'd1', status: 'dismissed', created_at: 80 }),
    ])

    await evolutionStore.refresh()

    const state = getEvolutionState()
    expect(state.loading).toBe(false)
    expect(state.pending.map((item) => item.id)).toEqual(['p2', 'p1'])
    expect(state.history.map((item) => item.id)).toEqual(['a1', 'r1'])
    expect(selectPendingCount(state)).toBe(2)
    expect(state.problem).toBeNull()
    expect(apiMock).toHaveBeenCalledWith(
      expect.objectContaining({ method: 'GET', path: '/evolution/proposals?status=all' })
    )
  })

  it('轮询每 30s 拉一次且幂等启动', async () => {
    vi.useFakeTimers()
    apiMock.mockResolvedValue([])

    evolutionStore.start()
    await vi.advanceTimersByTimeAsync(0)
    expect(apiMock).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(EVOLUTION_POLL_MS)
    expect(apiMock).toHaveBeenCalledTimes(2)

    evolutionStore.start() // 第二次 start 不叠加定时器
    await vi.advanceTimersByTimeAsync(EVOLUTION_POLL_MS)
    expect(apiMock).toHaveBeenCalledTimes(3)
  })

  it('WS evolution.proposal.ready 触发一次静默刷新', async () => {
    apiMock.mockResolvedValue([])
    evolutionStore.ingestEvent({ type: 'evolution.proposal.ready', payload: { proposal_id: 'x' } })
    await vi.waitFor(() => expect(apiMock).toHaveBeenCalledTimes(1))

    evolutionStore.ingestEvent({ type: 'tool.started', payload: {} })
    expect(apiMock).toHaveBeenCalledTimes(1)
  })
})

describe('evolutionStore.apply', () => {
  it('应用成功后移出 pending、进入历史并给出 toast 语义', async () => {
    evolutionStore.hydrate([proposal()])
    evolutionStore.open()
    apiMock.mockResolvedValueOnce({
      proposal: proposal({ status: 'applied', applied_at: 2_000 }),
    })

    await evolutionStore.apply()

    const state = getEvolutionState()
    expect(state.pending).toEqual([])
    expect(state.history).toHaveLength(1)
    expect(state.history[0].status).toBe('applied')
    expect(state.notice?.code).toBe('applied')
    expect(state.notice?.title).toBe('补全验收命令')
    expect(state.selectedId).toBeNull()
    expect(state.open).toBe(false)
    expect(state.busy).toBeNull()
  })

  it('409 BASE_SHA_MISMATCH 记录 expected/current SHA，供「刷新 Diff」提示', async () => {
    evolutionStore.hydrate([proposal()])
    apiMock.mockRejectedValueOnce(
      new ApiError(409, 'BASE_SHA_MISMATCH', '目标文件已被修改', '/evolution', '', {
        target_path: 'role_skills/backend/tdd.md',
        expected_sha256: 'aaa',
        current_sha256: 'bbb',
      })
    )

    await evolutionStore.apply()

    const problem = getEvolutionState().problem
    expect(problem?.code).toBe('BASE_SHA_MISMATCH')
    expect(problem?.status).toBe(409)
    expect(problem?.expectedSha256).toBe('aaa')
    expect(problem?.currentSha256).toBe('bbb')
    expect(problem?.targetPath).toBe('role_skills/backend/tdd.md')
    // 失败时提案仍在列表里，不清空、不误报成功。
    expect(getEvolutionState().pending).toHaveLength(1)
    expect(getEvolutionState().notice).toBeNull()
  })

  it('EVOLUTION_TARGET_FORBIDDEN 记录被拦截的 target_path', async () => {
    evolutionStore.hydrate([proposal()])
    apiMock.mockRejectedValueOnce(
      new ApiError(400, 'EVOLUTION_TARGET_FORBIDDEN', '禁止修改代码', '/evolution', '', {
        target_path: 'src/App.tsx',
      })
    )

    await evolutionStore.apply()

    const problem = getEvolutionState().problem
    expect(problem?.code).toBe('EVOLUTION_TARGET_FORBIDDEN')
    expect(problem?.targetPath).toBe('src/App.tsx')
  })

  it('刷新 Diff 重新拉列表并清掉冲突条', async () => {
    evolutionStore.hydrate([proposal()])
    apiMock.mockRejectedValueOnce(
      new ApiError(409, 'BASE_SHA_MISMATCH', '冲突', '/evolution', '', {})
    )
    await evolutionStore.apply()
    expect(getEvolutionState().problem?.code).toBe('BASE_SHA_MISMATCH')

    apiMock.mockResolvedValueOnce([proposal({ base_sha256: 'c'.repeat(64) })])
    await evolutionStore.refreshDiff()

    expect(getEvolutionState().problem).toBeNull()
    expect(getEvolutionState().pending[0].base_sha256).toBe('c'.repeat(64))
    expect(apiMock).toHaveBeenLastCalledWith(
      expect.objectContaining({ path: '/evolution/proposals?status=all' })
    )
  })
})

describe('dismiss / rollback', () => {
  it('忽略后从列表移出、不进历史，弹窗自动收起', async () => {
    evolutionStore.hydrate([proposal()])
    evolutionStore.open()
    apiMock.mockResolvedValueOnce({ proposal: proposal({ status: 'dismissed' }) })

    await evolutionStore.dismiss()

    const state = getEvolutionState()
    expect(state.pending).toEqual([])
    expect(state.history).toEqual([])
    expect(state.open).toBe(false)
    expect(state.notice?.code).toBe('dismissed')
  })

  it('回滚已应用提案：状态变 rolled_back 且给出回滚 toast', async () => {
    evolutionStore.hydrate([proposal({ id: 'a1', status: 'applied', applied_at: 2_000 })])
    apiMock.mockResolvedValueOnce({
      proposal: proposal({ id: 'a1', status: 'rolled_back', applied_at: 2_000, rolled_back_at: 3_000 }),
    })

    await evolutionStore.rollback('a1')

    const state = getEvolutionState()
    expect(state.history[0].status).toBe('rolled_back')
    expect(state.notice?.code).toBe('rolledBack')
    expect(state.busy).toBeNull()
  })

  it('默认回滚目标是最近一条 applied 历史', async () => {
    evolutionStore.hydrate([
      proposal({ id: 'a1', status: 'applied', applied_at: 2_000 }),
      proposal({ id: 'r1', status: 'rolled_back', applied_at: 1_000 }),
    ])
    apiMock.mockResolvedValueOnce({ proposal: proposal({ id: 'a1', status: 'rolled_back' }) })

    await evolutionStore.rollback()

    expect(apiMock).toHaveBeenCalledWith(
      expect.objectContaining({ path: '/evolution/proposals/a1/rollback' })
    )
  })
})
