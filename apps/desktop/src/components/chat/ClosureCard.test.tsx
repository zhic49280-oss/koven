/**
 * Closure card: the run's conclusion / changed files / evidence count / failure
 * reason, rendered by the new mainline (`kv-closure`).
 *
 * Text assertions only (SSR snapshot), no screenshots; the point is "no data
 * says so" — the same rule the retired `RunSummary` card enforced.
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { SnapshotRun } from '@/api/client'
import type { Card, ChatTurn } from '@/types/swarm'
import ClosureCard from './ClosureCard'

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

describe('ClosureCard 渲染', () => {
  it('completed：标题 + 结论 + 文件数 + 依据 N', () => {
    const html = renderMarkup(
      <ClosureCard
        run={makeRun({
          summary: '登录态已在 3 处修复，测试通过',
          waves: wave([
            makeCard({ id: 'c1', evidence_count: 2, changed_files: ['src/auth.ts'] }),
            makeCard({ id: 'c2', evidence_count: 3, files_touched: ['src/api.ts'] }),
          ]),
        })}
      />
    )
    expect(html).toContain('data-testid="run-summary"')
    expect(html).toContain('本轮已结束 · 完成')
    expect(html).toContain('登录态已在 3 处修复，测试通过')
    expect(html).toContain('改动文件')
    expect(html).toContain('2 个文件')
    expect(html).toContain('依据 5')
    expect(html).toContain('src/auth.ts')
    expect(html).toContain('src/api.ts')
    expect(html).not.toContain('错误')
  })

  it('completed 但没有数据：如实说「没有」，不显示错误行', () => {
    const html = renderMarkup(<ClosureCard run={makeRun()} />)
    expect(html).toContain('本次没有生成总结')
    expect(html).toContain('没有文件改动')
    expect(html).toContain('依据 0')
    expect(html).not.toContain('data-testid="run-summary-error"')
  })

  it('blocked：标题为卡住，并给出错误码与原因', () => {
    const html = renderMarkup(
      <ClosureCard
        run={makeRun({
          phase: 'blocked',
          error: { code: 'EVIDENCE_GATE', message: '缺少 DoD 命令实测记录' },
        })}
      />
    )
    expect(html).toContain('本轮已结束 · 卡住')
    expect(html).toContain('data-testid="run-summary-error"')
    expect(html).toContain('EVIDENCE_GATE')
    expect(html).toContain('缺少 DoD 命令实测记录')
  })

  it('snapshot 回填的 summary/files/error_code 渲染文件列表与错误码', () => {
    const html = renderMarkup(
      <ClosureCard
        run={makeRun({
          phase: 'blocked',
          summary: '三条测试已补，仍卡在验收门禁',
          files: ['backend/app.py', 'apps/desktop/src/auth.ts'],
          error_code: 'BLOCKED',
        })}
      />
    )
    expect(html).toContain('三条测试已补，仍卡在验收门禁')
    expect(html).toContain('2 个文件')
    expect(html).toContain('backend/app.py')
    expect(html).toContain('apps/desktop/src/auth.ts')
    expect(html).toContain('data-testid="run-summary-error"')
    expect(html).toContain('BLOCKED')
  })

  it('未收口 Run 不放摘要内容：只有幂等键时写「没有」且无错误行', () => {
    const html = renderMarkup(
      <ClosureCard run={makeRun({ summary_json: JSON.stringify({ idempotency_key: 'abc123' }) })} />
    )
    expect(html).toContain('本次没有生成总结')
    expect(html).toContain('没有文件改动')
    expect(html).not.toContain('abc123')
    expect(html).not.toContain('data-testid="run-summary-error"')
  })

  it('未收口且还在跑的 Run 不渲染结果卡（不占位空卡）', () => {
    const html = renderMarkup(
      <ClosureCard
        run={makeRun({ phase: 'planning', summary_json: JSON.stringify({ idempotency_key: 'abc123' }) })}
      />
    )
    expect(html).toBe('')
  })

  it('failed：标题为失败；原因缺失时退回卡片 blocked_reason', () => {
    const html = renderMarkup(
      <ClosureCard
        run={makeRun({
          phase: 'failed',
          waves: wave([makeCard({ id: 'c1', status: 'blocked', blocked_reason: '验收命令退出码 1' })]),
        })}
      />
    )
    expect(html).toContain('本轮已结束 · 失败')
    expect(html).toContain('验收命令退出码 1')
  })

  it('interrupted：标题为被停止，没有错误数据就不显示错误行', () => {
    const html = renderMarkup(<ClosureCard run={makeRun({ phase: 'interrupted' })} />)
    expect(html).toContain('本轮已结束 · 被停止')
    expect(html).not.toContain('data-testid="run-summary-error"')
  })

  it('还在跑的 run 不渲染结果卡', () => {
    expect(renderMarkup(<ClosureCard run={makeRun({ phase: 'running' })} />)).toBe('')
  })

  it('停止后本轮有写操作：显示「文件保留在工作区」说明', () => {
    const html = renderMarkup(
      <ClosureCard
        run={makeRun({ phase: 'interrupted', waves: wave([makeCard({ id: 'c1' })]) })}
        messages={[makeTurn({ tool_calls_json: [{ name: 'edit_file' }] })]}
      />
    )
    expect(html).toContain('本轮已结束 · 被停止')
    expect(html).toContain('data-testid="run-summary-retained"')
    expect(html).toContain('已停止。改过的文件保留在工作区，不会自动恢复')
  })

  it('停止后只有读/查（纯对话）：不显示保留说明', () => {
    const html = renderMarkup(
      <ClosureCard
        run={makeRun({ phase: 'interrupted', waves: wave([makeCard({ id: 'c1' })]) })}
        messages={[
          makeTurn({ tool_calls_json: [{ name: 'read_file' }, { name: 'web_search' }] }),
        ]}
      />
    )
    expect(html).toContain('本轮已结束 · 被停止')
    expect(html).not.toContain('data-testid="run-summary-retained"')
    expect(html).not.toContain('已停止。改过的文件保留在工作区，不会自动恢复')
  })

  it('worker 的写操作按本轮卡片归属：属于本轮才显示', () => {
    const run = makeRun({ phase: 'interrupted', waves: wave([makeCard({ id: 'c1' })]) })
    const owned = renderMarkup(
      <ClosureCard run={run} toolLogs={[{ tool: 'write_file', cardId: 'c1' }]} />
    )
    expect(owned).toContain('data-testid="run-summary-retained"')

    const foreign = renderMarkup(
      <ClosureCard run={run} toolLogs={[{ tool: 'write_file', cardId: 'other-card' }]} />
    )
    expect(foreign).not.toContain('data-testid="run-summary-retained"')
  })

  it('别的轮次的写操作不算本轮：run_id 不匹配就不显示', () => {
    const html = renderMarkup(
      <ClosureCard
        run={makeRun({ phase: 'interrupted', waves: wave([makeCard({ id: 'c1' })]) })}
        messages={[
          makeTurn({ run_id: 'r2', tool_calls_json: [{ name: 'delete_file' }] }),
        ]}
      />
    )
    expect(html).not.toContain('data-testid="run-summary-retained"')
  })

  it('正常完成的一轮即使有写操作，也不显示停止说明', () => {
    const html = renderMarkup(
      <ClosureCard
        run={makeRun({ phase: 'completed', waves: wave([makeCard({ id: 'c1' })]) })}
        messages={[makeTurn({ tool_calls_json: [{ name: 'run_command' }] })]}
      />
    )
    expect(html).not.toContain('data-testid="run-summary-retained"')
  })
})
