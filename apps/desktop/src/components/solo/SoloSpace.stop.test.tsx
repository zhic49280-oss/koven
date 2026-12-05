// @vitest-environment jsdom
/**
 * Stop confirmation wiring (W4): with `onStopRequest` the space only reports the
 * intent (session + run) and never calls the interrupt API by itself — the shell
 * asks the user first. Without the prop the direct path stays (isolated use).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { click, mount } from '@/components/common/testHarness'
import type { Mounted } from '@/components/common/testHarness'
import type { SessionSnapshot, SnapshotRun } from '@/api/client'
import type { Project, SwarmSession } from '@/types/swarm'
import { workspaceStore } from '@/stores/workspaceStore'
import SoloSpace from './SoloSpace'

const PROJECT: Project = {
  id: 'p1',
  name: 'koven-agent',
  root_path: 'E:/vscode/koven-agent',
  vcs_type: 'git',
  created_at: 1,
  updated_at: 1,
}

const SESSION: SwarmSession = {
  id: 's1',
  project_id: 'p1',
  title: '会话存储并发写',
  status: 'live',
  created_at: 1,
  updated_at: 1,
}

const RUNNING: SnapshotRun = {
  id: 'r1',
  project_id: 'p1',
  session_id: 's1',
  title: '修并发写',
  goal: '修并发写',
  phase: 'running',
  created_at: 1,
  updated_at: 2,
  waves: [],
}

let view: Mounted | null = null

afterEach(() => {
  view?.unmount()
  view = null
  vi.restoreAllMocks()
})

beforeEach(() => {
  workspaceStore.reset()
})

function hydrate(runs: SnapshotRun[]): void {
  const snapshot: SessionSnapshot = {
    project: PROJECT,
    session: SESSION,
    runs,
    messages: [],
    board: [],
    since_seq: 0,
    snapshot_seq: 3,
    turns: [],
    anchors: { fresh: 0, stale: 0, missing: 0, unknown: 0, total: 0, items: [] },
    memory: {},
    rejections: [],
  }
  workspaceStore.hydrateSnapshot(snapshot)
  workspaceStore.setActiveSession('s1')
}

describe('SoloSpace · 停止需确认', () => {
  it('有活跃 Run 时把 session + run 交给宿主，不自己调中断接口', () => {
    hydrate([RUNNING])
    const onStopRequest = vi.fn()
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    view = mount(<SoloSpace reportError={() => undefined} onStopRequest={onStopRequest} />, 'zh-CN')

    const stop = document.querySelector('[data-testid="composer-stop"]')
    expect(stop).not.toBeNull()
    click(stop)

    expect(onStopRequest).toHaveBeenCalledTimes(1)
    expect(onStopRequest).toHaveBeenCalledWith('s1', 'r1')
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  it('没有活跃 Run 时不渲染停止按钮', () => {
    hydrate([])
    const onStopRequest = vi.fn()
    view = mount(<SoloSpace reportError={() => undefined} onStopRequest={onStopRequest} />, 'zh-CN')
    expect(document.querySelector('[data-testid="composer-stop"]')).toBeNull()
    expect(onStopRequest).not.toHaveBeenCalled()
  })
})
