/**
 * P4-04 左栏会话列表：状态徽章 + wt:/ro: 标签 + 归档折叠。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { SwarmSession } from '@/types/swarm'
import SessionList from './SessionList'
import { relativeTime, sessionBranchChip, sessionStatus } from './format'
import type { SessionFilter } from './sessionFilter'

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
const ARCHIVED = session({ id: 's-old', title: '旧会话', status: 'done', archived_at: 1 })

function render(archived: SwarmSession[] = [ARCHIVED]): string {
  return renderMarkup(
    <SessionList
      sessions={[WT, RO]}
      archivedSessions={archived}
      activeSessionId="s-wt"
      loading={false}
      onSelect={() => undefined}
      onFork={() => undefined}
      onNewSession={() => undefined}
    />
  )
}

function renderFiltered(
  filter: SessionFilter,
  sessions: SwarmSession[] = [WT, RO],
  archived: SwarmSession[] = []
): string {
  return renderMarkup(
    <SessionList
      sessions={sessions}
      archivedSessions={archived}
      activeSessionId={null}
      loading={false}
      filter={filter}
      onSelect={() => undefined}
      onFork={() => undefined}
      onNewSession={() => undefined}
    />
  )
}

function rowCount(html: string): number {
  return (html.match(/data-testid="session-row"/g) ?? []).length
}

describe('SessionList', () => {
  it('渲染真实状态徽章、分支标签与需重读提示', () => {
    const html = render()
    expect(html).toContain('工作中')
    expect(html).toContain('受阻')
    expect(html).toContain('分支 · swarm/s-wt')
    // 会话级只读已移除：没有 session_branch 的会话不再显示「只读 · main」。
    expect(html).not.toContain('只读 · main')
    expect(html).toContain('2 个文件有改动，需要重读')
    expect(html).toContain('data-status="live"')
    expect(html).toContain('data-status="blocked"')
  })

  it('归档区默认折叠，只显示计数', () => {
    const html = render()
    expect(html).toContain('已归档 (1)')
    expect(html).not.toContain('data-testid="archived-list"')
    expect(html).not.toContain('旧会话')
  })

  it('无归档时不渲染折叠入口', () => {
    expect(render([])).not.toContain('已归档')
  })

  it('每个会话行都有 Fork 入口', () => {
    const html = render()
    const forks = html.match(/data-testid="fork-session"/g) ?? []
    expect(forks).toHaveLength(2)
  })

  it('有任务时显示真实 done/total 计数', () => {
    const html = renderMarkup(
      <SessionList
        sessions={[session({ id: 's-count', cards: { done: 3, total: 7 } })]}
        archivedSessions={[]}
        activeSessionId="s-count"
        loading={false}
        onSelect={() => undefined}
        onFork={() => undefined}
        onNewSession={() => undefined}
      />
    )
    expect(html).toContain('data-testid="session-task-count"')
    expect(html).toContain('3/7 任务')
  })

  it('空会话（total=0）或字段缺失时不显示计数', () => {
    const zero = renderMarkup(
      <SessionList
        sessions={[session({ id: 's-zero', cards: { done: 0, total: 0 } })]}
        archivedSessions={[]}
        activeSessionId={null}
        loading={false}
        onSelect={() => undefined}
        onFork={() => undefined}
        onNewSession={() => undefined}
      />
    )
    expect(zero).not.toContain('data-testid="session-task-count"')
    expect(zero).not.toContain('0/0')

    const unknown = renderMarkup(
      <SessionList
        sessions={[session({ id: 's-unknown', cards: null })]}
        archivedSessions={[]}
        activeSessionId={null}
        loading={false}
        onSelect={() => undefined}
        onFork={() => undefined}
        onNewSession={() => undefined}
      />
    )
    expect(unknown).not.toContain('data-testid="session-task-count"')
  })

  it('无会话时显示空态而不是假数据', () => {
    const html = renderMarkup(
      <SessionList
        sessions={[]}
        archivedSessions={[]}
        activeSessionId={null}
        loading={false}
        onSelect={() => undefined}
        onFork={() => undefined}
        onNewSession={() => undefined}
      />
    )
    expect(html).toContain('还没有对话')
    expect(html).toContain('新建对话')
  })
})

describe('SessionList 筛选（B-A1）', () => {
  it('渲染虚线大按钮与三个筛选 chip，计数取真实会话数据', () => {
    const html = render()
    expect(html).toContain('data-testid="new-session-lg"')
    expect(html).toContain('data-testid="session-filters"')
    // WT is live (in progress), RO is blocked → 2 / 1 / 1.
    expect(html).toContain('全部<b>2</b>')
    expect(html).toContain('进行中<b>1</b>')
    expect(html).toContain('阻塞<b>1</b>')
    // Default filter is "all".
    expect(html).toContain('aria-pressed="true" data-testid="session-filter-all"')
  })

  it('切到「进行中」：列表条数 2 → 1，只剩进行中的会话', () => {
    const all = renderFiltered('all')
    expect(rowCount(all)).toBe(2)
    const active = renderFiltered('active')
    expect(rowCount(active)).toBe(1)
    expect(active).toContain('写任务')
    expect(active).not.toContain('只读调研')
    expect(active).toContain('aria-pressed="true" data-testid="session-filter-active"')
    // Section heading count follows the filtered list.
    expect(active).toContain('对话 <b>1</b>')
  })

  it('切到「阻塞」：条数 2 → 1，只剩受阻会话', () => {
    const blocked = renderFiltered('blocked')
    expect(rowCount(blocked)).toBe(1)
    expect(blocked).toContain('只读调研')
    expect(blocked).not.toContain('写任务')
    expect(blocked).toContain('aria-pressed="true" data-testid="session-filter-blocked"')
  })

  it('筛选结果为空时显示筛选空态（不是「还没有对话」）', () => {
    const html = renderFiltered('active', [RO])
    expect(rowCount(html)).toBe(0)
    expect(html).toContain('data-testid="filter-empty"')
    expect(html).toContain('没有符合筛选的对话')
    expect(html).toContain('data-testid="filter-reset"')
    expect(html).toContain('显示全部')
    // The "no chats at all" empty state must not be reused here.
    expect(html).not.toContain('还没有对话')
  })

  it('已有会话时不再显示整体空态', () => {
    expect(render()).not.toContain('data-testid="filter-empty"')
    expect(render()).not.toContain('还没有对话')
  })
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
