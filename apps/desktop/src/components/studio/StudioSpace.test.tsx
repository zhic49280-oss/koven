/**
 * StudioSpace (W2) targeted tests — SSR markup only (node environment).
 *
 * Covers: the four view entries and which pane each one mounts, board column
 * counts from real cards, the merge confirmation contract, honest empty states,
 * timeline minute bucketing, live-rail derivation, handoff lookup, session
 * delete wiring and the session-row actions entry.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { BoardMessage, Card, Project, RoleId, Run, SwarmSession } from '@/types/swarm'
import type { SessionSnapshot, SnapshotRun } from '@/api/client'
import { zhCN } from '@/i18n/locales/zh-CN'
import { renderMarkup } from '@/test/render'
import { teamStore } from '@/stores/teamStore'
import type { LiveActivity, ToolLogView } from '@/stores/teamStore'
import { workspaceStore } from '@/stores/workspaceStore'
import { DEFAULT_PROJECT_ID } from '@/components/sidebar/workMode'
import StudioSpace from './StudioSpace'
import { confirmAndMerge, deleteSwarmSession, sendMemberSteer } from './studioActions'
import {
  STUDIO_COLUMNS,
  buildTimeline,
  buildWorkingRows,
  latestHandoff,
  studioColumnsCoverBoard,
} from './studioModel'

const PROJECT: Project = {
  id: 'p1',
  name: 'koven-agent',
  root_path: 'E:/vscode/koven-agent',
  default_base_branch: 'main',
  created_at: 1,
  updated_at: 1,
}

const SESSION: SwarmSession = {
  id: 's1',
  project_id: 'p1',
  title: '会话存储并发写',
  status: 'blocked',
  agent_mode: 'collab',
  base_branch: 'main',
  cards: { done: 1, total: 4 },
  created_at: 1,
  updated_at: 1,
}

function makeCard(
  id: string,
  title: string,
  role: RoleId,
  status: Card['status'],
  extra: Partial<Card> = {}
): Card {
  return {
    id,
    session_id: 's1',
    run_id: 'r1',
    wave: 2,
    role,
    title,
    goal: `${title} goal`,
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
    ...extra,
  }
}

const CARDS: Card[] = [
  makeCard('C-01', '唯一索引迁移', 'backend', 'contract'),
  makeCard('C-02', '收敛写入路径', 'backend', 'developing'),
  makeCard('C-03', '登录 PKCE 复核', 'frontend', 'review'),
  makeCard('C-04', '安全审计补测', 'security', 'blocked', { blocked_reason: '缺少复现记录' }),
  makeCard('C-05', '索引字段决策', 'architect', 'done'),
  makeCard('C-06', '文档补写', 'docs', 'done'),
]

const BOARD: BoardMessage[] = [
  {
    seq: 3,
    session_id: 's1',
    author: 'architect',
    to_roles: ['backend'],
    kind: 'handoff',
    body: '先把唯一索引补上，旧数据迁移等确认。',
    created_at: Math.round(Date.now() / 1000) - 120,
  },
  {
    seq: 4,
    session_id: 's1',
    author: 'architect',
    to_roles: ['docs'],
    kind: 'handoff',
    body: '这条更早的交接不应该被选中。',
    created_at: Math.round(Date.now() / 1000) - 600,
  },
]

function makeSnapshot(cards: Card[], overrides: Partial<SessionSnapshot> = {}): SessionSnapshot {
  const run: Run = {
    id: 'r1',
    project_id: 'p1',
    session_id: 's1',
    title: '并发写收口',
    goal: '修掉并发写',
    phase: 'running',
    current_wave: 2,
    estimated_cost_usd: 0.42,
    max_run_cost_usd: 1,
    created_at: 1,
    updated_at: 1,
  }
  const snapshotRun: SnapshotRun = {
    ...run,
    waves: [{ wave: 2, status: 'working', advance_claimed: false, created_at: 1, updated_at: 1, cards }],
  }
  return {
    project: PROJECT,
    session: SESSION,
    runs: [snapshotRun],
    messages: [],
    board: BOARD,
    since_seq: 0,
    snapshot_seq: 7,
    turns: [],
    anchors: { fresh: 0, stale: 0, missing: 0, unknown: 0, total: 0, items: [] },
    memory: {},
    members: [
      { role: 'backend', presence: 'online', last_active_at: Math.round(Date.now() / 1000) - 12 },
      { role: 'frontend', presence: 'online', last_active_at: null },
    ],
    ...overrides,
  }
}

function hydrate(snapshot: SessionSnapshot = makeSnapshot(CARDS)): void {
  teamStore.hydrateSnapshot(snapshot)
  workspaceStore.hydrateSnapshot(snapshot)
}

function renderStudio(view?: 'mainline' | 'board' | 'timeline' | 'merge'): string {
  return renderMarkup(<StudioSpace onError={() => undefined} initialView={view} />)
}

/** Column-head count straight from the rendered markup. */
function columnCount(html: string, column: string): number | null {
  const start = html.indexOf(`data-column="${column}"`)
  if (start < 0) {
    return null
  }
  const match = /kv-studio__col-n">(\d+)</.exec(html.slice(start, start + 400))
  return match === null ? null : Number(match[1])
}

