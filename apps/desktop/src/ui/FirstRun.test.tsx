// @vitest-environment jsdom
/**
 * First-run guide — the parts the redesign must keep honest:
 *
 * 1. three steps, real data: step 1 writes the `workMode` preference, step 2 shows
 *    the real provider count and opens settings, step 3 lists `GET /team-presets`;
 * 2. skipping is always possible and never writes a team preset;
 * 3. choosing a preset on step 3 applies it through the real endpoint, and a
 *    failure is reported inline instead of claiming success;
 * 4. the "seen it" flag is local-only and never throws when storage is broken.
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Mock } from 'vitest'
import { I18nProvider } from '@/i18n'
import FirstRun, {
  FIRST_RUN_DONE_KEY,
  readFirstRunDone,
  writeFirstRunDone,
} from './FirstRun'
import { applyTeamPreset, fetchTeamPresets } from '@/ui/settingsApi'
import type { TeamPresetRecord } from '@/ui/settingsApi'

vi.mock('@/ui/settingsApi', () => ({
  fetchTeamPresets: vi.fn(),
  applyTeamPreset: vi.fn(),
}))

const fetchPresetsMock = vi.mocked(fetchTeamPresets)
const applyPresetMock = vi.mocked(applyTeamPreset)

const PRESETS: TeamPresetRecord[] = [
  { id: 'balanced', name: '全栈标准均衡队', description: '默认编制，前后端并行。', builtin: true },
  { id: 'flagship', name: '旗舰高精度审校队', description: '高精度模型，验收更严。', builtin: true },
]

let root: Root | null = null
let container: HTMLDivElement | null = null

interface Harness {
  onModeChange: Mock<(mode: 'normal' | 'dev') => void>
  onOpenModels: Mock<() => void>
  onClose: Mock<() => void>
}

function mount(options: { providerCount?: number; mode?: 'normal' | 'dev' } = {}): Harness {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  const harness: Harness = {
    onModeChange: vi.fn<(mode: 'normal' | 'dev') => void>(),
    onOpenModels: vi.fn<() => void>(),
    onClose: vi.fn<() => void>(),
  }
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <FirstRun
          open
          providerCount={options.providerCount ?? 0}
          mode={options.mode ?? 'normal'}
          onModeChange={harness.onModeChange}
          onOpenModels={harness.onOpenModels}
          onClose={harness.onClose}
        />
      </I18nProvider>
    )
  })
  return harness
}

async function flush(): Promise<void> {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

function click(selector: string): void {
  const element = document.querySelector(selector)
  if (element === null) {
    throw new Error(`missing ${selector}`)
  }
  act(() => {
    ;(element as HTMLElement).click()
  })
}

function pane(step: number): HTMLElement {
  const element = document.querySelector<HTMLElement>(`.onb-pane[data-pane="${step}"]`)
  if (element === null) {
    throw new Error(`missing pane ${step}`)
  }
  return element
}

beforeEach(() => {
  window.localStorage.clear()
  fetchPresetsMock.mockReset()
  fetchPresetsMock.mockResolvedValue(PRESETS)
  applyPresetMock.mockReset()
  applyPresetMock.mockResolvedValue(undefined)
})

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  root = null
  container?.remove()
  container = null
  document.body.innerHTML = ''
  window.localStorage.clear()
})

describe('first-run guide', () => {
  it('三步：默认停在第 1 步，下一步/上一步只切换面板', async () => {
    mount()
    await flush()

    expect(pane(1).hidden).toBe(false)
    expect(pane(2).hidden).toBe(true)
    expect(pane(3).hidden).toBe(true)
    expect(
      document.querySelector('[data-testid="firstrun-back"]')?.hasAttribute('disabled')
    ).toBe(true)

    click('[data-testid="firstrun-next"]')
    expect(pane(2).hidden).toBe(false)
    expect(pane(1).hidden).toBe(true)

    click('[data-testid="firstrun-next"]')
    expect(pane(3).hidden).toBe(false)

    click('[data-testid="firstrun-back"]')
    expect(pane(2).hidden).toBe(false)
  })

  it('第 1 步：选择工作室写入 workMode=dev，选择日常写入 normal', async () => {
    const harness = mount()
    await flush()

    click('.pathcard[data-path="studio"]')
    expect(harness.onModeChange).toHaveBeenLastCalledWith('dev')
    expect(
      document.querySelector('.pathcard[data-path="studio"]')?.getAttribute('aria-pressed')
    ).toBe('true')

    click('.pathcard[data-path="solo"]')
    expect(harness.onModeChange).toHaveBeenLastCalledWith('normal')
  })

  it('第 2 步：显示真实来源数量并打开模型设置，不伪造输入框', async () => {
    const harness = mount({ providerCount: 2 })
    await flush()
    click('[data-testid="firstrun-next"]')

    expect(pane(2).textContent).toContain('2')
    // No key input: a key can only be stored from settings.
    expect(pane(2).querySelector('input')).toBeNull()

    click('[data-testid="firstrun-open-models"]')
    expect(harness.onOpenModels).toHaveBeenCalledTimes(1)
  })

  it('第 3 步：列出真实团队预设，完成时按选中项调用应用接口', async () => {
    const harness = mount({ providerCount: 1 })
    await flush()

    click('[data-testid="firstrun-next"]')
    click('[data-testid="firstrun-next"]')
    await flush()

    expect(fetchPresetsMock).toHaveBeenCalledTimes(1)
    expect(document.querySelectorAll('[data-testid="firstrun-presets"] .pathcard')).toHaveLength(3)
    expect(pane(3).textContent).toContain('全栈标准均衡队')

    click('.pathcard[data-team="balanced"]')
    click('[data-testid="firstrun-next"]')
    await flush()

    expect(applyPresetMock).toHaveBeenCalledWith('balanced')
    expect(harness.onClose).toHaveBeenCalledTimes(1)
  })

  it('第 3 步：没有模型来源时预设不可应用，只能稍后自建', async () => {
    const harness = mount({ providerCount: 0 })
    await flush()
    click('[data-testid="firstrun-next"]')
    click('[data-testid="firstrun-next"]')
    await flush()

    const preset = document.querySelector<HTMLButtonElement>('.pathcard[data-team="balanced"]')
    expect(preset?.disabled).toBe(true)
    expect(
      document.querySelector('[data-testid="firstrun-presets-need-models"]')
    ).not.toBeNull()

    click('.pathcard[data-team="later"]')
    click('[data-testid="firstrun-next"]')
    await flush()

    expect(applyPresetMock).not.toHaveBeenCalled()
    expect(harness.onClose).toHaveBeenCalledTimes(1)
  })

  it('第 3 步：应用失败就在弹窗里说明，不关闭也不报成功', async () => {
    applyPresetMock.mockRejectedValueOnce(new Error('provider anthropic is not configured'))
    const harness = mount({ providerCount: 1 })
    await flush()
    click('[data-testid="firstrun-next"]')
    click('[data-testid="firstrun-next"]')
    await flush()

    click('.pathcard[data-team="flagship"]')
    click('[data-testid="firstrun-next"]')
    await flush()

    expect(harness.onClose).not.toHaveBeenCalled()
    const error = document.querySelector('[data-testid="firstrun-preset-error"]')
    expect(error?.textContent).toContain('provider anthropic is not configured')
  })

  it('没有内置预设时只给「稍后自建」并说明原因', async () => {
    fetchPresetsMock.mockRejectedValueOnce(new Error('404'))
    mount({ providerCount: 1 })
    await flush()
    click('[data-testid="firstrun-next"]')
    click('[data-testid="firstrun-next"]')
    await flush()

    expect(document.querySelector('[data-testid="firstrun-presets"]')).toBeNull()
    expect(document.querySelector('[data-testid="firstrun-presets-unavailable"]')).not.toBeNull()
    expect(pane(3).querySelector('.pathcard[data-team="later"]')).not.toBeNull()
  })

  it('跳过：任何一步都能关掉，且不写团队预设', async () => {
    const harness = mount()
    await flush()

    click('[data-testid="firstrun-skip"]')
    expect(harness.onClose).toHaveBeenCalledTimes(1)
    expect(applyPresetMock).not.toHaveBeenCalled()
  })
})

describe('first-run storage flag', () => {
  it('读完/跳过记在本机，读失败按未完成处理', () => {
    expect(readFirstRunDone()).toBe(false)
    writeFirstRunDone()
    expect(window.localStorage.getItem(FIRST_RUN_DONE_KEY)).toBe('done')
    expect(readFirstRunDone()).toBe(true)

    writeFirstRunDone(false)
    expect(readFirstRunDone()).toBe(false)

    const broken = {
      getItem: () => {
        throw new Error('denied')
      },
      setItem: () => {
        throw new Error('denied')
      },
    }
    expect(readFirstRunDone(broken)).toBe(false)
    expect(() => {
      writeFirstRunDone(true, broken)
    }).not.toThrow()
  })
})
