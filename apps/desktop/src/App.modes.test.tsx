/**
 * App 壳层的两套模式分区（计划 P1/P2）：
 * - 普通模式：不渲染右栏 TeamPanel，左栏没有项目列表；
 * - 开发模式：渲染 TeamPanel，左栏是项目列表。
 *
 * SSR 渲染不会执行 effect；工作模式来自 `readWorkMode()` 的初始值，
 * 所以这里用最小 `window` 桩把 localStorage 偏好喂进去。
 */

import { afterEach, describe, expect, it, vi } from 'vitest'
import { renderMarkup } from '@/test/render'
import App from './App'

function stubWindow(workMode: 'normal' | 'dev' | null): void {
  vi.stubGlobal('window', {
    location: { search: '' },
    localStorage: {
      getItem: () => workMode,
      setItem: () => undefined,
    },
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('App 工作模式分区', () => {
  it('普通模式不渲染团队面板，也不渲染项目列表', () => {
    stubWindow('normal')
    const html = renderMarkup(<App />)
    expect(html).not.toContain('ds-team-panel')
    expect(html).not.toContain('data-testid="project-switcher"')
    expect(html).not.toContain('data-testid="project-row"')
  })

  it('开发模式渲染团队面板与项目列表', () => {
    stubWindow('dev')
    const html = renderMarkup(<App />)
    expect(html).toContain('ds-team-panel')
    expect(html).toContain('data-testid="project-switcher"')
  })
})
