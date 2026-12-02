/**
 * i18n 行为测试：同一组件在 zh-CN / en-US 下输出不同文案（TitleBar + 空态）。
 */

import { describe, expect, it } from 'vitest'
import TitleBar from '@/components/shell/TitleBar'
import EmptyOnboarding from './EmptyOnboarding'
import { renderMarkup } from '@/test/render'

const noop = (): void => undefined

describe('i18n 切换', () => {
  it('标题栏连接状态随语言变化', () => {
    const zh = renderMarkup(
      <TitleBar projectName="demo" branch={null} sessionTitle="新对话" connectivity="connected" />,
      'zh-CN'
    )
    const en = renderMarkup(
      <TitleBar projectName="demo" branch={null} sessionTitle="New chat" connectivity="connected" />,
      'en-US'
    )
    expect(zh).toContain('已连接')
    expect(zh).toContain('文件夹')
    expect(en).toContain('Connected')
    expect(en).toContain('Folder')
    expect(zh).not.toContain('Connected')
    expect(en).not.toContain('已连接')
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
