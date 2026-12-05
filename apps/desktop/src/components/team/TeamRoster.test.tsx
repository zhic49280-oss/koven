/**
 * F0-F5 队列表：排序（工作中 → 待命，同档 ROLE_ORDER）、第二行必须有内容、
 * 状态点语义（待命中性实心 / 工作中 is-working）、7 个角色不折叠、无 Zzz。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Card, Project, RoleId, Run, SwarmSession } from '@/types/swarm'
import type { MemberState, SessionSnapshot, SnapshotRun } from '@/api/client'
import type { MessageKey, MessageVars } from '@/i18n/types'
import { zhCN } from '@/i18n/locales/zh-CN'
import { renderMarkup } from '@/test/render'
import TeamPanel, { memberSecondLine } from './TeamPanel'
import {
  deriveMembers,
  sortMembersForRoster,
  splitRosterByPresence,
  teamStore,
} from '@/stores/teamStore'

const PROJECT: Project = { id: 'p1', name: 'demo', root_path: 'E:/demo', created_at: 1, updated_at: 1 }

const SESSION: SwarmSession = {
  id: 's1',
  project_id: 'p1',
  title: '对话流与团队面板',
  created_at: 1,
  updated_at: 1,
}

function makeCard(id: string, title: string, role: RoleId, status: Card['status']): Card {
  return {
    id,
    session_id: 's1',
    run_id: 'r1',
    wave: 1,
    role,
    title,
    goal: `${title} 的目标`,
    status,
    evidence_status: 'fresh',
    worktree_branch: `swarm/${id.toLowerCase()}`,
    base_commit_sha: 'aaaaaaaa1111',
    head_commit_sha: 'bbbbbbbb2222',
    attempt: 1,
    rejections: 0,
    last_activity_at: 1,
    created_at: 1,
    updated_at: 1,
  }
}

function makeSnapshot(cards: Card[], members?: MemberState[]): SessionSnapshot {
  const run: Run = {
    id: 'r1',
    project_id: 'p1',
    session_id: 's1',
    title: '对话流与团队面板',
    goal: '让团队状态说人话',
    phase: 'running',
    current_wave: 1,
    estimated_cost_usd: 0.1,
    max_run_cost_usd: 1,
    created_at: 1,
    updated_at: 1,
  }
  const snapshotRun: SnapshotRun = {
    ...run,
    waves: [{ wave: 1, status: 'working', advance_claimed: false, created_at: 1, updated_at: 1, cards }],
  }
  return {
    project: PROJECT,
    session: SESSION,
    runs: [snapshotRun],
    messages: [],
    since_seq: 0,
    snapshot_seq: 3,
    turns: [],
    anchors: { fresh: 0, stale: 0, missing: 0, unknown: 0, total: 0, items: [] },
    memory: {},
    ...(members === undefined ? {} : { members }),
  }
}

/** Test translator: same `{var}` interpolation as the i18n provider. */
function translateZh(key: MessageKey, vars?: MessageVars): string {
  const template = zhCN[key]
  if (vars === undefined) {
    return template
  }
  return template.replace(/\{(\w+)\}/g, (whole, name: string) =>
    name in vars ? String(vars[name]) : whole
  )
}

beforeEach(() => {
  teamStore.reset()
})

