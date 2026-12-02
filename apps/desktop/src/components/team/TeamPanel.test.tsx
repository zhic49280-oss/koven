/**
 * P4-05 TeamPanel 行为测试（react-dom/server，不依赖 jsdom）。
 *
 * 覆盖：三页签无 Graph、五状态分列、角色过滤、Live Activity 原子句、
 * ToolLogs 绝不出现 `[object Object]`、双抽屉内容与 138px 顶栏安全区、
 * 0/0 诚实 Planning 空态、成员 7 角色、steer 本地时间线。
 */

import { readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import type { Card, Project, RoleId, Run, SwarmSession } from '@/types/swarm'
import type { SessionSnapshot, SnapshotRun } from '@/api/client'
import TeamPanel from './TeamPanel'
import {
  describeToolAction,
  formatJsonDetail,
  formatToolLogLine,
  safePreview,
  teamStore,
} from '@/stores/teamStore'
import type { ToolLogView } from '@/stores/teamStore'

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
  title: '两级 Merge Queue 重构',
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
    ...extra,
  }
}

function makeSnapshot(cards: Card[], cost = 0.42): SessionSnapshot {
  const run: Run = {
    id: 'r1',
    project_id: 'p1',
    session_id: 's1',
    title: '两级 Merge Queue 重构',
    goal: '重构合并队列',
    phase: 'running',
    current_wave: 2,
    estimated_cost_usd: cost,
    max_run_cost_usd: 1,
    created_at: 1,
    updated_at: 1,
  }
  const snapshotRun: SnapshotRun = {
    ...run,
    waves: [
      {
        wave: 2,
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
    snapshot_seq: 7,
    turns: [],
    anchors: { fresh: 0, stale: 0, missing: 0, unknown: 0, total: 0, items: [] },
    memory: {},
  }
}

const FIVE_CARDS: Card[] = [
  makeCard('C-01', '会话存储并发写', 'backend', 'contract'),
  makeCard('C-02', '重构合并队列', 'backend', 'developing', {
    handle_json: { evidence_ids: ['ev-1', 'ev-2'] },
  }),
  makeCard('C-03', '合并冲突可视化', 'frontend', 'review', {
    worktree_branch: 'swarm/s9f8e',
    evidence_status: 'fresh',
    ownership_json: ['src/api/session.ts', 'src/api/merge.ts'],
  }),
  makeCard('C-04', '补全安全审计', 'security', 'done'),
  makeCard('C-05', '验收用例补齐', 'verifier', 'blocked', {
    blocked_reason: '缺少 DoD 命令实测记录',
    last_rejection_reason: '缺少 DoD 命令实测记录',
  }),
]

function render(): string {
  return renderToStaticMarkup(<TeamPanel sessionId="s1" />)
}

function columnSlice(html: string, column: string): string {
  const marker = `data-board-column="${column}"`
  const start = html.indexOf(marker)
  expect(start, `缺少列 ${column}`).toBeGreaterThanOrEqual(0)
  const next = html.indexOf('data-board-column="', start + marker.length)
  return html.slice(start, next === -1 ? undefined : next)
}

function toolLog(overrides: Partial<ToolLogView> = {}): ToolLogView {
  return {
    id: 'log-1',
    seq: 1,
    ts: 1,
    tool: 'read_file',
    actor: 'researcher',
    role: 'researcher',
    cardId: null,
    status: 'ok',
    target: 'src/api/session.ts',
    activityKind: 'reading',
    durationMs: 61,
    args: { path: 'src/api/session.ts' },
    resultSummary: null,
    errorCode: null,
    startedAt: 1,
    ...overrides,
  }
}

beforeEach(() => {
  teamStore.reset()
})

describe('TeamPanel 页签与 Overview', () => {
  it('严格渲染 Overview / Board / Members 三页签，绝不出现 Graph', () => {
    const html = render()
    const tabs = [...html.matchAll(/data-team-tab="([^"]+)"/g)].map((match) => match[1])
    expect(tabs).toEqual(['overview', 'board', 'members'])
    expect(html).not.toContain('>Graph<')
    expect(html).not.toContain('data-team-tab="graph"')
  })

  it('0/0 空会话冷静显示 Planning，不含假 Live', () => {
    const html = render()
    expect(html).toContain('0/0')
    expect(html).toContain('Planning')
    expect(html).toContain('data-run-status="planning"')
    expect(html).toContain('待命拆解中')
    expect(html).not.toContain('ds-run-pill ds-run-live')
  })

  it('Overview 渲染 8 枚角色精灵（All + 7 角色）与状态灯', () => {
    const html = render()
    const roster = [...html.matchAll(/data-roster-role="([^"]+)"/g)].map((match) => match[1])
    expect(roster).toEqual([
      'all',
      'architect',
      'researcher',
      'frontend',
      'backend',
      'security',
      'docs',
      'verifier',
    ])
    expect(html).toContain('ds-roster-status')
    expect(html).toContain('data-activity="idle"')
  })

  it('Overview 展示当前 Wave、卡计数与真实成本', () => {
    teamStore.hydrateSnapshot(makeSnapshot(FIVE_CARDS))
    const html = render()
    expect(html).toContain('Wave 2')
    expect(html).toContain('1/5')
    expect(html).toContain('$0.42')
    expect(html).toContain('2 active · 1/5 complete · $0.42')
  })
})

describe('TeamPanel Board', () => {
  it('卡片严格按 todo/doing/review/done/blocked 五状态分列', () => {
    teamStore.hydrateSnapshot(makeSnapshot(FIVE_CARDS))
    teamStore.setTab('board')
    const html = render()

    expect(columnSlice(html, 'todo')).toContain('data-card-id="C-01"')
    expect(columnSlice(html, 'doing')).toContain('data-card-id="C-02"')
    expect(columnSlice(html, 'review')).toContain('data-card-id="C-03"')
    expect(columnSlice(html, 'done')).toContain('data-card-id="C-04"')
    expect(columnSlice(html, 'blocked')).toContain('data-card-id="C-05"')

    expect(columnSlice(html, 'done')).not.toContain('data-card-id="C-01"')
    expect(html).toContain('证据 2')
  })

  it('角色过滤轨只保留选中角色的卡片，并保留计数', () => {
    teamStore.hydrateSnapshot(makeSnapshot(FIVE_CARDS))
    teamStore.setTab('board')
    teamStore.setRoleFilter('backend')
    const html = render()

    expect(html).toContain('data-board-role-filter="backend"')
    expect(html).toContain('data-card-id="C-01"')
    expect(html).toContain('data-card-id="C-02"')
    expect(html).not.toContain('data-card-id="C-03"')
    expect(html).not.toContain('data-card-id="C-05"')
  })

  it('无卡片时显示诚实空态而不是空列', () => {
    teamStore.setTab('board')
    const html = render()
    expect(html).toContain('data-team-empty="board"')
    expect(html).toContain('暂无任务卡')
    expect(html).not.toContain('data-board-column="todo"')
  })
})

describe('Live Activity 原子动作流', () => {
  it('tool.started / tool.result 生成原子句与真实耗时', () => {
    expect(
      describeToolAction({
        actor: 'researcher',
        tool: 'read_file',
        target: 'core/db.py',
        phase: 'start',
      })
    ).toBe('researcher 正在读 core/db.py')

    expect(
      describeToolAction({
        actor: 'backend',
        tool: 'run_command',
        target: 'pytest -q',
        phase: 'result',
        durationMs: 800,
        ok: true,
      })
    ).toBe('backend 跑了 pytest -q（0.8s）')

    expect(
      describeToolAction({
        actor: 'verifier',
        tool: 'run_command',
        target: 'pytest -q',
        phase: 'result',
        durationMs: 1800,
        ok: false,
        errorCode: 'EXIT_1',
      })
    ).toBe('verifier 跑了 pytest -q（1.8s） · 失败（EXIT_1）')
  })

  it('WS 事件序列写入原子流并按最新在前排序', () => {
    teamStore.ingestEvent({
      seq: 1,
      ts: 100,
      actor: 'researcher',
      type: 'tool.started',
      payload: { tool: 'read_file', args: { path: 'core/db.py' } },
    })
    teamStore.ingestEvent({
      seq: 2,
      ts: 100.8,
      actor: 'researcher',
      type: 'tool.result',
      payload: { tool: 'read_file', ok: true },
    })

    const activities = teamStore.getState().activities
    expect(activities).toHaveLength(2)
    expect(activities[0]?.summary).toBe('researcher 读了 core/db.py（0.8s）')
    expect(activities[0]?.tag).toBe('tool-result')

    const logs = teamStore.getState().toolLogs
    expect(logs).toHaveLength(1)
    expect(logs[0]?.status).toBe('ok')
    expect(logs[0]?.durationMs).toBe(800)
  })

  it('活动流渲染一行摘要且带时间戳', () => {
    teamStore.ingestEvent({
      seq: 1,
      ts: 100,
      actor: 'backend',
      type: 'tool.started',
      payload: { tool: 'run_command', args: { command: 'pytest -q' } },
    })
    const html = render()
    expect(html).toContain('backend 正在跑 pytest -q')
    expect(html).toContain('ds-activity-summary')
  })
})

describe('ToolLogs 与 [object Object] 防线', () => {
  it('单行摘要格式为 `tool @role target · ms`', () => {
    expect(formatToolLogLine(toolLog())).toBe('read_file @researcher src/api/session.ts · 61ms')
  })

  it('嵌套对象参数 JSON 展开，渲染中绝不出现 [object Object]', () => {
    expect(safePreview({ path: 'a.ts', options: { depth: 3 } })).toContain('"depth":3')
    expect(formatJsonDetail({ path: 'a.ts', options: { depth: 3 } })).toContain('"depth": 3')

    teamStore.ingestEvent({
      seq: 1,
      ts: 100,
      actor: 'researcher',
      type: 'tool.started',
      payload: {
        tool: 'read_file',
        args: { path: 'src/api/session.ts', options: { depth: 3, cache: { hit: true } } },
      },
    })
    teamStore.openLogs()
    const html = render()
    expect(html).not.toContain('[object Object]')
    expect(html).toContain('read_file @researcher src/api/session.ts')
    expect(html).toContain('depth')
  })

  it('无工具调用时 ToolLogsDrawer 显示诚实空态', () => {
    teamStore.openLogs()
    const html = render()
    expect(html).toContain('data-team-drawer="logs"')
    expect(html).toContain('暂无工具调用')
  })

  it('merge.updated / context.stale.detected 进入 Merge Queue 与原子流', () => {
    teamStore.ingestEvent({
      seq: 1,
      ts: 100,
      actor: 'system',
      type: 'merge.updated',
      payload: {
        merge_id: 12,
        status: 'conflict',
        branch: 'swarm/s9f8e',
        target_branch: 'main',
        conflict_files: ['core/merge_queue.py'],
      },
    })
    teamStore.ingestEvent({
      seq: 2,
      ts: 101,
      actor: 'system',
      type: 'context.stale.detected',
      payload: { files: ['src/api/auth.ts', 'src/api/session.ts'] },
    })

    const state = teamStore.getState()
    expect(state.mergeQueue[0]?.status).toBe('conflict')
    expect(state.mergeQueue[0]?.conflictFiles).toEqual(['core/merge_queue.py'])
    expect(state.activities[0]?.summary).toContain('2 个锚点文件过期')
    expect(state.activities[1]?.summary).toContain('swarm/s9f8e → main')
  })

  it('兼容 tool.result / message.created 别名并入规范事件', () => {
    teamStore.ingestEvent({
      seq: 1,
      ts: 100,
      actor: 'backend',
      type: 'tool.started',
      payload: { tool: 'run_command', args: { command: 'pytest -q' } },
    })
    teamStore.ingestEvent({
      seq: 2,
      ts: 100.8,
      actor: 'backend',
      type: 'tool.result',
      payload: { tool: 'run_command', ok: true },
    })
    teamStore.ingestEvent({
      seq: 3,
      ts: 102,
      actor: 'researcher',
      type: 'message.created',
      payload: { kind: 'note', body: '已确认冲突文件清单' },
    })

    const state = teamStore.getState()
    expect(state.activities[0]?.summary).toContain('已确认冲突文件清单')
    expect(state.activities[1]?.summary).toBe('backend 跑了 pytest -q（0.8s）')
  })
})

describe('双抽屉与安全区', () => {
  it('CardDetailDrawer 评论页签展示目标与图文时间线', () => {
    teamStore.hydrateSnapshot(makeSnapshot(FIVE_CARDS))
    teamStore.openCard('C-03')
    const html = render()
    expect(html).toContain('data-team-drawer="card"')
    expect(html).toContain('评论与回执')
    expect(html).toContain('任务目标')
    expect(html).toContain('发送 steer')
  })

  it('运行详情展示工作分支、ownership 与锚点状态', () => {
    teamStore.hydrateSnapshot(makeSnapshot(FIVE_CARDS))
    teamStore.openCard('C-03')
    teamStore.setCardDrawerTab('run')
    const html = render()
    expect(html).toContain('data-drawer-pane="run"')
    expect(html).toContain('swarm/s9f8e')
    expect(html).toContain('src/api/session.ts')
    expect(html).toContain('锚点状态：新鲜（已校验）')
    expect(html).toContain('ownership')
  })

  it('抽屉 absolute 限定在 panel body，绝不 fixed，保留 138px 顶栏安全区', () => {
    teamStore.hydrateSnapshot(makeSnapshot(FIVE_CARDS))
    teamStore.openCard('C-03')
    teamStore.openLogs()
    const html = render()

    const bodyIndex = html.indexOf('data-ds-team-body')
    const cardIndex = html.indexOf('data-team-drawer="card"')
    const logsIndex = html.indexOf('data-team-drawer="logs"')
    expect(bodyIndex).toBeGreaterThanOrEqual(0)
    expect(cardIndex).toBeGreaterThan(bodyIndex)
    expect(logsIndex).toBeGreaterThan(bodyIndex)
    expect(html).toContain('data-drawer-scope="panel-body"')

    const css = readFileSync(new URL('./team.css', import.meta.url), 'utf8')
    expect(css).toMatch(/\.ds-team-panel\s*\{[^}]*min-width:\s*var\(--ds-right-min\)/s)
    expect(css).toMatch(/\.ds-team-panel\s*\{[^}]*overflow:\s*hidden/s)
    expect(css).toMatch(/\.ds-team-drawer\s*\{[^}]*position:\s*absolute/s)
    expect(css).not.toMatch(/\.ds-team-drawer\s*\{[^}]*position:\s*fixed/s)
    expect(css).toContain('--ds-window-controls-w')
    expect(css).toContain('--ds-titlebar-h')
    expect(css).not.toMatch(/#[0-9a-f]{6}/i)
  })
})

describe('Members 与 steer', () => {
  it('0/0 时 Members 仍展示 7 个待命角色与内联 Steer 入口', () => {
    teamStore.setTab('members')
    const html = render()
    const members = [...html.matchAll(/data-member-role="([^"]+)"/g)].map((match) => match[1])
    expect(new Set(members).size).toBe(7)
    expect(html).toContain('7 个角色待命')
    expect(html).toContain('派话 Steer')
  })

  it('Members 展示 7 个角色与内联 Steer 入口', () => {
    teamStore.hydrateSnapshot(makeSnapshot(FIVE_CARDS))
    teamStore.setTab('members')
    const html = render()
    const members = [...html.matchAll(/data-member-role="([^"]+)"/g)].map((match) => match[1])
    expect(new Set(members).size).toBe(7)
    expect(html).toContain('派话 Steer')
    expect(html).toContain('继承主模型')
  })

  it('本地 steer 评论进入卡片时间线并明确标记未投递', () => {
    teamStore.hydrateSnapshot(makeSnapshot(FIVE_CARDS))
    teamStore.addSteer({
      cardId: 'C-03',
      role: 'frontend',
      body: '请先补 DoD 实测记录',
      attachments: [],
      delivered: false,
    })
    teamStore.openCard('C-03')
    const html = render()
    expect(html).toContain('请先补 DoD 实测记录')
    expect(html).toContain('本地时间线（未投递）')
  })
})
