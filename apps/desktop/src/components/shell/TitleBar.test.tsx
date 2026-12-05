/**
 * Title bar (UI redesign W3) — SSR markup assertions.
 *
 * What must hold regardless of styling: the bar is the shared 52px height, the
 * two spaces are tabs with `aria-selected`, the crumbs show the real branch
 * (with the dirty `*`), the run chip carries the snapshot phase, the sources
 * trigger names the real count, and the native-controls reserve is exactly
 * `WINDOW_CONTROLS_RESERVED_PX` wide. There is no updater endpoint, so no update
 * badge may exist.
 */

import { describe, expect, it } from 'vitest'
import { TITLEBAR_HEIGHT, WINDOW_CONTROLS_RESERVED_PX } from '../../../shared/titlebar'
import { renderMarkup } from '@/test/render'
import TitleBar from './TitleBar'
import type { TitleBarProps } from './TitleBar'

const noop = (): void => undefined

function render(
  overrides: Partial<TitleBarProps> = {},
  locale: 'zh-CN' | 'en-US' = 'zh-CN'
): string {
  const props: TitleBarProps = {
    mode: 'normal',
    onModeChange: noop,
    projectName: 'koven-agent',
    branch: 'main',
    connectivity: 'connected',
    sources: [
      { id: 'anthropic', name: 'Anthropic', hasKey: true },
      { id: 'deepseek', name: 'DeepSeek', hasKey: false },
    ],
    onOpenSettings: noop,
    ...overrides,
  }
  return renderMarkup(<TitleBar {...props} />, locale)
}

describe('TitleBar 结构与真实数据', () => {
  it('高度与窗口按钮留白来自 shared/titlebar', () => {
    expect(TITLEBAR_HEIGHT).toBe(52)
    const html = render()
    expect(html).toContain('height:52px')
    expect(html).toContain(`width:${WINDOW_CONTROLS_RESERVED_PX}px`)
    expect(html).toContain('kv-titlebar__reserved')
  })

  it('两个空间是 aria-selected 的 tab，选中态跟随 mode', () => {
    const solo = render({ mode: 'normal' })
    expect(solo).toContain('role="tablist"')
    expect(solo).toMatch(/data-space="solo"[^>]*aria-selected="true"/)
    expect(solo).toMatch(/data-space="studio"[^>]*aria-selected="false"/)

    const studio = render({ mode: 'dev' })
    expect(studio).toMatch(/data-space="studio"[^>]*aria-selected="true"/)
    expect(studio).toMatch(/data-space="solo"[^>]*aria-selected="false"/)
  })

  it('分支 crumb 用真实分支名，脏工作区带星号', () => {
    expect(render({ branch: 'feat/ui', dirty: false })).toContain('feat/ui')
    const dirty = render({ branch: 'feat/ui', dirty: true })
    expect(dirty).toContain('feat/ui*')
    expect(dirty).toContain('data-dirty="true"')
  })

  it('非 git 项目显示文件夹角标，不编造分支', () => {
    const html = render({ branch: null, projectName: 'koven-agent' })
    expect(html).toContain('文件夹')
    expect(html).not.toContain('kv-titlebar__branch')
  })

  it('还没有项目时不画「文件夹」角标（避免「还没有项目 · 文件夹」）', () => {
    const html = render({ branch: null, projectName: '' })
    expect(html).toContain('还没有项目')
    expect(html).not.toContain('kv-titlebar__folder')
    expect(html).not.toContain('文件夹')
  })

  it('运行 chip 用快照里的 phase 与 run id；空闲时不编造', () => {
    const live = render({ runPhase: 'verifying', runId: 'run-0123456789' })
    expect(live).toContain('验收中')
    expect(live).toContain('run-01')
    expect(live).toContain('data-live="true"')

    const idle = render()
    expect(idle).toContain('空闲')
    expect(idle).toContain('data-live="false"')
  })

  it('未连接时 chip 说连接状态，而不是假装有运行', () => {
    const html = render({ connectivity: 'offline', runPhase: 'running', runId: 'run-1' })
    expect(html).toContain('未连接')
  })

  it('来源入口写真实条数，未读取时写「未知」', () => {
    expect(render()).toContain('已连接 2 个模型来源')
    expect(render({ sources: [] })).toContain('还没有接入模型来源')
    expect(render({ sources: null })).toContain('未知')
  })

  it('没有更新入口：不画角标、不提新版本', () => {
    const html = render()
    expect(html).not.toContain('update')
    expect(html).not.toContain('0.3.0')
  })

  it('英文界面同步', () => {
    const html = render({ runPhase: 'running', runId: 'run-abc' }, 'en-US')
    expect(html).toContain('Studio')
    expect(html).toContain('Running')
  })
})
