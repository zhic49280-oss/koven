/**
 * P4-03 store 真实行为测试（node 环境，不 mock React）：
 * - 切换 activeSessionId 必须原子清空会话级切片（messages/turns/anchors/cost/snapshotSeq）；
 * - 切换项目必须丢弃会话列表与当前会话，防跨项目串台；
 * - snapshot hydrate 写入 project/session/messages/anchors/cost。
 */

import { beforeEach, describe, expect, it } from 'vitest'
import type { SessionSnapshot } from '@/api/client'
import type { BoardMessage, ChatTurn, Project, SwarmSession } from '@/types/swarm'
import { WorkspaceStore, workspaceStore } from './workspaceStore'

const PROJECT: Project = {
  id: 'p1',
  name: 'demo',
  root_path: 'E:/demo',
  vcs_type: 'git',
  default_base_branch: 'main',
  created_at: 1,
  updated_at: 1,
}

function session(id: string, projectId = 'p1'): SwarmSession {
  return {
    id,
    project_id: projectId,
    title: `session ${id}`,
    status: 'idle',
    created_at: 1,
    updated_at: 2,
  }
}

function snapshot(overrides: Partial<SessionSnapshot> = {}): SessionSnapshot {
  const base: SessionSnapshot = {
    project: PROJECT,
    session: session('s1'),
    runs: [
      {
        id: 'r1',
        project_id: 'p1',
        session_id: 's1',
        title: 'run',
        goal: 'goal',
        estimated_cost_usd: 0.42,
        max_run_cost_usd: 5,
        created_at: 1,
        updated_at: 1,
        waves: [],
      },
    ],
    messages: [
      {
        id: 't1',
        session_id: 's1',
        seq: 1,
        role: 'user',
        content: 'hello',
        created_at: 1,
      } satisfies ChatTurn,
    ],
    since_seq: 0,
    snapshot_seq: 7,
    turns: [{ seq: 1, role: 'user', excerpt: 'hello', truncated: false }],
    anchors: { fresh: 2, stale: 1, missing: 0, unknown: 0, total: 3, items: [] },
    memory: {},
  }
  return { ...base, ...overrides }
}

describe('workspaceStore', () => {
  let store: WorkspaceStore

  beforeEach(() => {
    store = new WorkspaceStore()
    store.setProjects([PROJECT])
    store.setSessions([session('s1'), session('s2')])
  })

  it('hydrateSnapshot 写入项目/会话/消息/锚点/成本', () => {
    store.hydrateSnapshot(snapshot())
    const state = store.getState()
    expect(state.activeProjectId).toBe('p1')
    expect(state.activeSessionId).toBe('s1')
    expect(state.activeSession?.title).toBe('session s1')
    expect(state.messages).toHaveLength(1)
    expect(state.anchors?.stale).toBe(1)
    expect(state.cost).toEqual({ usedUsd: 0.42, budgetUsd: 5 })
    expect(state.snapshotSeq).toBe(7)
    expect(store.getState().projects).toHaveLength(1)
  })

  it('hydrateSnapshot 把 board 写入独立切片（缺省为空数组）', () => {
    const board: BoardMessage[] = [
      {
        seq: 9,
        session_id: 's1',
        author: 'verifier',
        body: '证据不足',
        created_at: 3,
      },
    ]
    store.hydrateSnapshot(snapshot({ board }))
    expect(store.getState().board).toEqual(board)
    // messages 只装对话流，不会被 board 行污染。
    expect(store.getState().messages.map((turn) => turn.role)).toEqual(['user'])

    store.hydrateSnapshot(snapshot({ board: undefined }))
    expect(store.getState().board).toEqual([])
  })

  it('切换 activeSessionId 原子清空会话级切片', () => {
    store.hydrateSnapshot(snapshot())
    expect(store.getState().messages.length).toBe(1)

    store.setActiveSession('s2')

    const state = store.getState()
    expect(state.activeSessionId).toBe('s2')
    expect(state.activeSession?.id).toBe('s2')
    expect(state.messages).toEqual([])
    expect(state.turns).toEqual([])
    expect(state.anchors).toBeNull()
    expect(state.cost).toEqual({ usedUsd: 0, budgetUsd: null })
    expect(state.snapshotSeq).toBe(0)
  })

  it('重复设置同一 session 不做无谓清空', () => {
    store.hydrateSnapshot(snapshot())
    const before = store.getState()
    store.setActiveSession('s1')
    expect(store.getState()).toBe(before)
  })

  it('切换项目清空 sessions 与 activeSession', () => {
    store.hydrateSnapshot(snapshot())
    store.setActiveProject('p2')
    const state = store.getState()
    expect(state.activeProjectId).toBe('p2')
    expect(state.sessions).toEqual([])
    expect(state.activeSessionId).toBeNull()
    expect(state.activeSession).toBeNull()
    expect(state.messages).toEqual([])
  })

  it('订阅者在每次写入后收到通知', () => {
    let calls = 0
    const unsubscribe = store.subscribe(() => {
      calls += 1
    })
    store.setCost({ usedUsd: 1, budgetUsd: 2 })
    expect(calls).toBe(1)
    unsubscribe()
    store.setCost({ usedUsd: 2, budgetUsd: 2 })
    expect(calls).toBe(1)
  })

  it('全局单例可 reset 回初始态', () => {
    workspaceStore.setProjects([PROJECT])
    workspaceStore.reset()
    expect(workspaceStore.getState().projects).toEqual([])
    expect(workspaceStore.getState().messages).toEqual([])
  })
})
