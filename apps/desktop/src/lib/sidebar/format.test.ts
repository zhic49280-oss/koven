/**
 * Sidebar formatting helpers (kept from the retired session-list tests).
 *
 * These three functions still render the session rows in both spaces, so the
 * contract is unchanged: branch label, status tone and relative time all come
 * back as i18n keys — never as pre-built English strings.
 */

import { describe, expect, it } from 'vitest'
import type { SwarmSession } from '@/types/swarm'
import { relativeTime, sessionBranchChip, sessionStatus } from './format'

function session(overrides: Partial<SwarmSession>): SwarmSession {
  return {
    id: 's1',
    project_id: 'p1',
    title: '会话',
    status: 'idle',
    created_at: 1,
    updated_at: Date.now() - 120_000,
    ...overrides,
  }
}

const WT = session({
  id: 's-wt',
  title: '写任务',
  status: 'live',
  workspace_mode: 'isolated_worktree',
  session_branch: 'swarm/s-wt',
  stale_anchor_count: 2,
})
const RO = session({
  id: 's-ro',
  title: '只读调研',
  status: 'blocked',
  workspace_mode: 'readonly_head',
  base_branch: 'main',
})

describe('format helpers', () => {
  it('sessionBranchChip 覆盖分支 / 当前目录 / 空', () => {
    expect(sessionBranchChip(WT)).toEqual({ key: 'branch.worktree', vars: { branch: 'swarm/s-wt' } })
    // 只读会话不再是独立形态：没有 session_branch 就回落到空占位。
    expect(sessionBranchChip(RO)).toEqual({ key: 'branch.none' })
    expect(sessionBranchChip(session({ workspace_mode: 'direct_workspace' }))).toEqual({
      key: 'branch.direct',
    })
    expect(sessionBranchChip(null)).toEqual({ key: 'branch.none' })
  })

  it('sessionStatus 未知状态回落到待命，缺省 idle', () => {
    expect(sessionStatus(undefined)).toEqual({ tone: 'idle', key: 'status.idle' })
    expect(sessionStatus('live')).toEqual({ tone: 'live', key: 'status.working' })
    expect(sessionStatus('mystery')).toEqual({ tone: 'idle', key: 'status.idle' })
  })

  it('relativeTime 兼容后端 Unix 秒与毫秒时间戳（返回 i18n key，不拼英文）', () => {
    const now = 1_700_000_060_000
    expect(relativeTime(1_700_000_000, now)).toEqual({ key: 'time.minutesAgo', vars: { n: '1' } })
    expect(relativeTime(1_699_999_940_000, now)).toEqual({ key: 'time.minutesAgo', vars: { n: '2' } })
    expect(relativeTime(now - 5_000, now)).toEqual({ key: 'time.secondsAgo', vars: { n: '5' } })
  })
})
