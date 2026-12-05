// @vitest-environment jsdom
/**
 * ConfirmDialog: the type-to-confirm gate, the impact list, and the rule that
 * a destructive dialog only closes on Esc (koven-states.html §02).
 */

import { afterEach, describe, expect, it, vi } from 'vitest'
import { ConfirmDialog, isConfirmUnlocked } from './ConfirmDialog'
import { buttonByText, click, keyDown, mount, mouseDown, typeInto } from './testHarness'
import type { Mounted } from './testHarness'

let view: Mounted | null = null

afterEach(() => {
  view?.unmount()
  view = null
})

function confirmButton(): HTMLButtonElement | null {
  return buttonByText(document.body, 'Delete run')
}

describe('isConfirmUnlocked', () => {
  it('requires the exact text, ignoring surrounding whitespace', () => {
    expect(isConfirmUnlocked('', 'delete-run')).toBe(false)
    expect(isConfirmUnlocked('delete', 'delete-run')).toBe(false)
    expect(isConfirmUnlocked('  delete-run  ', 'delete-run')).toBe(true)
    expect(isConfirmUnlocked('', undefined)).toBe(true)
  })
})

describe('ConfirmDialog', () => {
  it('keeps the confirm button disabled until the required text is typed', () => {
    const onConfirm = vi.fn()
    view = mount(
      <ConfirmDialog
        open
        title="Delete run"
        description="This run cannot be recovered."
        impact={['Session transcript', 'Task board cards']}
        confirmLabel="Delete run"
        requireText="delete-run"
        onConfirm={onConfirm}
        onClose={vi.fn()}
      />
    )

    expect(confirmButton()?.disabled).toBe(true)

    typeInto(document.querySelector('input.kv-input'), 'delete-ru')
    expect(confirmButton()?.disabled).toBe(true)

    typeInto(document.querySelector('input.kv-input'), 'delete-run')
    expect(confirmButton()?.disabled).toBe(false)

    click(confirmButton())
    expect(onConfirm).toHaveBeenCalledTimes(1)
  })

  it('renders the impact list before the decision', () => {
    view = mount(
      <ConfirmDialog
        open
        title="Delete run"
        impact={['Session transcript', 'Task board cards']}
        confirmLabel="Delete run"
        requireText="delete-run"
        onConfirm={vi.fn()}
        onClose={vi.fn()}
      />
    )
    const impact = document.querySelector('.kv-confirm__impact')
    expect(impact?.textContent).toContain('Session transcript')
    expect(impact?.textContent).toContain('Task board cards')
    expect(document.querySelectorAll('.kv-confirm__impact-list li')).toHaveLength(2)
  })

  it('is unlocked immediately when no text gate is configured', () => {
    const onConfirm = vi.fn()
    view = mount(
      <ConfirmDialog
        open
        title="Merge branch"
        confirmLabel="Delete run"
        onConfirm={onConfirm}
        onClose={vi.fn()}
      />
    )
    expect(confirmButton()?.disabled).toBe(false)
    click(confirmButton())
    expect(onConfirm).toHaveBeenCalledTimes(1)
  })

  it('closes on Esc but not on a backdrop click', () => {
    const onClose = vi.fn()
    view = mount(
      <ConfirmDialog
        open
        title="Delete run"
        confirmLabel="Delete run"
        requireText="delete-run"
        onConfirm={vi.fn()}
        onClose={onClose}
      />
    )
    const overlay = document.querySelector('[data-testid="dialog-overlay"]') as HTMLElement
    mouseDown(overlay)
    expect(onClose).not.toHaveBeenCalled()

    keyDown(document, 'Escape')
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})
