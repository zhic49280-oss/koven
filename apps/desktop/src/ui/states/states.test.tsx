// @vitest-environment jsdom
/**
 * State layer — the behaviours the design promises, not the pixels:
 *
 * 1. §13: Esc closes a dialog and focus returns to whatever opened it; Tab cycles
 *    inside the dialog instead of escaping to the page behind;
 * 2. §02: a typed-name gate keeps the primary button disabled until the text
 *    matches exactly, and never fires the action while locked;
 * 3. §01: at most 3 toasts, identical events merge with a count, and they expire;
 * 4. §02 delete: the real `DELETE /api/v1/sessions/{id}` is sent exactly once and
 *    the dialog only closes when it succeeds;
 * 5. §03/§04/§05/§06/§07: what has no endpoint in this build is visible but
 *    `data-wired="false"` and disabled — never a fake success.
 */

import { act } from 'react'
import { useState } from 'react'
import type { ReactElement, ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { apiRequest } from '@/api/client'
import { ModalsProvider, useModals } from './ModalsProvider'
import { ToastProvider, useToast } from './Toast'
import Dialog from './Dialog'
import ConfirmDialog from './ConfirmDialog'
import CommandApprovalDialog from './dialogs/CommandApprovalDialog'
import InterruptDialog from './dialogs/InterruptDialog'
import NewMemberDialog from './dialogs/NewMemberDialog'
import BudgetDialog from './dialogs/BudgetDialog'
import RemoveMemberDialog from './dialogs/RemoveMemberDialog'
import MergeGateDialog from './dialogs/MergeGateDialog'
import StatusGlyph from './StatusGlyph'
import type { StatusKind } from './StatusGlyph'

vi.mock('@/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/client')>()
  return {
    ...actual,
    apiRequest: vi.fn(async () => ({ ok: true })),
  }
})

const apiRequestMock = vi.mocked(apiRequest)

let root: Root | null = null
let container: HTMLElement | null = null

function mount(node: ReactNode): void {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  globals.IS_REACT_ACT_ENVIRONMENT = true
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root?.render(<I18nProvider initialLocale="zh-CN">{node}</I18nProvider>)
  })
}

async function flush(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0))
    await Promise.resolve()
  })
}

function q<T extends Element = HTMLElement>(selector: string): T | null {
  return document.querySelector<T>(selector)
}

function click(selector: string): void {
  const element = q(selector)
  if (element === null) {
    throw new Error(`missing ${selector}`)
  }
  act(() => {
    element.click()
  })
}