describe('队列表排序与文案', () => {
  it('工作中在前、待命在后；同档保持 ROLE_ORDER，7 个角色一个不少', () => {
    const members = deriveMembers(
      [
        { ...makeCardView('C-1', '重构合并队列', 'backend', 'developing') },
        { ...makeCardView('C-2', '补验收用例', 'verifier', 'review') },
      ],
      {}
    )
    const ordered = sortMembersForRoster(members).map((member) => member.role)
    expect(ordered).toEqual([
      'backend',
      'verifier',
      'architect',
      'researcher',
      'frontend',
      'security',
      'docs',
    ])
    expect(ordered).toHaveLength(7)
  })

  it('没有动作时走 i18n（待命），store 里不再出现「待命中」', () => {
    const members = deriveMembers([], {})
    for (const member of members) {
      expect(member.action).toBe('')
      expect(member.actionKey).toBe('activity.idle')
    }
    expect(JSON.stringify(members)).not.toContain('待命中')
  })

  it('工作中角色第二行显示真实工具摘要；待命显示「待命」', () => {
    teamStore.hydrateSnapshot(
      makeSnapshot([makeCard('C-01', '并发写保护', 'backend', 'developing')])
    )
    teamStore.ingestEvent({
      seq: 1,
      ts: 100,
      actor: 'backend',
      card_id: 'C-01',
      type: 'tool.started',
      payload: { tool: 'read_file', args: { path: 'core/db.py' } },
    })
    teamStore.ingestEvent({
      seq: 2,
      ts: 100.8,
      actor: 'backend',
      card_id: 'C-01',
      type: 'tool.result',
      payload: { tool: 'read_file', ok: true },
    })

    const html = renderMarkup(<TeamPanel sessionId="s1" />)
    const backendTile = html.match(/<button[^>]*data-roster-role="backend"[^>]*>[\s\S]*?<\/button>/)?.[0] ?? ''
    const docsTile = html.match(/<button[^>]*data-roster-role="docs"[^>]*>[\s\S]*?<\/button>/)?.[0] ?? ''

    expect(backendTile).toContain('data-member-state="working"')
    expect(backendTile).toContain('is-working')
    expect(backendTile).toContain('读 1')
    expect(backendTile).toContain('800ms')
    expect(docsTile).toContain('data-member-state="idle"')
    expect(docsTile).not.toContain('is-working')
    expect(docsTile).toContain(zhCN['activity.idle'])
  })

  it('全部待命时给一行说明，不再出现 7 个 Zzz；7 个卡片仍在', () => {
    const html = renderMarkup(<TeamPanel sessionId="s1" />)
    expect(html.match(/data-testid="roster-tile"/g)?.length).toBe(7)
    expect(html).toContain('data-testid="roster-all-idle"')
    expect(html).toContain(zhCN['team.membersIdle'].replace('{count}', '7'))
    expect(html).not.toContain('sp-zzz')
  })
})