beforeEach(() => {
  teamStore.reset()
  workspaceStore.reset()
})

describe('StudioSpace views', () => {
  beforeEach(() => {
    hydrate()
  })

  it('keeps the four view entries and highlights exactly one of them', () => {
    for (const view of ['mainline', 'board', 'timeline', 'merge'] as const) {
      const html = renderStudio(view)
      const label = zhCN[`studio.nav.view.${view}`]
      expect(html).toContain(label)
      expect(html.split('aria-current="page"').length - 1).toBe(1)
      expect(html).toContain(`data-view="${view}"`)
    }
  })

  it('mounts the mainline pane (stream + composer) only for the mainline view', () => {
    const mainline = renderStudio('mainline')
    expect(mainline).toContain('kv-studio__mainline')
    expect(mainline).toContain('data-testid="composer"')
    expect(mainline).toContain('kv-studio__rail')
    expect(mainline).not.toContain('kv-studio__board')

    const board = renderStudio('board')
    expect(board).toContain('kv-studio__board')
    expect(board).not.toContain('data-testid="composer"')
    expect(board).not.toContain('kv-studio__rail')
  })

  it('shows real per-column counts in the design order', () => {
    const html = renderStudio('board')
    expect(studioColumnsCoverBoard()).toBe(true)
    expect(STUDIO_COLUMNS).toEqual(['todo', 'doing', 'review', 'blocked', 'done'])
    expect(columnCount(html, 'todo')).toBe(1)
    expect(columnCount(html, 'doing')).toBe(1)
    expect(columnCount(html, 'review')).toBe(1)
    expect(columnCount(html, 'blocked')).toBe(1)
    expect(columnCount(html, 'done')).toBe(2)
    // Design order: 待办 before 进行 before 待审 before 打回 before 完成.
    const order = STUDIO_COLUMNS.map((column) => html.indexOf(`data-column="${column}"`))
    expect(order).toEqual([...order].sort((left, right) => left - right))
  })

  it('lists real merge rows with branch, target and a merge button', () => {
    teamStore.ingestEvent({
      actor: 'system',
      type: 'merge.updated',
      payload: {
        merge_id: 1,
        branch: 'feat/session-unique',
        target_branch: 'main',
        status: 'queued',
        detail: '与 main 无冲突',
      },
    })
    const html = renderStudio('merge')
    expect(html).toContain('feat/session-unique')
    expect(html).toContain(zhCN['studio.merge.target'].replace('{branch}', 'main'))
    expect(html).toContain(zhCN['studio.merge.button'])
    expect(html).toContain(zhCN['studio.merge.status.queued'])
  })

  it('renders the session actions entry, never a fake rename action', () => {
    const html = renderStudio('mainline')
    expect(html).toContain(`aria-label="${zhCN['studio.session.menu']}"`)
    // Titles, progress and status come straight from the session row.
    expect(html).toContain('会话存储并发写')
    expect(html).toContain(zhCN['studio.session.progress'].replace('{done}', '1').replace('{total}', '4'))
    expect(html).toContain(zhCN['studio.status.blocked'])
  })
})

