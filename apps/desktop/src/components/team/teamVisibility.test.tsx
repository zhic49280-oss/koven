/**
 * Dev-mode work visibility:
 * - assistant message role labels come from the real `role` field (no fake fallback);
 * - the right-panel live feed consumes real WS events (tool.started / card.updated /
 *   run.updated / wave.updated), shows at most 20 rows, and has an honest empty state;
 * - member breathing + task-card fade-in animations exist and honour reduced motion.
 */

import { readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it } from 'vitest'
import type { Card, Project, RoleId, Run, SegmentedChatTurn, SwarmSession } from '@/types/swarm'
import type { SessionSnapshot, SnapshotRun } from '@/api/client'
import { zhCN } from '@/i18n/locales/zh-CN'
import { renderMarkup } from '@/test/render'
import TranscriptFeed from '@/components/chat/TranscriptFeed'
import TeamPanel from './TeamPanel'
import { LIVE_FEED_LIMIT, liveFeedActivities, teamStore } from '@/stores/teamStore'

const PROJECT: Project = {
  id: 'p1',
  name: 'demo',
  root_path: 'E:/demo',
  created_at: 1,
  updated_at: 1,
}

const SESSION: SwarmSession = {
  id: 's1',
  project_id: 'p1',
  title: '会话存储并发写保护',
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
    title: '会话存储并发写保护',
    goal: '保护并发写',
    phase: 'running',
    current_wave: 1,
    estimated_cost_usd: 0.12,
    max_run_cost_usd: 1,
    created_at: 1,
    updated_at: 1,
  }
  const snapshotRun: SnapshotRun = {
    ...run,
    waves: [
      {
        wave: 1,
        status: 'working',
        advance_claimed: false,
        created_at: 1,
        updated_at: 1,
        cards,
      },
    ],
  }
  return {
    project: PROJECT,
    session: SESSION,
    runs: [snapshotRun],
    messages: [],
    since_seq: 0,
    snapshot_seq: 4,
    turns: [],
    anchors: { fresh: 0, stale: 0, missing: 0, unknown: 0, total: 0, items: [] },
    memory: {},
  }
}

function turn(role: string, overrides: Partial<SegmentedChatTurn> = {}): SegmentedChatTurn {
  return {
    id: `t-${role || 'blank'}`,
    session_id: 's1',
    seq: 1,
    role,
    content: '正文',
    created_at: 1,
    ...overrides,
  }
}

beforeEach(() => {
  teamStore.reset()
})

describe('对话流角色标签（来自真实 role 字段）', () => {
  it('已知角色渲染中文标签与对应精灵', () => {
    const html = renderMarkup(<TranscriptFeed messages={[turn('researcher')]} waves={[]} />)
    expect(html).toContain('data-testid="message-role-label"')
    expect(html).toContain(zhCN['roles.researcher'])
    expect(html).not.toContain(zhCN['roles.unknown'])
  })

  it('role 缺失或未知时不渲染标签，也不冒充架构师', () => {
    const html = renderMarkup(<TranscriptFeed messages={[turn('')]} waves={[]} />)
    expect(html).toContain('data-testid="message-row"')
    expect(html).not.toContain('data-testid="message-role-label"')
    expect(html).not.toContain(zhCN['roles.unknown'])
    expect(html).not.toContain(zhCN['roles.architect'])
  })
})

