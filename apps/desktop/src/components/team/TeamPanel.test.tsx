/**
 * P4-05 TeamPanel behaviour tests (react-dom/server, no jsdom).
 *
 * Covers: three tabs and no Graph, five status columns, role filter, atomic activity
 * sentences, ToolLogs never rendering `[object Object]`, both drawers and the 138px
 * title-bar safe area, honest 0/0 planning empty state, 7 members, local guidance
 * timeline — plus zh/en copy so the panel proves it is localized.
 */

import { readFileSync } from 'node:fs'
import { beforeEach, describe, expect, it } from 'vitest'
import type { Card, Project, RoleId, Run, SwarmSession } from '@/types/swarm'
import type { SessionSnapshot, SnapshotRun } from '@/api/client'
import { zhCN } from '@/i18n/locales/zh-CN'
import { renderMarkup } from '@/test/render'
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
  return renderMarkup(<TeamPanel sessionId="s1" />)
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
    expect(html).toContain(zhCN['team.overview'])
    expect(html).toContain(zhCN['team.board'])
    expect(html).toContain(zhCN['team.members'])
  })

  it('0/0 空会话冷静显示 Planning，不含假 Live', () => {
    const html = render()
    expect(html).toContain('0/0')
    expect(html).toContain(zhCN['status.planning'])
    expect(html).toContain('data-run-status="planning"')
    expect(html).toContain(zhCN['team.planning'])
    expect(html).not.toContain('ds-run-pill ds-run-live')
  })

  it('Overview 渲染 7 枚角色精灵与状态灯，另给「全部」入口', () => {
    const html = render()
    const roster = [...html.matchAll(/data-roster-role="([^"]+)"/g)].map((match) => match[1])
    expect(roster).toEqual([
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
    expect(html).toContain('data-testid="roster-open-members"')
  })

  it('Overview 展示当前轮次、任务计数与真实成本', () => {
    teamStore.hydrateSnapshot(makeSnapshot(FIVE_CARDS))
    const html = render()
    expect(html).toContain('第 2 轮')
    expect(html).toContain('1/5')
    expect(html).toContain('$0.42')
    expect(html).toContain('2 个进行中 · 1/5 已完成 · $0.42')
  })

  it('en-US 渲染英文文案（同一份 key，无中文默认值）', () => {
    const html = renderMarkup(<TeamPanel />, 'en-US')
    expect(html).toContain('Overview')
    expect(html).toContain('Tasks')
    expect(html).toContain('Members')
    expect(html).toContain('No chat selected')
    expect(html).not.toContain('还没有选择对话')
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
    expect(html).toContain('依据 2')
    expect(html).toContain(zhCN['task.todo'])
    expect(html).toContain(zhCN['task.blocked'])
    expect(html).not.toContain('Wave 2')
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
    expect(html).toContain(zhCN['empty.noTasks'])
    expect(html).not.toContain('data-board-column="todo"')
  })

  it('成员 chips 换行收进 372px，不允许横向滚动条（看板列自己可滚）', () => {
    teamStore.hydrateSnapshot(makeSnapshot(FIVE_CARDS))
    teamStore.setTab('board')
    const html = render()
    // 全部 + 7 个角色：一行放不下，只能换行。
    expect((html.match(/class="ds-role-chip/g) ?? []).length).toBe(8)

    const css = readFileSync(new URL('./team.css', import.meta.url), 'utf8')
    expect(css).toMatch(/\.ds-role-rail\s*\{[^}]*flex-wrap:\s*wrap/s)
    expect(css).not.toMatch(/\.ds-role-rail\s*\{[^}]*overflow-x:\s*(auto|scroll)/s)
    // 看板列自身的横向滚动是有意保留的。
    expect(css).toMatch(/\.ds-board-columns\s*\{[^}]*overflow-x:\s*auto/s)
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

  it('历史 web_fetch 按 web_extract 生成动作句，不落「正在调用」兜底', () => {
    expect(
      describeToolAction({
        actor: 'backend',
        tool: 'web_fetch',
        target: 'https://example.com/post',
        phase: 'start',
      })
    ).toBe('backend 正在提取 https://example.com/post')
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

  it('活动流渲染时间、成员、动作与本地化标签', () => {
    teamStore.ingestEvent({
      seq: 1,
      ts: 100,
      actor: 'backend',
      type: 'tool.started',
      payload: { tool: 'run_command', args: { command: 'pytest -q' } },
    })
    const html = render()
    expect(html).toContain('ds-activity-member')
    expect(html).toContain('ds-activity-action')
    expect(html).toContain(zhCN['roles.backend'])
    expect(html).toContain('正在跑 pytest -q')
    expect(html).toContain(zhCN['activity.tag.start'])
    expect(html).toContain(zhCN['team.liveActivity'])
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
    expect(html).toContain(zhCN['team.logsEmpty'])
    expect(html).toContain(zhCN['team.logsEmptyHint'])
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
    expect(state.activities[0]?.summary).toContain('2 个已读文件有改动')
    expect(state.activities[1]?.summary).toContain('swarm/s9f8e → main')

    const html = render()
    expect(html).toContain(zhCN['team.mergeQueue'])
    expect(html).toContain(zhCN['team.retryMerge'])
    expect(html).not.toContain('aria-label="Merge Queue"')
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
    expect(html).toContain(zhCN['team.comments'])
    expect(html).toContain(zhCN['team.cardGoal'])
    expect(html).toContain(zhCN['team.steer'])
  })

  it('运行详情展示工作分支、文件范围与已读记录状态', () => {
    teamStore.hydrateSnapshot(makeSnapshot(FIVE_CARDS))
    teamStore.openCard('C-03')
    teamStore.setCardDrawerTab('run')
    const html = render()
    expect(html).toContain('data-drawer-pane="run"')
    expect(html).toContain('swarm/s9f8e')
    expect(html).toContain('src/api/session.ts')
    expect(html).toContain(`已读记录：${zhCN['team.read.fresh']}`)
    expect(html).toContain(zhCN['team.ownership'])
    expect(html).not.toContain('锚点')
    expect(html).not.toContain('worktree:')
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
  it('0/0 时 Members 仍展示 7 个待命角色与内联调整入口', () => {
    teamStore.setTab('members')
    const html = render()
    const members = [...html.matchAll(/data-member-role="([^"]+)"/g)].map((match) => match[1])
    expect(new Set(members).size).toBe(7)
    expect(html).toContain(zhCN['team.membersIdle'].replace('{count}', '7'))
    expect(html).toContain(zhCN['team.steer'])
  })

  it('Members 展示 7 个角色与内联调整入口', () => {
    teamStore.hydrateSnapshot(makeSnapshot(FIVE_CARDS))
    teamStore.setTab('members')
    const html = render()
    const members = [...html.matchAll(/data-member-role="([^"]+)"/g)].map((match) => match[1])
    expect(new Set(members).size).toBe(7)
    expect(html).toContain(zhCN['team.steer'])
    expect(html).toContain(zhCN['team.modelInherit'])
    expect(html).toContain(zhCN['team.activeMembers'])
    expect(html).toContain(zhCN['team.archived'].replace('{count}', '1'))
  })

  it('Members 卡片的头像跟着 presence 画离线态（与队列表一致）', () => {
    teamStore.hydrateSnapshot({
      ...makeSnapshot(FIVE_CARDS),
      members: [
        { role: 'docs', presence: 'offline', last_active_at: null },
        { role: 'backend', presence: 'online', last_active_at: 1_699_999_880 },
      ],
    })
    teamStore.setTab('members')
    const html = render()
    const card = (role: string): string =>
      html.match(new RegExp(`<article[^>]*data-member-role="${role}"[^]*?</article>`))?.[0] ?? ''
    expect(card('docs')).toContain('data-presence="offline"')
    expect(card('backend')).toContain('data-presence="online"')
  })

  it('本地调整评论进入任务时间线并明确标记未投递', () => {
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
    expect(html).toContain(zhCN['team.deliveryLocal'])
  })
})
