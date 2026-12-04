/**
 * P4-05 static snapshot export: renders Overview / Board / Members / both drawers / the
 * 0/0 empty state as a standalone HTML file (tokens.css + team.css inlined) so design
 * and review can open it directly.
 *
 * Output: docs/design/od/screenshots/p4-05-team-panel.html
 * Run: npm --prefix apps/desktop run test
 */

import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it, vi } from 'vitest'
import type { Card, Project, RoleId, Run, SwarmSession } from '@/types/swarm'
import type { SessionSnapshot, SnapshotRun } from '@/api/client'
import { zhCN } from '@/i18n/locales/zh-CN'
import { renderMarkup } from '@/test/render'
import TeamPanel from './TeamPanel'
import { teamStore } from '@/stores/teamStore'

const PROJECT: Project = {
  id: 'p1',
  name: 'dev-swarm-desktop',
  root_path: 'E:/vscode/dev-swarm-desktop',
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

function card(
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
    goal: `${title}：完成实现并跑通验收命令`,
    status,
    evidence_status: 'fresh',
    worktree_branch: 'swarm/s9f8e',
    base_commit_sha: 'aaaaaaaa1111',
    head_commit_sha: 'bbbbbbbb2222',
    attempt: 1,
    rejections: 0,
    last_activity_at: 1759000010,
    created_at: 1759000000,
    updated_at: 1759000010,
    ...extra,
  }
}

const CARDS: Card[] = [
  card('C-01', '统一会话快照的已读校验', 'architect', 'contract', { wave: 1 }),
  card('C-02', '会话存储并发写保护', 'backend', 'developing', {
    handle_json: { evidence_ids: ['ev-1', 'ev-2'] },
  }),
  card('C-03', 'Merge Queue 两级串行重构', 'backend', 'review', {
    attempt: 2,
    rejections: 1,
    ownership_json: ['core/merge_queue.py', 'src/api/merge.ts'],
    handle_json: { evidence_ids: ['ev-3', 'ev-4', 'ev-5'] },
    worktree_branch: 'swarm/s9f8e',
  }),
  card('C-04', '合并冲突可视化', 'frontend', 'review', {
    worktree_branch: 'swarm/c04abcd',
    ownership_json: ['src/components/merge/ConflictBanner.tsx'],
    handle_json: { evidence_ids: ['ev-6'] },
  }),
  card('C-05', '补充验收命令实测记录', 'verifier', 'blocked', {
    blocked_reason: '缺少验收命令实测记录',
    last_rejection_reason: '缺少验收命令实测记录',
  }),
  card('C-06', '安全审计：工作副本越界写', 'security', 'done', {
    worktree_branch: 'swarm/c06sec',
  }),
  card('C-07', '更新合并队列约定文档', 'docs', 'done', {
    worktree_branch: 'swarm/c07docs',
  }),
]

function snapshot(cost: number): SessionSnapshot {
  const run: Run = {
    id: 'r1',
    project_id: 'p1',
    session_id: 's1',
    title: '两级 Merge Queue 重构',
    goal: '把 Merge Queue 改成两级串行并在冲突时通知架构师',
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
        cards: CARDS,
      },
    ],
  }
  return {
    project: PROJECT,
    session: SESSION,
    runs: [snapshotRun],
    messages: [],
    since_seq: 0,
    snapshot_seq: 12,
    turns: [],
    anchors: { fresh: 9, stale: 3, missing: 0, unknown: 0, total: 12, items: [] },
    memory: {},
  }
}

function loadLiveData(): void {
  teamStore.reset()
  teamStore.hydrateSnapshot(snapshot(0.42))
  const events: Array<{
    seq: number
    ts: number
    actor: string
    type: string
    payload: Record<string, unknown>
  }> = [
    {
      seq: 1,
      ts: 1759000104,
      actor: 'system',
      type: 'merge.updated',
      payload: {
        merge_id: 12,
        status: 'conflict',
        branch: 'swarm/s9f8e',
        target_branch: 'main',
        conflict_files: ['core/merge_queue.py', 'src/api/auth.ts'],
        changed_files: ['core/merge_queue.py'],
      },
    },
    {
      seq: 2,
      ts: 1759000105,
      actor: 'system',
      type: 'context.stale.detected',
      payload: { paths: ['src/api/auth.ts', 'src/api/session.ts', 'docs/contract.md'] },
    },
    {
      seq: 3,
      ts: 1759000106,
      actor: 'researcher',
      type: 'board.message.created',
      payload: { kind: 'handoff', to_roles: ['verifier'], body: 'Merge Queue 第一级已合入，请复核冲突回执。' },
    },
    { seq: 4, ts: 1759000107, actor: 'researcher', type: 'tool.started', payload: { tool: 'read_file', args: { path: 'core/db.py' } } },
    { seq: 5, ts: 1759000107.096, actor: 'researcher', type: 'tool.result', payload: { tool: 'read_file', ok: true } },
    { seq: 6, ts: 1759000108, actor: 'backend', type: 'tool.started', payload: { tool: 'edit_file', args: { path: 'core/merge_queue.py' } } },
    { seq: 7, ts: 1759000108.142, actor: 'backend', type: 'tool.result', payload: { tool: 'edit_file', ok: true } },
    { seq: 8, ts: 1759000109, actor: 'verifier', type: 'tool.started', payload: { tool: 'run_command', args: { command: 'pytest -q tests/merge' } } },
    { seq: 9, ts: 1759000109.8, actor: 'verifier', type: 'tool.result', payload: { tool: 'run_command', ok: true } },
  ]
  for (const event of events) {
    teamStore.ingestEvent(event)
  }
}