describe('presence / last_active_at 接线', () => {
  it('hydrateSnapshot 合并 members：已有数据优先，缺失角色 online 且时间为 null', () => {
    teamStore.hydrateSnapshot(
      makeSnapshot([], [
        { role: 'backend', presence: 'online', last_active_at: 1_699_999_880 },
        { role: 'docs', presence: 'offline', last_active_at: null },
      ])
    )
    const byRole = new Map(teamStore.getState().members.map((member) => [member.role, member]))
    expect(byRole.get('backend')?.presence).toBe('online')
    expect(byRole.get('backend')?.lastActiveAt).toBe(1_699_999_880)
    expect(byRole.get('docs')?.presence).toBe('offline')
    expect(byRole.get('docs')?.lastActiveAt).toBeNull()
    // 快照里没有的角色不编 presence / 时间。
    expect(byRole.get('frontend')?.presence).toBe('online')
    expect(byRole.get('frontend')?.lastActiveAt).toBeNull()
  })

  it('排序三档：工作中 → 在线待命 → 离线，同档保持 ROLE_ORDER', () => {
    const members = deriveMembers(
      [
        makeCardView('C-1', '重构合并队列', 'backend', 'developing'),
        makeCardView('C-2', '补验收用例', 'verifier', 'review'),
      ],
      {},
      [
        { role: 'architect', presence: 'offline', last_active_at: null },
        { role: 'docs', presence: 'offline', last_active_at: null },
      ]
    )
    const ordered = sortMembersForRoster(members).map((member) => member.role)
    expect(ordered).toEqual([
      'backend',
      'verifier',
      'researcher',
      'frontend',
      'security',
      'architect',
      'docs',
    ])
  })

  it('离线默认折叠为一行「N 个未启用」；展开后仍显示全部 7 个', () => {
    teamStore.hydrateSnapshot(
      makeSnapshot([], [
        { role: 'docs', presence: 'offline', last_active_at: null },
        { role: 'security', presence: 'offline', last_active_at: null },
      ])
    )
    const html = renderMarkup(<TeamPanel sessionId="s1" />)
    expect(html.match(/data-testid="roster-tile"/g)?.length).toBe(5)
    expect(html).not.toContain('data-roster-role="docs"')
    expect(html).toContain('data-testid="roster-offline-fold"')
    expect(html).toContain(translateZh('team.offlineFolded', { count: 2 }))
    // 折叠时离线角色不渲染，所以不出现 Zzz。
    expect(html).not.toContain('sp-zzz')

    const expanded = splitRosterByPresence(
      sortMembersForRoster(teamStore.getState().members),
      true
    )
    expect(expanded.shown).toHaveLength(7)
    expect(expanded.folded).toHaveLength(2)
  })

  it('旧后端没有 members 字段：全部 online、不折叠、不崩溃、无 Zzz', () => {
    const snapshot = makeSnapshot([
      makeCard('C-01', '并发写保护', 'backend', 'developing'),
    ])
    expect(snapshot.members).toBeUndefined()
    teamStore.hydrateSnapshot(snapshot)

    const members = teamStore.getState().members
    expect(members).toHaveLength(7)
    expect(members.every((member) => member.presence === 'online')).toBe(true)
    expect(members.every((member) => member.lastActiveAt === null)).toBe(true)

    const html = renderMarkup(<TeamPanel sessionId="s1" />)
    expect(html.match(/data-testid="roster-tile"/g)?.length).toBe(7)
    expect(html).not.toContain('roster-offline-fold')
    expect(html).not.toContain('sp-zzz')
  })

  it('第二行：相对时间 / 无时间只显示待命 / 离线显示未启用', () => {
    const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(1_700_000_000_000)
    try {
      teamStore.hydrateSnapshot(
        makeSnapshot([], [
          { role: 'backend', presence: 'online', last_active_at: 1_699_999_880 },
          { role: 'docs', presence: 'offline', last_active_at: null },
        ])
      )
      const byRole = new Map(teamStore.getState().members.map((member) => [member.role, member]))
      expect(memberSecondLine(byRole.get('backend')!, translateZh)).toBe('待命 · 2 分钟前')
      expect(memberSecondLine(byRole.get('researcher')!, translateZh)).toBe(zhCN['activity.idle'])
      expect(memberSecondLine(byRole.get('docs')!, translateZh)).toBe(zhCN['team.memberOffline'])

      const html = renderMarkup(<TeamPanel sessionId="s1" />)
      expect(html).toContain('待命 · 2 分钟前')
    } finally {
      nowSpy.mockRestore()
    }
  })
})

/** TeamCardView 的最小构造：只填 roster 排序/文案用到的字段。 */
function makeCardView(
  id: string,
  title: string,
  role: RoleId,
  status: Card['status']
): import('@/stores/teamStore').TeamCardView {
  const card = makeCard(id, title, role, status)
  return {
    id: card.id,
    title: card.title,
    role: card.role,
    wave: 1,
    status: card.status ?? 'contract',
    column: status === 'review' ? 'review' : status === 'developing' ? 'doing' : 'todo',
    summary: '',
    evidenceCount: 0,
    attempts: 1,
    rejections: 0,
    ownership: [],
    worktreeBranch: null,
    worktreePath: null,
    baseCommit: null,
    headCommit: null,
    evidenceStatus: 'fresh',
    blockedReason: null,
    lastRejectionReason: null,
    updatedAt: 1,
  }
}
