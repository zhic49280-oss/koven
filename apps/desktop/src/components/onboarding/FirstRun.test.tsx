// @vitest-environment jsdom
/**
 * First-run guide (W3): three steps, a real work-mode write on step 1, skip, and
 * the local "done" flag. No network, no fake buttons.
 */

import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ComponentProps } from 'react'
import { buttonByText, click, mount } from '@/components/common/testHarness'
import type { Mounted } from '@/components/common/testHarness'
import FirstRun, {
  FIRST_RUN_DONE_KEY,
  readFirstRunDone,
  writeFirstRunDone,
} from './FirstRun'
import type { FirstRunStorage } from './FirstRun'

let view: Mounted | null = null

afterEach(() => {
  view?.unmount()
  view = null
  window.localStorage.clear()
})

function render(overrides: Partial<ComponentProps<typeof FirstRun>> = {}): void {
  view = mount(
    <FirstRun
      open
      providerCount={0}
      mode="normal"
      onModeChange={vi.fn()}
      onOpenModels={vi.fn()}
      onClose={vi.fn()}
      {...overrides}
    />,
    'zh-CN'
  )
}

function memoryStorage(): FirstRunStorage & { data: Record<string, string> } {
  const data: Record<string, string> = {}
  return {
    data,
    getItem: (key: string) => (key in data ? data[key] : null),
    setItem: (key: string, value: string) => {
      data[key] = value
    },
  }
}

describe('FirstRun 三步', () => {
  it('第 1 步选工作方式，直接写 workMode（不用再点应用）', () => {
    const onModeChange = vi.fn()
    render({ onModeChange })

    const studio = document.querySelector('.kv-firstrun__path[data-path="studio"]')
    click(studio)
    expect(onModeChange).toHaveBeenCalledWith('dev')
    expect(studio?.getAttribute('aria-pressed')).toBe('true')
  })

  it('下一步走到模型步，再下一步走团队步，按钮变「完成」', () => {
    render()

    expect(document.querySelector('[data-testid="firstrun-step1"]')).not.toBeNull()
    click(buttonByText(document.body, '下一步'))

    expect(document.querySelector('[data-testid="firstrun-step2"]')).not.toBeNull()
    const open = buttonByText(document.body, '打开模型设置')
    expect(open).not.toBeNull()

    click(buttonByText(document.body, '下一步'))
    expect(document.querySelector('[data-testid="firstrun-step3"]')).not.toBeNull()
    // Team presets have no save endpoint: only "set up later" is offered.
    expect(document.querySelector('.kv-firstrun__path[data-path="later"]')).not.toBeNull()
    expect(buttonByText(document.body, '完成')).not.toBeNull()
  })

  it('团队预设没有可点保存的入口（后端没有写接口就不画按钮）', () => {
    render()
    click(buttonByText(document.body, '下一步'))
    click(buttonByText(document.body, '下一步'))

    const buttons = Array.from(document.querySelectorAll('.kv-firstrun__pane button'))
    expect(buttons).toHaveLength(0)
  })

  it('跳过全部直接关闭，并调用 onClose', () => {
    const onClose = vi.fn()
    render({ onClose })
    click(buttonByText(document.body, '跳过全部'))
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('已配置来源时第 2 步显示真实条数', () => {
    render({ providerCount: 3 })
    click(buttonByText(document.body, '下一步'))
    expect(document.body.textContent).toContain('已接入 3 个来源')
  })
})

describe('FirstRun 完成标记', () => {
  it('读写同一个本地 key，写失败不抛错', () => {
    const storage = memoryStorage()
    expect(readFirstRunDone(storage)).toBe(false)

    writeFirstRunDone(true, storage)
    expect(storage.data[FIRST_RUN_DONE_KEY]).toBe('done')
    expect(readFirstRunDone(storage)).toBe(true)

    const broken: FirstRunStorage = {
      getItem: () => {
        throw new Error('denied')
      },
      setItem: () => {
        throw new Error('denied')
      },
    }
    expect(() => {
      writeFirstRunDone(true, broken)
    }).not.toThrow()
    expect(readFirstRunDone(broken)).toBe(false)
  })
})
