/**
 * F0-F5 队列表：排序（工作中 → 待命，同档 ROLE_ORDER）、第二行必须有内容、
 * 状态点语义（待命中性实心 / 工作中 is-working）、7 个角色不折叠、无 Zzz。
 */

import { beforeEach, describe, expect, it } from 'vitest'
import type { Card, Project, RoleId, Run, SwarmSession } from '@/types/swarm'
import type { SessionSnapshot, SnapshotRun } from '@/api/client'
import { zhCN } from '@/i18n/locales/zh-CN'
import { renderMarkup } from '@/test/render'
import TeamPanel from './TeamPanel'
import { deriveMembers, sortMembersForRoster, teamStore } from '@/stores/teamStore'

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

function makeSnapshot(cards: Card[]): SessionSnapshot {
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
  }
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
