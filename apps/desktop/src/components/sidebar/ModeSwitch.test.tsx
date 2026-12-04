/**
 * 左栏顶部「普通 / 开发」两段切换（SSR）：默认普通、选中态与说明文案。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import ModeSwitch from './ModeSwitch'

function render(mode: 'normal' | 'dev'): string {
  return renderMarkup(<ModeSwitch mode={mode} onChange={() => undefined} />)
}

describe('ModeSwitch', () => {
  it('默认普通：普通按钮 aria-pressed=true，开发为 false', () => {
    const html = render('normal')
    expect(html).toContain('data-testid="mode-switch"')
    expect(html).toContain('data-mode="normal"')
    expect(html).toContain('aria-pressed="true" data-testid="mode-option-normal"')
    expect(html).toContain('aria-pressed="false" data-testid="mode-option-dev"')
    expect(html).toContain('普通')
    expect(html).toContain('开发')
    expect(html).toContain('默认工作区里直接对话，不用选文件夹。')
  })

  it('开发模式选中开发，并显示选文件夹说明', () => {
    const html = render('dev')
    expect(html).toContain('data-mode="dev"')
    expect(html).toContain('aria-pressed="true" data-testid="mode-option-dev"')
    expect(html).toContain('aria-pressed="false" data-testid="mode-option-normal"')
    expect(html).toContain('选择文件夹，交给团队协作。')
  })
})
