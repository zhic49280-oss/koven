// @vitest-environment jsdom
/**
 * Dialog behaviour: Esc closes, backdrop rules, focus entry, Tab cycle and
 * focus hand-back to the trigger (koven-states.html §01 / §13).
 */

import { useRef, useState } from 'react'
import type { JSX } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Button } from './Button'
import { Dialog } from './Dialog'
import { Popover } from './Popover'
import { buttonByText, click, keyDown, mount, mouseDown } from './testHarness'
import type { Mounted } from './testHarness'

let view: Mounted | null = null

afterEach(() => {
  view?.unmount()
  view = null
})

function Host({ onClose, destructive }: { onClose: () => void; destructive?: boolean }): JSX.Element {
  const [open, setOpen] = useState(false)
  const close = (): void => {
    setOpen(false)
    onClose()
  }
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        open dialog
      </button>
      <Dialog
        open={open}
        title="Delete run"
        description="This run cannot be recovered."
        destructive={destructive}
        onClose={close}
        actions={
          <>
            <Button variant="ghost" onClick={close}>
              Cancel
            </Button>
            <Button variant="danger" onClick={close}>
              Delete
            </Button>
          </>
        }
      >
        <p>Three cards will be removed.</p>
      </Dialog>
    </>
  )
}

function openDialog(props: { onClose: () => void; destructive?: boolean }): {
  trigger: HTMLButtonElement
  panel: HTMLElement
} {
  view = mount(<Host {...props} />)
  const trigger = view.container.querySelector('button') as HTMLButtonElement
  trigger.focus()
  click(trigger)
  const panel = document.querySelector('[role="dialog"]') as HTMLElement
  expect(panel).not.toBeNull()
  return { trigger, panel }
}

describe('Dialog', () => {
  it('is a labelled modal dialog', () => {
    const { panel } = openDialog({ onClose: vi.fn() })
    expect(panel.getAttribute('aria-modal')).toBe('true')
    const labelledBy = panel.getAttribute('aria-labelledby')
    expect(labelledBy).toBeTruthy()
    expect(document.getElementById(labelledBy as string)?.textContent).toBe('Delete run')
    const describedBy = panel.getAttribute('aria-describedby')
    expect(document.getElementById(describedBy as string)?.textContent).toBe(
      'This run cannot be recovered.'
    )
  })

  it('closes on Esc and returns focus to the trigger', () => {
    const onClose = vi.fn()
    const { trigger } = openDialog({ onClose })

    keyDown(document, 'Escape')

    expect(onClose).toHaveBeenCalledTimes(1)
    expect(document.querySelector('[role="dialog"]')).toBeNull()
    expect(document.activeElement).toBe(trigger)
  })

  it('moves focus to the first operable action, not to the close button', () => {
    const { panel } = openDialog({ onClose: vi.fn() })
    const cancel = buttonByText(panel, 'Cancel')
    const closeButton = panel.querySelector('.kv-dialog__close')
    expect(cancel).not.toBeNull()
    expect(document.activeElement).toBe(cancel)
    expect(document.activeElement).not.toBe(closeButton)
  })

  it('closes on a backdrop click', () => {
    const onClose = vi.fn()
    openDialog({ onClose })
    const overlay = document.querySelector('[data-testid="dialog-overlay"]') as HTMLElement
    mouseDown(overlay)
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('destructive dialogs ignore backdrop clicks but still close on Esc', () => {
    const onClose = vi.fn()
    openDialog({ onClose, destructive: true })
    const overlay = document.querySelector('[data-testid="dialog-overlay"]') as HTMLElement

    mouseDown(overlay)
    expect(onClose).not.toHaveBeenCalled()

    keyDown(document, 'Escape')
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('cycles Tab inside the panel in both directions', () => {
    const { panel } = openDialog({ onClose: vi.fn() })
    const closeButton = panel.querySelector('.kv-dialog__close') as HTMLElement
    const cancel = buttonByText(panel, 'Cancel') as HTMLElement
    const remove = buttonByText(panel, 'Delete') as HTMLElement

    remove.focus()
    keyDown(panel, 'Tab')
    expect(document.activeElement).toBe(closeButton)

    keyDown(panel, 'Tab', { shiftKey: true })
    expect(document.activeElement).toBe(remove)

    closeButton.focus()
    keyDown(panel, 'Tab', { shiftKey: true })
    expect(document.activeElement).toBe(remove)

    cancel.focus()
    keyDown(panel, 'Tab', { shiftKey: true })
    expect(document.activeElement).toBe(closeButton)
  })

  it('Esc closes only the topmost layer when a popover sits inside the dialog', () => {
    const onCloseDialog = vi.fn()
    const onClosePopover = vi.fn()

    function Nested(): JSX.Element {
      const [dialogOpen, setDialogOpen] = useState(true)
      const [popoverOpen, setPopoverOpen] = useState(true)
      const anchorRef = useRef<HTMLButtonElement>(null)
      return (
        <Dialog
          open={dialogOpen}
          title="Delete run"
          onClose={() => {
            setDialogOpen(false)
            onCloseDialog()
          }}
          actions={<Button>Cancel</Button>}
        >
          <button ref={anchorRef} type="button">
            source
          </button>
          <Popover
            open={popoverOpen}
            anchorEl={anchorRef.current}
            onClose={() => {
              setPopoverOpen(false)
              onClosePopover()
            }}
          >
            <span>panel</span>
          </Popover>
        </Dialog>
      )
    }

    view = mount(<Nested />)
    expect(document.querySelector('.kv-popover')).not.toBeNull()

    keyDown(document, 'Escape')
    expect(onClosePopover).toHaveBeenCalledTimes(1)
    expect(onCloseDialog).not.toHaveBeenCalled()
    expect(document.querySelector('.kv-popover')).toBeNull()
    expect(document.querySelector('[role="dialog"]')).not.toBeNull()

    keyDown(document, 'Escape')
    expect(onCloseDialog).toHaveBeenCalledTimes(1)
  })
})
