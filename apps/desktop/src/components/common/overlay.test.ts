/**
 * Pure overlay maths: popover placement (flip + clamp) and Tab wrapping.
 * Runs in the default node environment — no DOM needed.
 */

import { describe, expect, it } from 'vitest'
import { computePopoverPosition, tabTarget } from './overlay'

const rect = (top: number, left: number, width = 0, height = 0) => ({
  top,
  left,
  right: left + width,
  bottom: top + height,
  width,
  height,
})

const VIEWPORT = { width: 1024, height: 768 }
const SIZE = { width: 240, height: 180 }

describe('computePopoverPosition', () => {
  it('sits below the anchor with the configured offset', () => {
    const position = computePopoverPosition(rect(100, 120, 40, 24), VIEWPORT, SIZE)
    expect(position).toEqual({ top: 132, left: 120, side: 'bottom', align: 'start' })
  })

  it('flips above the anchor when there is no room below', () => {
    const position = computePopoverPosition(rect(700, 120, 40, 24), VIEWPORT, SIZE)
    expect(position.side).toBe('top')
    expect(position.top).toBe(512)
  })

  it('clamps to the viewport on both axes', () => {
    const nearRight = computePopoverPosition(rect(100, 1000, 10, 20), VIEWPORT, SIZE)
    expect(nearRight.left).toBe(VIEWPORT.width - SIZE.width - 8)

    const nearLeft = computePopoverPosition(rect(100, 2, 10, 20), VIEWPORT, SIZE, { align: 'end' })
    expect(nearLeft.left).toBe(8)
  })

  it('aligns the right edge of the panel to the anchor when align=end', () => {
    const position = computePopoverPosition(rect(100, 400, 60, 20), VIEWPORT, SIZE, { align: 'end' })
    expect(position.left).toBe(460 - SIZE.width)
  })
})

describe('tabTarget', () => {
  it('wraps in both directions', () => {
    expect(tabTarget(0, 3, true)).toBe(2)
    expect(tabTarget(2, 3, false)).toBe(0)
    expect(tabTarget(1, 3, false)).toBe(2)
    expect(tabTarget(1, 3, true)).toBe(0)
    expect(tabTarget(0, 0, false)).toBe(-1)
  })
})
