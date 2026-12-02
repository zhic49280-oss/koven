/**
 * 标题栏进化入口测试（P4-08）。
 *
 * 左栏配置入口被另一张卡占用，红点改为标题栏「齿轮旁」的状态入口：
 * 有提案时才出现，`aria-label` 必须带真实数量；点击打开同一张弹窗。
 */

import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { EvolutionProposal } from '@/types/swarm'
import { renderMarkup } from '@/test/render'
import { evolutionStore } from '@/stores/evolutionStore'
import TitleBar from './TitleBar'

function proposal(id: string): EvolutionProposal {
  return {
    id,
    version: 1,
    status: 'pending',
    title: '补全验收命令',
    summary: '',
    target_path: 'role_skills/backend/tdd.md',
    base_sha256: 'a'.repeat(64),
    unified_diff: '@@ -1,1 +1,1 @@\n-旧\n+新',
    risk_note: '',
    source_signal_ids: [],
    created_at: 1_000,
    applied_at: null,
    rolled_back_at: null,
  }
}

function renderTitleBar(locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderMarkup(
    <TitleBar projectName="dev-swarm-desktop" branch="feat/ui" sessionTitle="两级 Merge Queue" connectivity="connected" />,
    locale
  )
}

beforeEach(() => {
  evolutionStore.reset()
})

afterEach(() => {
  evolutionStore.reset()
})

describe('TitleBar 进化提案入口', () => {
  it('没有待处理提案时不显示红点', () => {
    const html = renderTitleBar()
    expect(html).not.toContain('data-testid="evolution-badge"')
  })

  it('只剩已应用历史时保留「更新历史」入口，但不显示红点/计数', () => {
    evolutionStore.hydrate([{ ...proposal('done'), status: 'applied', applied_at: 2_000 }])

    const html = renderTitleBar()
    expect(html).toContain('data-testid="evolution-badge"')
    expect(html).toContain('ds-tb-evo--history')
    expect(html).toContain('aria-label="更新历史"')
    expect(html).not.toContain('ds-tb-evo__dot')
  })

  it('有待处理提案时显示计数红点，aria-label 含数量', () => {
    evolutionStore.hydrate([proposal('a'), proposal('b')])
    const html = renderTitleBar()

    expect(html).toContain('data-testid="evolution-badge"')
    expect(html).toContain('ds-tb-evo__dot')
    expect(html).toContain('ds-tb-evo__count')
    expect(html).toContain('aria-label="团队进化提案，2 条待处理"')
    expect(html).toMatch(/ds-tb-evo__count[^>]*>2</)
  })

  it('英文界面红点说明同步切换', () => {
    evolutionStore.hydrate([proposal('a')])
    const html = renderTitleBar('en-US')
    expect(html).toContain('aria-label="Team evolution proposals, 1 pending"')
  })

  it('打开状态把弹窗挂到标题栏同层，标题可见', () => {
    evolutionStore.hydrate([proposal('a')])
    evolutionStore.open()
    const html = renderTitleBar()
    expect(html).toContain('data-testid="evolution-dialog"')
    expect(html).toContain('团队进化提案')
  })
})
