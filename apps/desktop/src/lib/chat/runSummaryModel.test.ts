/**
 * Round-closure data rules (moved from the retired `RunSummary.test.tsx`).
 *
 * Pure logic only: which run counts as "the latest round", and what can be read
 * out of `snapshot.runs` without inventing anything.
 */

import { describe, expect, it } from 'vitest'
import type { SnapshotRun } from '@/api/client'
import type { Card, ChatTurn } from '@/types/swarm'
import { runHasWorkspaceWrites, selectFinishedRun, summarizeRun, terminalPhaseOf } from './runSummaryModel'

function makeCard(overrides: Record<string, unknown> = {}): Card {
  return {
    id: 'c1',
    session_id: 's1',
    run_id: 'r1',
    wave: 1,
    role: 'backend',
    title: '重构合并队列',
    goal: '把合并队列改成两级串行',
    status: 'done',
    last_activity_at: 1,
    created_at: 1,
    updated_at: 1,
    ...overrides,
  } as Card
}

function makeRun(overrides: Record<string, unknown> = {}): SnapshotRun {
  return {
    id: 'r1',
    project_id: 'p1',
    session_id: 's1',
    title: '登录修复',
    goal: '修复登录态丢失',
    phase: 'completed',
    created_at: 100,
    updated_at: 200,
    waves: [],
    ...overrides,
  } as SnapshotRun
}

function wave(cards: Card[]) {
  return [{ wave: 1, status: 'done', advance_claimed: false, created_at: 1, updated_at: 2, cards }]
}

function makeTurn(overrides: Record<string, unknown> = {}): ChatTurn {
  return {
    id: 't1',
    session_id: 's1',
    run_id: 'r1',
    seq: 1,
    role: 'architect',
    content: '',
    created_at: 1,
    ...overrides,
  } as ChatTurn
}

describe('terminalPhaseOf / selectFinishedRun', () => {
  it('只把四个收口语义当成本轮结束', () => {
    expect(terminalPhaseOf('completed')).toBe('completed')
    expect(terminalPhaseOf('Interrupted')).toBe('interrupted')
    expect(terminalPhaseOf('blocked')).toBe('blocked')
    expect(terminalPhaseOf('failed')).toBe('failed')
    expect(terminalPhaseOf('running')).toBeNull()
    expect(terminalPhaseOf('paused')).toBeNull()
    expect(terminalPhaseOf(undefined)).toBeNull()
  })

  it('取最近一轮；它没结束就不出卡', () => {
    const older = makeRun({ id: 'r1', phase: 'completed', updated_at: 200 })
    const newerRunning = makeRun({ id: 'r2', phase: 'running', updated_at: 300 })
    expect(selectFinishedRun([newerRunning, older])).toBeNull()

    const olderRunning = makeRun({ id: 'r1', phase: 'running', updated_at: 200 })
    const newerDone = makeRun({ id: 'r2', phase: 'completed', updated_at: 300 })
    expect(selectFinishedRun([olderRunning, newerDone])).toBe(newerDone)

    expect(selectFinishedRun([])).toBeNull()
  })
})

describe('summarizeRun（只汇总快照里真实存在的字段）', () => {
  it('结论取自 run 的总结字段，文件跨 run/卡去重，依据 = 各卡之和', () => {
    const run = makeRun({
      summary: '登录态已在 3 处修复，测试通过',
      changed_files: ['apps/desktop/src/auth.ts'],
      waves: wave([
        makeCard({
          id: 'c1',
          evidence_count: 2,
          changed_files: ['apps/desktop/src/auth.ts', 'apps/desktop/src/api.ts'],
        }),
        makeCard({
          id: 'c2',
          evidence_count: 3,
          files_touched: ['apps/desktop/src/api.ts'],
        }),
      ]),
    })

    const data = summarizeRun(run)
    expect(data).not.toBeNull()
    expect(data?.phase).toBe('completed')
    expect(data?.conclusion).toBe('登录态已在 3 处修复，测试通过')
    expect(data?.files).toEqual([
      'apps/desktop/src/auth.ts',
      'apps/desktop/src/api.ts',
    ])
    expect(data?.evidenceCount).toBe(5)
    expect(data?.errorCode).toBeNull()
    expect(data?.errorReason).toBeNull()
  })

  it('没有总结 / 文件 / 证据时都是 0 或 null，不编内容', () => {
    const data = summarizeRun(makeRun())
    expect(data?.conclusion).toBeNull()
    expect(data?.files).toEqual([])
    expect(data?.evidenceCount).toBe(0)
  })

  it('后端给的是 summary_json 字符串时也能读出结论（v8 契约）', () => {
    const data = summarizeRun(
      makeRun({ summary_json: JSON.stringify({ summary: '两条测试已补齐，门禁全绿', files: [] }) })
    )
    expect(data?.conclusion).toBe('两条测试已补齐，门禁全绿')
  })

  it('summary_json 是坏 JSON 时如实当作没有结论，不抛错', () => {
    const data = summarizeRun(makeRun({ summary_json: '{not-json' }))
    expect(data?.conclusion).toBeNull()
  })

  it('snapshot 拍平的 summary/files/error_code 直接可用（v8 读侧回填）', () => {
    const data = summarizeRun(
      makeRun({
        phase: 'blocked',
        summary: '验收卡在证据门禁',
        files: ['backend/app.py', 'apps/desktop/src/auth.ts'],
        error_code: 'BLOCKED',
      })
    )
    expect(data?.conclusion).toBe('验收卡在证据门禁')
    expect(data?.files).toEqual(['backend/app.py', 'apps/desktop/src/auth.ts'])
    expect(data?.errorCode).toBe('BLOCKED')
  })

  it('旧后端只给 summary_json 时，文件与错误码也能读出', () => {
    const data = summarizeRun(
      makeRun({
        phase: 'failed',
        summary_json: JSON.stringify({
          summary: '两条测试补齐后仍失败',
          files: ['backend/tests/test_a.py'],
          error_code: 'TEST_FAILED',
        }),
      })
    )
    expect(data?.conclusion).toBe('两条测试补齐后仍失败')
    expect(data?.files).toEqual(['backend/tests/test_a.py'])
    expect(data?.errorCode).toBe('TEST_FAILED')
  })

  it('未收口 Run（summary_json 只有幂等键）不当摘要：三项为空', () => {
    const data = summarizeRun(
      makeRun({ summary_json: JSON.stringify({ idempotency_key: 'abc123' }) })
    )
    expect(data?.conclusion).toBeNull()
    expect(data?.files).toEqual([])
    expect(data?.errorCode).toBeNull()
  })
})

describe('runHasWorkspaceWrites（只认属于本轮的写操作）', () => {
  it('本轮 turn 里有写工具就算写过；读/查不算', () => {
    const run = makeRun({ phase: 'interrupted', waves: wave([makeCard({ id: 'c1' })]) })
    expect(runHasWorkspaceWrites(run, [makeTurn({ tool_calls_json: [{ name: 'edit_file' }] })], [])).toBe(true)
    expect(
      runHasWorkspaceWrites(
        run,
        [makeTurn({ tool_calls_json: [{ name: 'read_file' }, { name: 'web_search' }] })],
        []
      )
    ).toBe(false)
  })
})
