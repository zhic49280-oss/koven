// @vitest-environment jsdom
/**
 * Workspace v2 shell — the four behaviours the rebuild must not regress:
 *
 * 1. 标题栏 mode switch: 日常 ⇄ 工作室 flips `is-active` and persists the choice;
 * 2. 日常空态: with no project the design's empty `msg` block and its actions show;
 * 3. 工作室看板: the five design columns render the real card tree derived from
 *    the snapshot (`todo / doing / review / rejected / done`);
 * 4. 合并确认: 「合并」 opens the design's dialog and only the confirm button calls
 *    `POST /sessions/{id}/merges`.
 *
 * Data is seeded through the real store hydrators; only the HTTP boundary is
 * mocked, so the assertions are about wiring, not about fixtures.
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { ModalsProvider } from '@/ui/states'
import { fetchSessionSnapshot, mergeSession } from '@/api/client'
import { WORK_MODE_STORAGE_KEY } from '@/lib/sidebar/workMode'
import type { SessionSnapshot } from '@/api/client'
import type { Card } from '@/types/swarm'
import { teamStore } from '@/stores/teamStore'
import { workspaceStore } from '@/stores/workspaceStore'
import Workspace from './Workspace'

vi.mock('@/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/client')>()
  return {
    ...actual,
    fetchSessionSnapshot: vi.fn(async () => buildSnapshot()),
    mergeSession: vi.fn(async () => ({ id: 1, status: 'merged' })),
  }
})

const mergeSessionMock = vi.mocked(mergeSession)
const fetchSessionSnapshotMock = vi.mocked(fetchSessionSnapshot)

function card(id: string, status: Card['status'], title: string, role: Card['role']): Card {
  return {
    id,
    session_id: 's1',
    run_id: 'r1',
    wave: 1,
    role,
    title,
    goal: title,
    status,
    last_activity_at: 1_700_000_000,
    created_at: 1_700_000_000,
    updated_at: 1_700_000_000,
  }
}

function buildSnapshot(): SessionSnapshot {
  return {
    project: {
      id: 'p1',
      name: 'koven-agent',
      root_path: 'E:/repo/koven-agent',
      created_at: 1_700_000_000,
      updated_at: 1_700_000_000,
    },
    session: {
      id: 's1',
      project_id: 'p1',
      title: '会话存储并发写',
      agent_mode: 'collab',
      workspace_path: 'E:/repo/koven-agent/.koven/s1',
      created_at: 1_700_000_000,
      updated_at: 1_700_000_000,
      archived_at: null,
      cards: { done: 1, total: 4 },
    },
    runs: [
      {
        id: 'r1',
        project_id: 'p1',
        session_id: 's1',
        title: '并发写：唯一索引与迁移',
        goal: '把并发写收口',
        phase: 'running',
        current_wave: 1,
        created_at: 1_700_000_000,
        updated_at: 1_700_000_000,
        waves: [
          {
            wave: 1,
            status: 'running',
            advance_claimed: false,
            created_at: 1_700_000_000,
            updated_at: 1_700_000_000,
            cards: [
              card('K-412', 'contract', '补并发写迁移的中文说明', 'docs'),
              card('K-409', 'developing', '唯一索引迁移与旧数据清洗', 'backend'),
              card('K-407', 'review', '启动引导的空态与首次配置', 'frontend'),
              card('K-405', 'blocked', '团队预设的冲突校验', 'verifier'),
              card('K-403', 'done', '并发写的索引字段决策', 'architect'),
            ],
          },
        ],
      },
    ],
    messages: [],
    board: [],
    since_seq: 0,
    snapshot_seq: 5,
    turns: [],
    anchors: { fresh: 0, stale: 0, missing: 0, unknown: 0, total: 0, items: [] },
    memory: {},
    rejections: [],
    members: [],
  }
}

let root: Root | null = null
let container: HTMLDivElement | null = null

function mount(initialSpace?: 'solo' | 'studio'): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <ModalsProvider>
          <Workspace initialSpace={initialSpace} />
        </ModalsProvider>
      </I18nProvider>
    )
  })
}

async function flush(): Promise<void> {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

function click(selector: string): void {
  const element = document.querySelector(selector)
  if (element === null) {
    throw new Error(`missing ${selector}`)
  }
  act(() => {
    ;(element as HTMLElement).click()
  })
}

beforeEach(() => {
  workspaceStore.reset()
  teamStore.reset()
  window.localStorage.clear()
  mergeSessionMock.mockClear()
})

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  root = null
  container?.remove()
  container = null
  document.body.innerHTML = ''
  window.localStorage.clear()
})

describe('workspace shell', () => {
  it('标题栏模式切换：日常 → 工作室，两个空间都挂载并持久化选择', async () => {
    mount()
    await flush()

    const solo = document.querySelector('#space-solo')
    const studio = document.querySelector('#space-studio')
    expect(solo?.className).toContain('is-active')
    expect(studio?.className).not.toContain('is-active')
    expect(
      document.querySelector('.mode-switch button[data-space="solo"]')?.getAttribute('aria-selected')
    ).toBe('true')

    click('.mode-switch button[data-space="studio"]')
    expect(document.querySelector('#space-studio')?.className).toContain('is-active')
    expect(document.querySelector('#space-solo')?.className).not.toContain('is-active')
    expect(
      document.querySelector('.mode-switch button[data-space="studio"]')?.getAttribute('aria-selected')
    ).toBe('true')
    expect(window.localStorage.getItem(WORK_MODE_STORAGE_KEY)).toBe('dev')
  })

  it('日常空态：没有项目时给出设计稿的提示块与「添加文件夹」入口', async () => {
    mount('solo')
    await flush()

    const empty = document.querySelector('[data-testid="workspace-solo-empty"]')
    expect(empty).not.toBeNull()
    expect(empty?.className).toContain('msg')
    expect(document.querySelector('[data-testid="workspace-solo-add-project"]')).not.toBeNull()
    // The hero block is the design's own: date · heading · lede · suggestions.
    expect(document.querySelector('.today')?.textContent?.length).toBeGreaterThan(0)
    expect(document.querySelector('.sugg')).not.toBeNull()
    expect(document.querySelector('[data-testid="workspace-composer"]')).not.toBeNull()
  })

  it('工作室看板：五列按真实卡片状态落位', async () => {
    const snapshot = buildSnapshot()
    workspaceStore.hydrateSnapshot(snapshot)
    teamStore.hydrateSnapshot(snapshot)

    mount('studio')
    await flush()

    click('.nav-item[data-view-target="board"]')
    expect(document.querySelector('[data-testid="workspace-canvas"]')?.getAttribute('data-view')).toBe('board')

    const columns = Array.from(document.querySelectorAll('.board-grid .kanban-col')).map((column) =>
      column.getAttribute('data-col')
    )
    expect(columns).toEqual(['todo', 'doing', 'review', 'rejected', 'done'])

    const titlesByColumn = (col: string): string[] =>
      Array.from(document.querySelectorAll(`.kanban-col[data-col="${col}"] .kcard h3`)).map(
        (node) => node.textContent ?? ''
      )
    expect(titlesByColumn('todo')).toEqual(['补并发写迁移的中文说明'])
    expect(titlesByColumn('doing')).toEqual(['唯一索引迁移与旧数据清洗'])
    expect(titlesByColumn('review')).toEqual(['启动引导的空态与首次配置'])
    expect(titlesByColumn('rejected')).toEqual(['团队预设的冲突校验'])
    expect(titlesByColumn('done')).toEqual(['并发写的索引字段决策'])

    // v2 nav-foot: the run strip (with its live pulse) only exists while a run does.
    const strip = document.querySelector('.nav-foot .run-strip')
    expect(strip).not.toBeNull()
    expect(strip?.querySelector('.pulse')).not.toBeNull()
    expect(strip?.querySelector('.name')?.textContent).toContain('R1')
  })

  it('没有 run 时左栏不渲染 run-strip', async () => {
    const empty = buildSnapshot()
    empty.runs = []
    fetchSessionSnapshotMock.mockResolvedValueOnce(empty)
    workspaceStore.hydrateSnapshot(empty)
    teamStore.hydrateSnapshot(empty)

    mount('studio')
    await flush()

    expect(document.querySelector('.run-strip')).toBeNull()
  })

  it('合并确认：只有对话框里的确认按钮才调用合并接口', async () => {
    const snapshot = buildSnapshot()
    workspaceStore.hydrateSnapshot(snapshot)
    teamStore.hydrateSnapshot(snapshot)
    teamStore.ingestEvent({
      type: 'merge.updated',
      actor: 'system',
      payload: {
        merge_id: 1,
        branch: 'feat/session-unique',
        target_branch: 'main',
        status: 'queued',
        conflict_files: [],
        detail: '会话表唯一索引',
      },
    })

    mount('studio')
    await flush()

    click('.nav-item[data-view-target="merge"]')
    click('[data-testid="workspace-merge-confirm-1"]')

    const dialog = document.querySelector('[data-testid="kv-merge-gate"]')
    expect(dialog).not.toBeNull()
    expect(dialog?.textContent).toContain('feat/session-unique')
    expect(mergeSessionMock).not.toHaveBeenCalled()

    click('[data-testid="kv-merge-gate-confirm"]')
    await flush()
    expect(mergeSessionMock).toHaveBeenCalledWith('s1', 'r1')
  })

  it('改动审阅：没有 diff 数据时给空态，接受/拒绝保持未接线', async () => {
    const snapshot = buildSnapshot()
    workspaceStore.hydrateSnapshot(snapshot)
    teamStore.hydrateSnapshot(snapshot)
    teamStore.ingestEvent({
      type: 'merge.updated',
      actor: 'system',
      payload: {
        merge_id: 1,
        branch: 'feat/session-unique',
        target_branch: 'main',
        status: 'queued',
        conflict_files: [],
        detail: '会话表唯一索引',
      },
    })

    mount('studio')
    await flush()

    click('.nav-item[data-view-target="merge"]')
    click('.merge-row button.ghost')
    expect(document.querySelector('[data-testid="workspace-canvas"]')?.getAttribute('data-view')).toBe('diff')

    // Empty state, not an invented diff; the review buttons are not wired.
    expect(document.querySelector('[data-testid="diff-empty"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="workspace-diff"]')?.getAttribute('data-wired')).toBe(
      'false'
    )
  })

  it('会话多选：进入多选后轨道换成批量条，取消回到普通列表', async () => {
    const snapshot = buildSnapshot()
    workspaceStore.hydrateSnapshot(snapshot)
    teamStore.hydrateSnapshot(snapshot)

    mount('studio')
    await flush()

    // Default: single click switches sessions (the plain .sess list is mounted).
    expect(document.querySelector('[data-testid="workspace-session-list"]')).not.toBeNull()

    click('[data-testid="workspace-session-bulk"]')
    expect(document.querySelector('[data-testid="bulk-boundary"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="workspace-session-list"]')).toBeNull()
    expect(document.querySelector('[data-testid="bulk-row-s1"]')).not.toBeNull()

    click('[data-testid="bulk-cancel"]')
    expect(document.querySelector('[data-testid="bulk-boundary"]')).toBeNull()
    expect(document.querySelector('[data-testid="workspace-session-list"]')).not.toBeNull()
  })
  it('命令面板：按钮打开，Esc 关闭', async () => {
    mount('solo')
    await flush()

    click('[aria-label="命令面板"]')
    await flush()
    expect(document.querySelector('.palette.open')).not.toBeNull()
    expect(document.body.textContent).toContain('切换到工作室空间')

    const input = document.querySelector('.palette-input input')
    expect(input).not.toBeNull()
    act(() => {
      input?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    })
    await flush()
    expect(document.querySelector('.palette.open')).toBeNull()
  })

})
