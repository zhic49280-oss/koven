/**
 * i18n behaviour: the same component renders different copy under zh-CN / en-US.
 */

import { describe, expect, it } from 'vitest'
import type { JSX } from 'react'
import TitleBar from '@/components/shell/TitleBar'
import FirstRun from '@/components/onboarding/FirstRun'
import { renderMarkup } from '@/test/render'

const noop = (): void => undefined

function titleBar(): JSX.Element {
  return (
    <TitleBar
      mode="normal"
      onModeChange={noop}
      projectName="demo"
      branch={null}
      connectivity="connected"
      sources={[]}
      onOpenSettings={noop}
    />
  )
}

describe('i18n 切换', () => {
  it('标题栏空间与服务状态随语言变化', () => {
    const zh = renderMarkup(titleBar(), 'zh-CN')
    const en = renderMarkup(titleBar(), 'en-US')
    expect(zh).toContain('日常')
    expect(zh).toContain('文件夹')
    expect(zh).toContain('还没有接入模型来源')
    expect(en).toContain('Daily')
    expect(en).toContain('Folder')
    expect(en).toContain('No model sources connected yet')
    expect(zh).not.toContain('Daily')
    expect(en).not.toContain('日常')
  })

  it('首启引导文案随语言变化', () => {
    const zh = renderMarkup(
      <FirstRun
        open
        providerCount={0}
        mode="normal"
        onModeChange={noop}
        onOpenModels={noop}
        onClose={noop}
      />,
      'zh-CN'
    )
    const en = renderMarkup(
      <FirstRun
        open
        providerCount={0}
        mode="normal"
        onModeChange={noop}
        onOpenModels={noop}
        onClose={noop}
      />,
      'en-US'
    )
    expect(zh).toContain('开始使用 Koven')
    expect(zh).toContain('工作方式')
    expect(en).toContain('Get started with Koven')
    expect(en).toContain('How you work')
    expect(en).not.toContain('开始使用 Koven')
  })
})
