// @vitest-environment jsdom
/**
 * 设置 › 角色与预设 — the design's add-member dialog and the look size strip.
 *
 * The dialog is really rendered (`dialog > form.modal` with head / body / foot),
 * filling it is real local state, and the two commit buttons stay disabled with
 * `data-wired="false"`: there is no endpoint that creates a member, so nothing
 * may report success. The strip renders the same portrait at 24 / 40 / 64.
 */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import type { RoleProfileRecord } from '@/api/settings'
import RolesPage from './roles'

const ROLES: RoleProfileRecord[] = [
  {
    role: 'architect',
    provider_id: '',
    model: '',
    reasoning_effort: 'medium',
    max_concurrent: 1,
    timeout_seconds: 600,
    max_turns: 20,
    skill_budget_chars: 4000,
    tool_overrides: {},
    mcp_server_ids: [],
    custom_instructions: '',
    accent: null,
  },
]

vi.mock('@/api/settings', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/settings')>()
  return {
    ...actual,
    fetchRoles: vi.fn(async () => ROLES),
    fetchProviders: vi.fn(async () => []),
    fetchTeamPresets: vi.fn(async () => []),
    updateRole: vi.fn(async () => undefined),
    applyTeamPreset: vi.fn(async () => undefined),
  }
})

let root: Root | null = null
let container: HTMLDivElement | null = null

async function settle(): Promise<void> {
  await Promise.resolve()
  await Promise.resolve()
  await new Promise((resolve) => setTimeout(resolve, 0))
}

async function mount(): Promise<void> {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root?.render(
      <I18nProvider initialLocale="zh-CN">
        <RolesPage />
      </I18nProvider>
    )
    await settle()
  })
}

async function click(element: Element | null): Promise<void> {
  if (element === null) {
    throw new Error('missing element')
  }
  await act(async () => {
    ;(element as HTMLElement).click()
    await settle()
  })
}

async function type(element: Element | null, text: string): Promise<void> {
  if (element === null) {
    throw new Error('missing input')
  }
  const input = element as HTMLInputElement
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
  await act(async () => {
    setter?.call(input, text)
    input.dispatchEvent(new Event('input', { bubbles: true }))
    await settle()
  })
}

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  root = null
  container?.remove()
  container = null
  document.body.innerHTML = ''
})

describe('settings · roles add dialog + preset strip', () => {
  it('形象第 1 步真渲染 24/40/64 三档尺寸预览', async () => {
    await mount()

    const strip = document.querySelector('.preset-strip')
    expect(strip).not.toBeNull()

    const sizes = Array.from(strip?.querySelectorAll('.sz') ?? [])
    expect(sizes).toHaveLength(3)
    expect(sizes.map((item) => item.textContent?.trim())).toEqual(['24', '40', '64'])

    const frames = sizes.map((item) => item.querySelector('.pt-frame') as HTMLElement | null)
    expect(frames.every((frame) => frame !== null)).toBe(true)
    expect(frames.map((frame) => frame?.style.width)).toEqual(['24px', '40px', '64px'])
    expect(frames.map((frame) => frame?.style.height)).toEqual(['24px', '40px', '64px'])
    // Every preview is the same portrait, not an upscaled bitmap.
    expect(new Set(frames.map((frame) => frame?.getAttribute('data-role'))).size).toBe(1)

    expect(strip?.querySelector('.note')?.textContent).toContain('列表 24')
  })

  it('添加成员：弹窗按设计稿结构渲染，可填写，提交按钮不伪造成功', async () => {
    await mount()

    expect(document.querySelector('#addDialog')).toBeNull()
    await click(document.querySelector('.member-add button'))

    const dialog = document.querySelector('#addDialog')
    expect(dialog).not.toBeNull()

    const form = dialog?.querySelector('form.modal')
    expect(form).not.toBeNull()
    expect(form?.querySelector('.modal-head h2')?.textContent).toBe('新建团队成员')
    expect(form?.querySelector('.modal-body')).not.toBeNull()
    expect(form?.querySelector('.modal-foot')).not.toBeNull()
    // 8 forms, the last one neutral, exactly like the design.
    expect(form?.querySelectorAll('.modal-body .preset')).toHaveLength(8)
    expect(form?.querySelectorAll('.modal-body .swatch-btn')).toHaveLength(5)
    expect(form?.querySelectorAll('.modal-body input.field')).toHaveLength(2)

    // Filling is real state: the name and the duty land in the inputs.
    await type(document.querySelector('#addName'), '性能工程师')
    await type(document.querySelector('#addDuty'), '盯住每一处耗时回归')
    expect((document.querySelector('#addName') as HTMLInputElement).value).toBe('性能工程师')
    expect((document.querySelector('#addDuty') as HTMLInputElement).value).toBe('盯住每一处耗时回归')

    // The capability chips toggle locally.
    const caps = Array.from(document.querySelectorAll('#addCaps button'))
    expect(caps).toHaveLength(4)
    expect(caps[2]?.getAttribute('aria-pressed')).toBe('false')
    await click(caps[2] ?? null)
    expect(caps[2]?.getAttribute('aria-pressed')).toBe('true')

    // No endpoint creates a member: both commits are disabled and marked unwired.
    const foot = Array.from(form?.querySelectorAll('.modal-foot button') ?? [])
    expect(foot.map((button) => button.textContent)).toEqual(['取消', '先存草稿', '加入团队'])
    const draft = foot[1] as HTMLButtonElement
    const submit = foot[2] as HTMLButtonElement
    expect(draft.disabled).toBe(true)
    expect(submit.disabled).toBe(true)
    expect(draft.getAttribute('data-wired')).toBe('false')
    expect(submit.getAttribute('data-wired')).toBe('false')
    expect(submit.getAttribute('title')).toContain('还不能保存新成员')

    // The member list never grows on its own.
    await click(submit)
    expect(document.querySelectorAll('[data-member]')).toHaveLength(7)

    // ✕ closes it; the trigger can reopen it.
    await click(form?.querySelector('.modal-head button') ?? null)
    expect(document.querySelector('#addDialog')).toBeNull()
    await click(document.querySelector('.member-add button'))
    expect(document.querySelector('#addDialog')).not.toBeNull()
  })
})
