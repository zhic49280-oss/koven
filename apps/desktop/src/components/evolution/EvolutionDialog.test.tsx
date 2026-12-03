/**
 * 进化提案弹窗渲染测试（P4-08）。
 *
 * SSR 渲染重点：双列 Diff 的着色类名、409 黄条 + 刷新按钮、禁止目标红条、
 * 回滚按钮的可用性、应用成功后的 toast 文案。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { EvolutionProposal } from '@/types/swarm'

vi.mock('@/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/client')>()
  return { ...actual, apiRequest: vi.fn() }
})

import { ApiError, apiRequest } from '@/api/client'
import { renderMarkup } from '@/test/render'
import { evolutionStore, getEvolutionState } from '@/stores/evolutionStore'
import { shortSha } from './diff'
import EvolutionDialog, { EvolutionToast } from './EvolutionDialog'

const apiMock = vi.mocked(apiRequest)

function proposal(overrides: Partial<EvolutionProposal> = {}): EvolutionProposal {
  return {
    id: 'evo_1',
    version: 3,
    status: 'pending',
    title: '补全验收命令',
    summary: '近 7 天 3 次退回',
    target_path: 'role_skills/backend/tdd.md',
    base_sha256: '9f2c3d4e5f60718293a4b5c6d7e8f901234567890abcdef1234567890abcdefa41',
    unified_diff: [
      '@@ -10,4 +10,4 @@',
      ' ## 提交前检查',
      ' 每张卡交卷前，必须留下可复现的执行证据。',
      '-（旧）提交前请确保测试通过',
      '+修改文件后必须先跑 test 再交卷',
    ].join('\n'),
    risk_note: '只影响 backend 角色提示词',
    source_signal_ids: [],
    created_at: 1_700_000_000,
    applied_at: null,
    rolled_back_at: null,
    ...overrides,
  }
}

function buttonTag(html: string, testId: string): string {
  const match = new RegExp(`<button[^>]*data-testid="${testId}"[^>]*>`).exec(html)
  if (match === null) {
    throw new Error(`button ${testId} not found`)
  }
  return match[0]
}

beforeEach(() => {
  evolutionStore.reset()
  apiMock.mockReset()
})

afterEach(() => {
  evolutionStore.reset()
})

describe('EvolutionDialog', () => {
  it('关闭时不渲染任何内容', () => {
    expect(renderMarkup(<EvolutionDialog />)).toBe('')
  })

  it('打开后显示标题、版本号与「只改规则文本」说明', () => {
    evolutionStore.hydrate([proposal()])
    evolutionStore.open()

    const html = renderMarkup(<EvolutionDialog />)
    expect(html).toContain('团队进化提案')
    expect(html).toContain('v3')
    expect(html).toContain('只改规则文本，不改代码')
    expect(html).toContain('应用')
    expect(html).toContain('先忽略')
    expect(html).toContain('恢复原样')
  })

  it('双列 Diff：左列删除行红、右列新增行绿、上下文灰', () => {
    evolutionStore.hydrate([proposal()])
    evolutionStore.open()

    const html = renderMarkup(<EvolutionDialog />)
    expect(html).toContain('当前')
    expect(html).toContain('提案后')
    // 删除行只在左列
    expect(html).toMatch(/evo-diff__cell is-del[^>]*>[\s\S]*?（旧）提交前请确保测试通过/)
    // 新增行只在右列
    expect(html).toMatch(/evo-diff__cell is-add[^>]*>[\s\S]*?修改文件后必须先跑 test 再交卷/)
    // 上下文行两侧都是灰色
    expect(html).toMatch(/evo-diff__cell is-ctx/)
    expect(html).toContain('## 提交前检查')
    expect(html).toContain(`基线校验 ${shortSha(proposal().base_sha256)}`)
  })

  it('409 冲突：黄色条 + 「刷新 Diff」按钮', async () => {
    evolutionStore.hydrate([proposal()])
    evolutionStore.open()
    apiMock.mockRejectedValueOnce(
      new ApiError(409, 'BASE_SHA_MISMATCH', '目标文件已被修改', '/evolution', '', {
        expected_sha256: 'aaa',
        current_sha256: 'bbb',
      })
    )
    await evolutionStore.apply()

    const html = renderMarkup(<EvolutionDialog />)
    expect(html).toContain('evo-alert--conflict')
    expect(html).toContain('文件已被别处修改，请刷新后重试')
    expect(html).toContain('刷新 Diff')
    expect(html).toContain('data-testid="evolution-refresh"')
  })

  it('禁止修改代码：红色条并展示 target_path', async () => {
    evolutionStore.hydrate([proposal()])
    evolutionStore.open()
    apiMock.mockRejectedValueOnce(
      new ApiError(400, 'EVOLUTION_TARGET_FORBIDDEN', '禁止修改代码', '/evolution', '', {
        target_path: 'src/App.tsx',
      })
    )
    await evolutionStore.apply()

    const html = renderMarkup(<EvolutionDialog />)
    expect(html).toContain('evo-alert--blocked')
    expect(html).toContain('提案试图修改代码，已被拦截')
    expect(html).toContain('src/App.tsx')
  })

  it('没有 applied 历史时回滚按钮禁用；有历史时可用', () => {
    evolutionStore.hydrate([proposal()])
    evolutionStore.open()
    expect(buttonTag(renderMarkup(<EvolutionDialog />), 'evolution-rollback')).toContain('disabled')

    evolutionStore.hydrate([
      proposal(),
      proposal({ id: 'a1', status: 'applied', applied_at: 1_700_000_100, version: 2 }),
    ])
    expect(buttonTag(renderMarkup(<EvolutionDialog />), 'evolution-rollback')).not.toContain('disabled')
    expect(renderMarkup(<EvolutionDialog />)).toContain('已应用')
  })

  it('应用成功后列表移出，toast 显示「已更新，下次对话生效」', async () => {
    evolutionStore.hydrate([proposal()])
    evolutionStore.open()
    apiMock.mockResolvedValueOnce({ proposal: proposal({ status: 'applied', applied_at: 1_700_000_200 }) })

    await evolutionStore.apply()

    const dialog = renderMarkup(<EvolutionDialog />)
    expect(dialog).toBe('') // 最后一条应用后弹窗自动收起

    const toast = renderMarkup(<EvolutionToast />)
    expect(toast).toContain('已更新，下次对话生效')
  })

  it('空列表给出明确空态，不做假控件', async () => {
    apiMock.mockResolvedValueOnce([])
    evolutionStore.open() // 没有待处理提案时打开会触发一次拉取
    await vi.waitFor(() => expect(getEvolutionState().loading).toBe(false))

    const html = renderMarkup(<EvolutionDialog />)
    expect(html).toContain('没有待处理的提案')
    expect(buttonTag(html, 'evolution-apply')).toContain('disabled')
  })
})
