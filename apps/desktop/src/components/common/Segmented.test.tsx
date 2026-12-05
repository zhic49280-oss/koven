// @vitest-environment jsdom
/**
 * Segmented keyboard contract: arrows cycle, Home/End jump, aria-selected and
 * roving tabindex follow the selection (koven-states.html §13).
 */

import { useState } from 'react'
import type { JSX } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { Segmented } from './Segmented'
import { keyDown, mount } from './testHarness'
import type { Mounted } from './testHarness'

let view: Mounted | null = null

afterEach(() => {
  view?.unmount()
  view = null
})

type View = 'mainline' | 'board' | 'timeline'

const OPTIONS = [
  { value: 'mainline', label: 'Mainline' },
  { value: 'board', label: 'Board' },
  { value: 'timeline', label: 'Timeline' },
] as const

function Host(): JSX.Element {
  const [value, setValue] = useState<View>('mainline')
  return (
    <Segmented<View>
      ariaLabel="Workspace view"
      value={value}
      onChange={setValue}
      options={OPTIONS}
    />
  )
}

function tabs(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[role="tab"]'))
}

function selectedLabel(): string {
  const active = document.querySelector('[role="tab"][aria-selected="true"]')
  return (active?.textContent ?? '').trim()
}

describe('Segmented', () => {
  it('marks the current item with aria-selected and a single tab stop', () => {
    view = mount(<Host />)
    const items = tabs()
    expect(items).toHaveLength(3)
    expect(selectedLabel()).toBe('Mainline')
    expect(items.map((item) => item.getAttribute('tabindex'))).toEqual(['0', '-1', '-1'])
    expect(document.querySelector('[role="tablist"]')?.getAttribute('aria-label')).toBe('Workspace view')
  })

  it('moves the selection and focus with ArrowRight, wrapping at the end', () => {
    view = mount(<Host />)
    const items = tabs()
    items[0].focus()

    keyDown(items[0], 'ArrowRight')
    expect(selectedLabel()).toBe('Board')
    expect(document.activeElement).toBe(tabs()[1])

    keyDown(tabs()[1], 'End')
    expect(selectedLabel()).toBe('Timeline')
    expect(document.activeElement).toBe(tabs()[2])

    keyDown(tabs()[2], 'ArrowRight')
    expect(selectedLabel()).toBe('Mainline')
    expect(document.activeElement).toBe(tabs()[0])
  })

  it('moves backwards with ArrowLeft and jumps home with Home', () => {
    view = mount(<Host />)
    const items = tabs()
    items[2].focus()

    keyDown(items[2], 'ArrowLeft')
    expect(selectedLabel()).toBe('Board')

    keyDown(tabs()[1], 'Home')
    expect(selectedLabel()).toBe('Mainline')
    expect(document.activeElement).toBe(tabs()[0])
  })
})
