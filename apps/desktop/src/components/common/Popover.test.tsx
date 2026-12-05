// @vitest-environment jsdom
/**
 * Popover: outside click / Esc close, focus hand-back, and anchor geometry
 * (koven-states.html §08 / §15).
 */

import { useRef, useState } from 'react'
import type { JSX } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Popover } from './Popover'
import { click, keyDown, mount, mouseDown } from './testHarness'
import type { Mounted } from './testHarness'

let view: Mounted | null = null

afterEach(() => {
  view?.unmount()
  view = null
})

function Host({ onClose, autoFocus = false }: { onClose: () => void; autoFocus?: boolean }): JSX.Element {
  const [open, setOpen] = useState(false)
  const anchorRef = useRef<HTMLButtonElement>(null)
  return (
    <>
      <button ref={anchorRef} type="button" onClick={() => setOpen(true)}>
        source
      </button>
      <Popover
        open={open}
        anchorEl={anchorRef.current}
        autoFocus={autoFocus}
        ariaLabel="Source"
        onClose={() => {
          setOpen(false)
          onClose()
        }}
      >
        <button type="button">Inside</button>
      </Popover>
    </>
  )
}

function popover(): HTMLElement | null {
  return document.querySelector('.kv-popover')
}

describe('Popover', () => {
  it('closes on an outside mousedown but not on an inside click', () => {
    const onClose = vi.fn()
    view = mount(<Host onClose={onClose} />)
    const trigger = view.container.querySelector('button') as HTMLButtonElement
    click(trigger)

    const panel = popover()
    expect(panel).not.toBeNull()
    expect(panel?.getAttribute('role')).toBe('dialog')
    expect(panel?.getAttribute('aria-label')).toBe('Source')

    mouseDown(panel as HTMLElement)
    expect(onClose).not.toHaveBeenCalled()

    mouseDown(document.body)
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(popover()).toBeNull()
  })

  it('closes on Esc and returns focus to the trigger', () => {
    const onClose = vi.fn()
    view = mount(<Host onClose={onClose} autoFocus />)
    const trigger = view.container.querySelector('button') as HTMLButtonElement
    trigger.focus()
    click(trigger)

    const inside = popover()?.querySelector('button') as HTMLButtonElement
    expect(document.activeElement).toBe(inside)

    keyDown(document, 'Escape')

    expect(onClose).toHaveBeenCalledTimes(1)
    expect(popover()).toBeNull()
    expect(document.activeElement).toBe(trigger)
  })

  it('positions a caret-anchored panel below the point', () => {
    view = mount(
      <Popover open anchor={{ x: 40, y: 60 }} width={200} onClose={vi.fn()} ariaLabel="At caret">
        <span>menu</span>
      </Popover>
    )
    const panel = popover() as HTMLElement
    expect(panel.style.visibility).toBe('visible')
    expect(panel.style.left).toBe('40px')
    expect(panel.style.top).toBe('68px')
  })
})