const previewStyle = `
html, body { margin: 0; padding: 0; background: var(--ds-bg-canvas); }
body { padding: 18px; color: var(--ds-text); font-family: var(--ds-font-ui, "Segoe UI", "Microsoft YaHei", system-ui, sans-serif); }
.p4-gallery { display: flex; flex-wrap: wrap; gap: 16px; align-items: flex-start; }
.p4-item { display: flex; flex-direction: column; gap: 4px; }
.p4-label { font-size: 12px; font-weight: 600; color: var(--ds-text-secondary); padding-left: 2px; }
.p4-frame { position: relative; width: 372px; height: 820px; overflow: hidden; display: flex; flex-direction: column; border: 1px solid var(--ds-border); border-radius: 12px; background: var(--ds-surface-0); box-shadow: var(--ds-shadow-1); }
.p4-titlebar { position: relative; flex: none; height: var(--ds-titlebar-h); display: flex; align-items: center; gap: 8px; padding: 0 10px; border-bottom: 1px solid var(--ds-border); background: var(--ds-surface-0); color: var(--ds-text-secondary); font-size: 11px; }
.p4-brand { display: inline-flex; align-items: center; gap: 5px; font-weight: 650; }
.p4-brand i { width: 10px; height: 10px; border-radius: 3px; background: var(--ds-accent); }
.p4-winctl { position: absolute; top: 0; right: 0; bottom: 0; width: var(--ds-window-controls-w); display: flex; align-items: center; justify-content: flex-end; gap: 14px; padding-right: 12px; border-left: 1px dashed var(--ds-border-strong); color: var(--ds-text-muted); font-size: 11px; }
.p4-panel-wrap { flex: 1; min-height: 0; display: flex; }
.p4-panel-wrap > .ds-team-panel { width: 100%; height: 100%; border-left: 0; }
`.trim()

function frame(label: string, html: string): string {
  return `<div class="p4-item"><div class="p4-label">${label}</div><div class="p4-frame"><div class="p4-titlebar"><span class="p4-brand"><i></i>Dev Team Desktop</span><span>两级 Merge Queue 重构</span><span class="p4-winctl">— □ ×</span></div><div class="p4-panel-wrap">${html}</div></div></div>`
}

function readCss(path: string): string {
  return readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8')
}

describe('TeamPanel 静态快照', () => {
  it('导出 Overview / Board / Members / 双抽屉 / 0/0 空态到 p4-05-team-panel.html', () => {
    const frames: string[] = []
    // Pin the clock so re-running the suite never rewrites the exported artifact.
    const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(1_759_000_200_000)

    loadLiveData()
    teamStore.setTab('overview')
    frames.push(
      frame('概览 · 进度 + 8 个角色 + 实时动态 + 待合并队列', renderMarkup(<TeamPanel sessionId="s1" />))
    )

    teamStore.setTab('board')
    frames.push(frame('任务板 · 5 种状态分列 + 角色筛选', renderMarkup(<TeamPanel sessionId="s1" />)))

    teamStore.setTab('members')
    teamStore.focusMember('backend')
    frames.push(frame('成员 · 7 个角色 + 内联调整', renderMarkup(<TeamPanel sessionId="s1" />)))

    teamStore.setTab('overview')
    teamStore.openCard('C-03')
    teamStore.addSteer({
      cardId: 'C-03',
      role: 'backend',
      body: '这里贴了一张冲突截图，按这个 diff 修。',
      attachments: [],
      delivered: false,
    })
    frames.push(frame('任务详情 · 评论与回复（z-30）', renderMarkup(<TeamPanel sessionId="s1" />)))

    teamStore.setTab('board')
    teamStore.openCard('C-03')
    teamStore.setCardDrawerTab('run')
    frames.push(
      frame('任务详情 · 运行信息（分支 / 文件范围 / 已读记录）', renderMarkup(<TeamPanel sessionId="s1" />))
    )

    teamStore.openLogs()
    frames.push(frame('工具日志 · 单行摘要 + JSON 展开（z-40）', renderMarkup(<TeamPanel sessionId="s1" />)))

    teamStore.reset()
    frames.push(frame('还没有选择对话（未选中会话）', renderMarkup(<TeamPanel />)))
    frames.push(frame('0/0 空态（等待任务拆解）', renderMarkup(<TeamPanel sessionId="s1" />)))

    const html = `<!doctype html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>团队协作面板 静态快照</title>
<style>
${readCss('../../theme/tokens.css')}
${readCss('../../theme/scale.css')}
${readCss('./team.css')}
${previewStyle}
</style>
</head>
<body>
<main class="p4-gallery">
${frames.join('\n')}
</main>
</body>
</html>
`

    const target = fileURLToPath(
      new URL('../../../../../docs/design/od/screenshots/p4-05-team-panel.html', import.meta.url)
    )
    mkdirSync(dirname(target), { recursive: true })
    writeFileSync(target, html, 'utf8')
    nowSpy.mockRestore()

    expect(html).toContain('data-team-panel')
    expect(html).toContain('data-team-tab="overview"')
    expect(html).toContain('data-team-tab="board"')
    expect(html).toContain('data-team-tab="members"')
    expect(html).not.toContain('data-team-tab="graph"')
    expect(html).not.toContain('[object Object]')
    expect(html).toContain('researcher 读了 core/db.py（96ms）')
    expect(html).toContain('verifier 跑了 pytest -q tests/merge（0.8s）')
    expect(html).toContain(zhCN['team.liveActivity'])
    expect(html).toContain(zhCN['team.mergeQueue'])
    expect(html).toContain(zhCN['team.noSession'])
    expect(html).toContain(zhCN['team.planning'])
    expect(html).not.toContain('Swarm 阵列')
    expect(html).not.toContain('锚点')
    expect(html).not.toContain('Wave 2')
  })
})