describe('StudioSpace empty states', () => {
  it('says so instead of inventing cards, merges or actions', () => {
    // Both stores empty: no project, no session, nothing to show.
    expect(renderStudio('mainline')).toContain(zhCN['studio.head.noSession'])

    const board = renderStudio('board')
    expect(board.split(zhCN['studio.board.empty']).length - 1).toBe(5)
    expect(columnCount(board, 'todo')).toBe(0)

    expect(renderStudio('timeline')).toContain(zhCN['studio.timeline.empty'])
    expect(renderStudio('merge')).toContain(zhCN['studio.merge.empty'])
  })
})

describe('studio merge confirmation', () => {
  const reload = () => Promise.resolve()

  it('never merges without a run', async () => {
    const merge = vi.fn()
    const confirm = vi.fn(() => true)
    const outcome = await confirmAndMerge({
      sessionId: 's1',
      runId: null,
      message: 'merge?',
      confirm,
      reload,
      merge: merge as never,
    })
    expect(outcome).toBe('no-run')
    expect(confirm).not.toHaveBeenCalled()
    expect(merge).not.toHaveBeenCalled()
  })

  it('does nothing when the user declines', async () => {
    const merge = vi.fn()
    const outcome = await confirmAndMerge({
      sessionId: 's1',
      runId: 'r1',
      message: 'merge?',
      confirm: () => false,
      reload,
      merge: merge as never,
    })
    expect(outcome).toBe('cancelled')
    expect(merge).not.toHaveBeenCalled()
  })

  it('merges the session run and refreshes the snapshot afterwards', async () => {
    const merge = vi.fn(() => Promise.resolve({ id: 1, status: 'queued' }))
    const refresh = vi.fn(reload)
    const outcome = await confirmAndMerge({
      sessionId: 's1',
      runId: 'r1',
      message: 'merge?',
      confirm: (message) => {
        expect(message).toBe('merge?')
        return true
      },
      reload: refresh,
      merge: merge as never,
    })
    expect(outcome).toBe('merged')
    expect(merge).toHaveBeenCalledWith('s1', 'r1')
    expect(refresh).toHaveBeenCalledTimes(1)
  })
})

describe('studio session actions', () => {
  it('sends DELETE to the session endpoint', async () => {
    const request = vi.fn(() => Promise.resolve({}))
    await deleteSwarmSession('s 1/2', request)
    expect(request).toHaveBeenCalledWith({ method: 'DELETE', path: '/sessions/s%201%2F2' })
  })

  it('never delivers empty guidance and reports "not delivered"', async () => {
    const steer = vi.fn(() => Promise.resolve(true))
    await expect(sendMemberSteer({ text: '   ', steer })).resolves.toBe(false)
    expect(steer).not.toHaveBeenCalled()
    await expect(sendMemberSteer({ text: 'x', steer: () => Promise.resolve(false) })).resolves.toBe(false)
  })
})

