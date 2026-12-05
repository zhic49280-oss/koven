/**
 * i18n 行为测试：同一组件在 zh-CN / en-US 下输出不同文案（TitleBar + 空态）。
 */

import { describe, expect, it } from 'vitest'
import type { JSX } from 'react'
import TitleBar from '@/components/shell/TitleBar'
import EmptyOnboarding from './EmptyOnboarding'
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

  it('空态引导两步文案随语言变化', () => {
    const zh = renderMarkup(
      <EmptyOnboarding
        projectCount={0}
        providerCount={0}
        addingProject={false}
        onAddProject={noop}
        onOpenSettings={noop}
      />,
      'zh-CN'
    )
    const en = renderMarkup(
      <EmptyOnboarding
        projectCount={0}
        providerCount={0}
        addingProject={false}
        onAddProject={noop}
        onOpenSettings={noop}
      />,
      'en-US'
    )
    expect(zh).toContain('添加你正在写的代码文件夹')
    expect(zh).toContain('连接一个模型服务')
    expect(en).toContain('Add the code folder you are working on')
    expect(en).toContain('Connect a model service')
    expect(en).not.toContain('添加你正在写的代码文件夹')
  })
})