describe('右栏实时动态', () => {
  it('没有事件时显示空态「成员开始干活后会出现在这里」', () => {
    const html = renderMarkup(<TeamPanel sessionId="s1" />)
    expect(html).toContain('data-team-empty="activity"')
    expect(html).toContain(zhCN['empty.noActivity'])
    expect(html).toContain(zhCN['team.noActivityHint'])
  })

  it('tool.started / card.updated / run.updated 各渲染一行：时间 + 成员 + 动作 + 任务卡标题', () => {
    teamStore.hydrateSnapshot(makeSnapshot([makeCard('C-01', '会话存储并发写保护', 'backend', 'developing')]))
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
      ts: 101,
      actor: 'backend',
      card_id: 'C-01',
      type: 'card.updated',
      payload: { id: 'C-01', status: 'review' },
    })
    teamStore.ingestEvent({
      seq: 3,
      ts: 102,
      actor: 'system',
      type: 'run.updated',
      payload: { phase: 'running' },
    })

    const html = renderMarkup(<TeamPanel sessionId="s1" />)
    const rows = html.match(/data-testid="live-activity-row"/g) ?? []
    expect(rows).toHaveLength(3)
    expect(html).toMatch(/ds-activity-time">\d{2}:\d{2}:\d{2}</)
    expect(html).toContain(zhCN['roles.backend'])
    expect(html).toContain('正在读 core/db.py')
    expect(html).toContain('会话存储并发写保护')
    expect(html).toContain(zhCN['activity.tag.card'])
    expect(html).toContain('待验收')
    expect(html).toContain(zhCN['activity.tag.run'])
    expect(html).toContain('运行阶段：进行中')
    expect(html).toContain(zhCN['team.actorSystem'])
  })

  it('最多展示 20 条，最新的在前', () => {
    for (let index = 1; index <= LIVE_FEED_LIMIT + 5; index += 1) {
      teamStore.ingestEvent({
        seq: index,
        ts: 100 + index,
        actor: 'frontend',
        type: 'tool.started',
        payload: { tool: 'read_file', args: { path: `src/file-${String(index)}.ts` } },
      })
    }
    const feed = teamStore.getState().activities
    expect(feed).toHaveLength(LIVE_FEED_LIMIT + 5)
    expect(liveFeedActivities(feed)).toHaveLength(LIVE_FEED_LIMIT)
    expect(liveFeedActivities(feed)[0]?.summary).toContain('file-25.ts')

    const html = renderMarkup(<TeamPanel sessionId="s1" />)
    const rows = html.match(/data-testid="live-activity-row"/g) ?? []
    expect(rows).toHaveLength(LIVE_FEED_LIMIT)
  })

  it('card.updated 更新已存在的卡；没有快照时只记动作、不凭空造卡', () => {
    teamStore.ingestEvent({
      seq: 1,
      ts: 100,
      actor: 'backend',
      type: 'card.updated',
      payload: { id: 'C-404', status: 'done' },
    })
    const state = teamStore.getState()
    expect(state.cards).toHaveLength(0)
    expect(state.activities).toHaveLength(0)
  })
})

describe('动效与 reduced-motion', () => {
  it('「工作中」成员卡带 data-member-working，动效 1.6s 呼吸', () => {
    teamStore.hydrateSnapshot(makeSnapshot([makeCard('C-01', '并发写保护', 'backend', 'developing')]))
    teamStore.setTab('members')
    const html = renderMarkup(<TeamPanel sessionId="s1" />)
    const member = html.match(/<article[^>]*data-member-role="backend"[^>]*>/)?.[0] ?? ''
    expect(member).toContain('data-member-working="true"')
    expect(member).toContain('is-working')
    const idle = html.match(/<article[^>]*data-member-role="docs"[^>]*>/)?.[0] ?? ''
    expect(idle).toContain('data-member-working="false"')

    const css = readFileSync(new URL('./team.css', import.meta.url), 'utf8')
    expect(css).toMatch(/\.ds-member-card\.is-working\s*\{[^}]*animation:\s*ds-member-breathe\s+1\.6s/s)
    expect(css).toContain('@keyframes ds-member-breathe')
    expect(css).toMatch(/\.ds-task-card\s*\{[^}]*animation:\s*ds-task-card-in\s+180ms/s)
    expect(css).toContain('@keyframes ds-task-card-in')
    expect(css).toMatch(
      /@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[\s\S]*\.ds-member-card\.is-working[\s\S]*animation:\s*none/s
    )
    expect(css).toMatch(
      /@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[\s\S]*\.ds-task-card[\s\S]*animation:\s*none/s
    )
  })
})