/** React 19 reads the native value setter, not the DOM property assignment. */
function type(input: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set
  if (setter === undefined) {
    throw new Error('no value setter')
  }
  act(() => {
    setter.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

function keydown(target: Element, key: string, shiftKey = false): void {
  act(() => {
    target.dispatchEvent(new KeyboardEvent('keydown', { key, shiftKey, bubbles: true, cancelable: true }))
  })
}

beforeEach(() => {
  apiRequestMock.mockClear()
})

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  root = null
  container?.remove()
  container = null
  document.body.innerHTML = ''
})

describe('dialog (13 · keyboard & focus)', () => {
  function Harness(): ReactElement {
    const [open, setOpen] = useState(false)
    return (
      <>
        <button id="trigger" type="button" onClick={() => setOpen(true)}>
          打开
        </button>
        <Dialog
          open={open}
          onClose={() => setOpen(false)}
          title="测试弹窗"
          actions={
            <button id="last" type="button" className="btn">
              确定
            </button>
          }
          testId="kv-dialog"
        >
          <input id="first" />
        </Dialog>
      </>
    )
  }

  it('Esc 关闭弹窗，焦点回到触发元素', async () => {
    mount(<Harness />)
    const trigger = q<HTMLButtonElement>('#trigger')
    expect(trigger).not.toBeNull()
    trigger?.focus()
    click('#trigger')
    await flush()

    const dialog = q('[data-testid="kv-dialog"]')
    expect(dialog).not.toBeNull()
    // 焦点落在第一个可操作项上，而不是 ✕。
    expect(document.activeElement?.id).toBe('first')

    keydown(dialog as Element, 'Escape')
    await flush()
    expect(q('[data-testid="kv-dialog"]')).toBeNull()
    expect(document.activeElement?.id).toBe('trigger')
  })

  it('Tab 在弹窗内循环', async () => {
    mount(<Harness />)
    click('#trigger')
    await flush()

    const last = q<HTMLButtonElement>('#last')
    last?.focus()
    keydown(last as Element, 'Tab')
    expect(document.activeElement?.id).toBe('first')

    const first = q<HTMLInputElement>('#first')
    keydown(first as Element, 'Tab', true)
    expect(document.activeElement?.id).toBe('last')
  })
})

describe('confirm (02 · typed gate)', () => {
  it('输入不匹配时主按钮 disabled，匹配后才执行', async () => {
    const onConfirm = vi.fn()
    function Harness(): ReactElement {
      const [open, setOpen] = useState(true)
      return (
        <ConfirmDialog
          open={open}
          onClose={() => setOpen(false)}
          title="删除会话 RUN 03"
          impacts={['78 条轨迹']}
          requireText={{ value: 'RUN 03' }}
          confirmLabel="永久删除"
          onConfirm={onConfirm}
          testId="kv-confirm"
        />
      )
    }
    mount(<Harness />)
    await flush()

    const confirm = q<HTMLButtonElement>('[data-testid="kv-confirm-confirm"]')
    expect(confirm?.disabled).toBe(true)
    expect(confirm?.getAttribute('data-gate')).toBe('locked')

    const input = q<HTMLInputElement>('#kv-confirm-text')
    type(input as HTMLInputElement, 'run 03')
    expect(confirm?.disabled).toBe(true)

    type(input as HTMLInputElement, 'RUN 03')
    expect(confirm?.disabled).toBe(false)
    expect(confirm?.getAttribute('data-gate')).toBe('unlocked')
    expect(onConfirm).not.toHaveBeenCalled()

    click('[data-testid="kv-confirm-confirm"]')
    expect(onConfirm).toHaveBeenCalledTimes(1)
  })
})

describe('toast (01 · queue)', () => {
  function Harness(): ReactElement {
    const toast = useToast()
    return (
      <>
        <button id="a" type="button" onClick={() => toast.success('A')} />
        <button id="b" type="button" onClick={() => toast.success('B')} />
        <button id="c" type="button" onClick={() => toast.success('C')} />
        <button id="d" type="button" onClick={() => toast.success('D')} />
        <button id="dup" type="button" onClick={() => toast.success('A')} />
        <button id="err" type="button" onClick={() => toast.error('失败')} />
      </>
    )
  }

  it('最多三条，超出时丢最旧的一条', async () => {
    mount(
      <ToastProvider>
        <Harness />
      </ToastProvider>
    )
    click('#a')
    click('#b')
    click('#c')
    click('#d')
    await flush()

    const rows = Array.from(document.querySelectorAll('[data-testid="kv-toast"]'))
    expect(rows).toHaveLength(3)
    const text = rows.map((row) => row.textContent ?? '')
    expect(text.some((item) => item.includes('A'))).toBe(false)
    expect(text.some((item) => item.includes('D'))).toBe(true)
  })

  it('连续相同事件合并成一条并计数，错误用 alert', async () => {
    mount(
      <ToastProvider>
        <Harness />
      </ToastProvider>
    )
    click('#a')
    click('#dup')
    click('#dup')
    click('#err')
    await flush()

    const rows = Array.from(document.querySelectorAll('[data-testid="kv-toast"]'))
    expect(rows).toHaveLength(2)
    expect(rows[0].textContent).toContain('×3')
    expect(rows[1].getAttribute('role')).toBe('alert')
  })

  it('6 秒后自动消失', () => {
    vi.useFakeTimers()
    try {
      mount(
        <ToastProvider>
          <Harness />
        </ToastProvider>
      )
      click('#a')
      expect(document.querySelectorAll('[data-testid="kv-toast"]')).toHaveLength(1)
      act(() => {
        vi.advanceTimersByTime(6000)
      })
      expect(document.querySelectorAll('[data-testid="kv-toast"]')).toHaveLength(0)
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('delete session (02 · real request)', () => {
  let deleted: string[] = []

  function Harness(): ReactElement {
    const modals = useModals()
    return (
      <button
        id="open-delete"
        type="button"
        onClick={() => {
          modals.openDeleteSession({
            sessionId: 's1',
            name: 'RUN 03',
            impacts: ['78 条轨迹'],
            onDeleted: (id) => deleted.push(id),
          })
        }}
      >
        删除
      </button>
    )
  }

  beforeEach(() => {
    deleted = []
  })

  it('输入名字后只发一次 DELETE /sessions/s1，成功才关闭', async () => {
    mount(
      <ModalsProvider>
        <Harness />
      </ModalsProvider>
    )
    click('#open-delete')
    await flush()

    type(q<HTMLInputElement>('#kv-confirm-text') as HTMLInputElement, 'RUN 03')
    click('[data-testid="kv-delete-session-confirm"]')
    await flush()

    expect(apiRequestMock).toHaveBeenCalledTimes(1)
    expect(apiRequestMock.mock.calls[0][0]).toMatchObject({ method: 'DELETE', path: '/sessions/s1' })
    expect(deleted).toEqual(['s1'])
    expect(q('[data-testid="kv-delete-session"]')).toBeNull()
    expect(q('[data-testid="kv-toast"]')?.textContent).toContain('会话已删除')
  })
})

describe('unwired surfaces stay honest', () => {
  function wrap(node: ReactElement): ReactElement {
    return <ToastProvider>{node}</ToastProvider>
  }

  it('命令审批没有通道：提交 disabled 且 data-wired=false', () => {
    mount(
      wrap(
        <CommandApprovalDialog
          open
          onClose={() => undefined}
          summary="删除构建产物"
          command="rm -rf build"
          roleLabel="实现"
          requesterName="林深"
          step={4}
        />
      )
    )
    const submit = q<HTMLButtonElement>('[data-testid="kv-command-approval-confirm"]')
    expect(submit?.disabled).toBe(true)
    expect(submit?.getAttribute('data-wired')).toBe('false')
    expect(q('[data-testid="kv-unwired-note"]')).not.toBeNull()
  })

  it('中断只有「停止运行」可执行，后台继续与丢弃都 disabled', () => {
    mount(
      wrap(
        <InterruptDialog open onClose={() => undefined} sessionId="s1" runId="r1" runningCount={3} />
      )
    )
    const background = q<HTMLButtonElement>('[data-stop="background"]')
    const stop = q<HTMLButtonElement>('[data-stop="stop"]')
    const discard = q<HTMLButtonElement>('[data-stop="discard"]')
    expect(background?.disabled).toBe(true)
    expect(discard?.disabled).toBe(true)
    expect(stop?.disabled).toBe(false)
    const submit = q<HTMLButtonElement>('[data-testid="kv-interrupt-run-confirm"]')
    expect(submit?.disabled).toBe(false)
    expect(submit?.getAttribute('data-wired')).toBe('true')
  })

  it('新建成员：RoleId 仍是 7 值枚举，提交 disabled', async () => {
    mount(wrap(<NewMemberDialog open onClose={() => undefined} teamName="支付网关重构" />))
    await flush()
    const submit = q<HTMLButtonElement>('[data-testid="kv-new-member-confirm"]')
    expect(submit?.getAttribute('data-wired')).toBe('false')
    expect(submit?.disabled).toBe(true)
  })

  it('预算：没有账单入口，提交 disabled；数字只来自真实字段', async () => {
    mount(wrap(<BudgetDialog open onClose={() => undefined} usedUsd={0.12} limitUsd={5} />))
    await flush()
    expect(q('[data-testid="kv-budget"]')?.textContent).toContain('2%')
    const apply = q<HTMLButtonElement>('[data-testid="kv-budget-apply"]')
    expect(apply?.disabled).toBe(true)
    expect(apply?.getAttribute('data-wired')).toBe('false')
  })

  it('预算：字段缺失时显示未知，不补 0', async () => {
    mount(wrap(<BudgetDialog open onClose={() => undefined} />))
    await flush()
    const text = q('[data-testid="kv-budget"]')?.textContent ?? ''
    expect(text).toContain('未知')
    expect(text).not.toContain('0%')
  })

  it('移除成员：没有写入口时提交 disabled 且标未接线', () => {
    mount(
      wrap(
        <RemoveMemberDialog
          open
          onClose={() => undefined}
          memberId="m1"
          name="周垣"
          role="安全"
          pendingTasks={[{ id: 't1', title: '依赖审计收尾' }]}
          candidates={[{ id: 'architect', label: '架构师 · 陈序' }]}
        />
      )
    )
    const submit = q<HTMLButtonElement>('[data-testid="kv-remove-member-confirm"]')
    expect(submit?.disabled).toBe(true)
    expect(submit?.getAttribute('data-wired')).toBe('false')
  })

  it('合并门禁：没有 onMerge 时标未接线且不可提交', () => {
    mount(
      wrap(
        <MergeGateDialog
          open
          onClose={() => undefined}
          target="main"
          branch="feature/gateway-auth"
          commitCount={14}
          memberCount={3}
          checks={[{ id: 'typecheck', label: '类型检查', state: 'pass' }]}
        />
      )
    )
    const submit = q<HTMLButtonElement>('[data-testid="kv-merge-gate-confirm"]')
    expect(submit?.disabled).toBe(true)
    expect(submit?.getAttribute('data-wired')).toBe('false')
  })
})

describe('merge gate (06)', () => {
  it('有失败项时必须输入 merge 才解锁', async () => {
    const onMerge = vi.fn()
    function Harness(): ReactElement {
      const [open, setOpen] = useState(true)
      return (
        <MergeGateDialog
          open={open}
          onClose={() => setOpen(false)}
          target="main"
          branch="feature/gateway-auth"
          commitCount={14}
          memberCount={3}
          checks={[
            { id: 'typecheck', label: '类型检查', state: 'pass', meta: '0 error' },
            { id: 'visual', label: '视觉回归', state: 'fail', meta: '2 diff' },
          ]}
          onMerge={onMerge}
        />
      )
    }
    mount(<ToastProvider>{<Harness />}</ToastProvider>)
    await flush()

    const confirm = q<HTMLButtonElement>('[data-testid="kv-merge-gate-confirm"]')
    expect(confirm?.textContent).toBe('强制合并')
    expect(confirm?.disabled).toBe(true)

    type(q<HTMLInputElement>('#kv-confirm-text') as HTMLInputElement, 'merge')
    expect(confirm?.disabled).toBe(false)

    click('[data-testid="kv-merge-gate-confirm"]')
    await flush()
    expect(onMerge).toHaveBeenCalledTimes(1)
  })

  it('全部通过时直接可合并；没有门禁结果时不可提交', async () => {
    mount(
      <ToastProvider>
        <MergeGateDialog
          open
          onClose={() => undefined}
          target="main"
          branch="b"
          commitCount={1}
          memberCount={1}
          checks={[{ id: 'typecheck', label: '类型检查', state: 'pass' }]}
          onMerge={() => undefined}
        />
      </ToastProvider>
    )
    await flush()
    expect(q<HTMLButtonElement>('[data-testid="kv-merge-gate-confirm"]')?.disabled).toBe(false)

    act(() => {
      root?.unmount()
    })
    container?.remove()
    document.body.innerHTML = ''

    mount(
      <ToastProvider>
        <MergeGateDialog
          open
          onClose={() => undefined}
          target="main"
          branch="b"
          commitCount={1}
          memberCount={1}
          checks={[]}
          onMerge={() => undefined}
        />
      </ToastProvider>
    )
    await flush()
    expect(q('[data-testid="kv-merge-no-checks"]')).not.toBeNull()
    expect(q<HTMLButtonElement>('[data-testid="kv-merge-gate-confirm"]')?.disabled).toBe(true)
  })
})

describe('status glyph (7 shapes)', () => {
  it('七种状态各有自己的形状标记', () => {
    const kinds: StatusKind[] = ['pending', 'running', 'waiting', 'review', 'done', 'blocked', 'interrupted']
    mount(
      <div>
        {kinds.map((kind) => (
          <StatusGlyph key={kind} kind={kind} />
        ))}
      </div>
    )
    const glyphs = Array.from(document.querySelectorAll('[data-status]'))
    expect(glyphs).toHaveLength(7)
    const shapes = glyphs.map((glyph) => glyph.innerHTML)
    expect(new Set(shapes).size).toBe(7)
  })
})