describe('studio model helpers', () => {
  it('groups the timeline by minute, newest first', () => {
    const activities: LiveActivity[] = [
      {
        id: 'a1',
        seq: 3,
        ts: 1_700_000_060,
        tag: 'tool-start',
        actor: 'backend',
        role: 'backend',
        tool: 'read_file',
        cardId: 'C-01',
        summary: 'backend 正在读 src/api/session.ts',
        action: '正在读 src/api/session.ts',
        detail: null,
        durationMs: null,
        ok: true,
      },
      {
        id: 'a2',
        seq: 2,
        ts: 1_700_000_000,
        tag: 'tool-result',
        actor: 'backend',
        role: 'backend',
        tool: 'read_file',
        cardId: 'C-01',
        summary: 'backend 读了 src/api/session.ts',
        action: '读了 src/api/session.ts',
        detail: null,
        durationMs: 61,
        ok: true,
      },
    ]
    const logs: ToolLogView[] = [
      {
        id: 'log-1',
        seq: 4,
        ts: 1_700_000_120,
        tool: 'run_command',
        actor: 'verifier',
        role: 'verifier',
        cardId: null,
        status: 'error',
        target: 'pytest -q',
        activityKind: 'running_cmd',
        durationMs: 1_200,
        args: null,
        resultSummary: null,
        errorCode: 'E1',
        startedAt: 1_700_000_120,
      },
    ]
    const groups = buildTimeline(activities, logs, (key) => key)
    expect(groups.length).toBe(3)
    expect(groups[0].entries[0].id).toBe('log-1')
    expect(groups[0].entries[0].ok).toBe(false)
    expect(groups.map((group) => group.minute)).toEqual([...groups.map((group) => group.minute)].sort().reverse())
  })

  it('derives working rows from non-idle members and the newest real event', () => {
    hydrate()
    const members = teamStore.getState().members
    const activities = teamStore.getState().activities
    const rows = buildWorkingRows(members, activities)
    // backend (developing), frontend (review) and security (blocked) are working;
    // the finished/unassigned roles stay on the standby line.
    expect(rows.map((row) => row.role).sort()).toEqual(['backend', 'frontend', 'security'])
    expect(rows.every((row) => row.activity !== 'idle' && row.activity !== 'done')).toBe(true)
  })

  it('picks the newest handoff row only', () => {
    const handoff = latestHandoff(BOARD)
    expect(handoff).not.toBeNull()
    expect(handoff?.to).toBe('backend')
    expect(handoff?.body).toContain('唯一索引')
    expect(latestHandoff([])).toBeNull()
  })
})

describe('studio empty-workspace next step', () => {
  it('offers a real add-project action in the nav and in the canvas', () => {
    // No project at all (the default workspace is registered by the engine, so
    // this is a genuinely empty install): the next step must not hide in the
    // project three-dot menu.
    const html = renderStudio('mainline')
    expect(html).toContain('data-testid="studio-add-project-nav"')
    expect(html).toContain('data-testid="studio-add-project-empty"')
    expect(html).toContain(zhCN['studio.nav.addProject'])
    // The canvas says what to do, not just "pick a session".
    expect(html).toContain(zhCN['studio.head.emptyNoProject'])
  })

  it('hides the add-project action once a project exists', () => {
    hydrate()
    const html = renderStudio('mainline')
    expect(html).not.toContain('studio-add-project')
  })
})

describe('studio project header', () => {
  it('names the default workspace instead of 未知 when the project row is missing', () => {
    const session: SwarmSession = {
      ...SESSION,
      id: 'sd',
      project_id: DEFAULT_PROJECT_ID,
      title: '日常里建的会话',
    }
    workspaceStore.setProjects([])
    workspaceStore.setActiveProject(DEFAULT_PROJECT_ID)
    workspaceStore.setSessions([session])
    workspaceStore.setActiveSession('sd')

    const html = renderStudio('mainline')
    expect(html).toContain(zhCN['studio.nav.defaultWorkspace'])
    expect(html).toContain('日常里建的会话')
    expect(html).not.toContain(zhCN['studio.common.unknown'])
  })
})

describe('studio live rail connection state', () => {
  it('does not report a disconnect when no session is selected', () => {
    // Empty stores: there is no stream to be connected to, so "已断开" would be
    // a false report; the rail keeps only its static body.
    const html = renderStudio('mainline')
    expect(html).not.toContain(zhCN['team.conn.closed'])
    expect(html).not.toContain('kv-studio__live')
  })

  it('still shows the live state once a session is selected', () => {
    hydrate()
    expect(renderStudio('mainline')).toContain('kv-studio__live')
  })
})
