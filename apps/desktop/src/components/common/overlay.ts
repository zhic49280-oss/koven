/**
 * Overlay plumbing shared by Dialog / Sheet / Popover (UI redesign W2).
 *
 * Layering follows docs/ui-redesign/koven-states.html §01: one modal at a time,
 * z 70 (scrim) / 71 (panel) / 80 (toast). Behaviour rules from §13:
 * Esc always equals cancel, Tab cycles inside the panel, closing returns focus
 * to the element that opened it.
 *
 * The pure helpers at the top carry the testable logic; the hooks below only
 * wire them to effects so Dialog / Sheet / Popover stay declarative.
 */

import { useEffect, useRef } from 'react'
import type { RefObject } from 'react'

/** Elements that can receive Tab focus. Kept as one string so tests can reuse it. */
export const FOCUSABLE_SELECTOR = [
  'a[href]',
  'area[href]',
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  'iframe',
  '[contenteditable="true"]',
  '[tabindex]:not([tabindex="-1"])',
].join(',')

/** All focusable descendants in DOM order (hidden ones removed). */
export function focusableWithin(root: HTMLElement | null): HTMLElement[] {
  if (!root) {
    return []
  }
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter((element) => {
    if (element.getAttribute('aria-hidden') === 'true') {
      return false
    }
    if (element.hasAttribute('hidden')) {
      return false
    }
    return element.tabIndex !== -1 || element.tagName === 'IFRAME'
  })
}

/**
 * First focusable element that is not marked `data-autofocus-skip`.
 *
 * The dialog close button carries that attribute: per design §01 the initial
 * focus goes to the first operable action, never to "X".
 */
export function firstFocusable(root: HTMLElement | null): HTMLElement | null {
  const candidates = focusableWithin(root)
  for (const element of candidates) {
    if (!element.closest('[data-autofocus-skip]')) {
      return element
    }
  }
  return null
}

/** Next index when Tab (or Shift+Tab) wraps around a fixed list. */
export function tabTarget(index: number, length: number, backwards: boolean): number {
  if (length <= 0) {
    return -1
  }
  if (backwards) {
    return index <= 0 ? length - 1 : index - 1
  }
  return index >= length - 1 ? 0 : index + 1
}

/**
 * Keep Tab inside `root`.
 *
 * jsdom (and therefore the unit tests) does not move focus on Tab by itself, so
 * we always take over the key and move focus ourselves; that also makes the
 * trap deterministic in real browsers.
 */
export function trapTabKey(
  event: { key: string; shiftKey: boolean; preventDefault: () => void },
  root: HTMLElement | null
): void {
  if (event.key !== 'Tab') {
    return
  }
  const items = focusableWithin(root)
  if (items.length === 0) {
    event.preventDefault()
    return
  }
  const active = typeof document === 'undefined' ? null : (document.activeElement as HTMLElement | null)
  const index = active ? items.indexOf(active) : -1
  const next = index === -1 ? (event.shiftKey ? items.length - 1 : 0) : tabTarget(index, items.length, event.shiftKey)
  event.preventDefault()
  items[next]?.focus()
}

/** Element to hand focus back to when the overlay closes. */
export function captureFocus(): HTMLElement | null {
  if (typeof document === 'undefined') {
    return null
  }
  const active = document.activeElement
  return active instanceof HTMLElement ? active : null
}

/** Restore focus, ignoring detached triggers (e.g. the row was removed). */
export function restoreFocus(element: HTMLElement | null): void {
  if (!element || typeof document === 'undefined') {
    return
  }
  if (!element.isConnected) {
    return
  }
  element.focus()
}

export interface AnchorRect {
  top: number
  left: number
  right: number
  bottom: number
  width: number
  height: number
}

export interface ViewportSize {
  width: number
  height: number
}

export interface PopoverGeometry {
  top: number
  left: number
  side: 'bottom' | 'top'
  align: 'start' | 'end'
}

/**
 * Anchor a floating panel to a rect or a caret point.
 *
 * Flips above the anchor when there is no room below, then clamps inside the
 * viewport with `margin` above/left so a popover near a window edge never gets
 * cut off.
 */
export function computePopoverPosition(
  anchor: AnchorRect,
  viewport: ViewportSize,
  size: { width: number; height: number },
  options: { offset?: number; margin?: number; align?: 'start' | 'end' } = {}
): PopoverGeometry {
  const offset = options.offset ?? 8
  const margin = options.margin ?? 8
  const align = options.align ?? 'start'

  const rawLeft = align === 'end' ? anchor.right - size.width : anchor.left
  const maxLeft = Math.max(margin, viewport.width - size.width - margin)
  const left = Math.min(Math.max(rawLeft, margin), maxLeft)

  const below = anchor.bottom + offset
  const above = anchor.top - offset - size.height
  const fitsBelow = below + size.height <= viewport.height - margin
  const side: 'bottom' | 'top' = !fitsBelow && above >= margin ? 'top' : 'bottom'
  const rawTop = side === 'bottom' ? below : above
  const maxTop = Math.max(margin, viewport.height - size.height - margin)
  const top = Math.min(Math.max(rawTop, margin), maxTop)

  return { top, left, side, align }
}

/**
 * Open-overlay registry so Esc only closes the topmost layer (§13).
 *
 * Dialog / Sheet / Popover all call `useEscape`; without it, Esc inside a
 * popover that sits in a dialog would close both at once.
 *
 * "Topmost" is decided by DOM depth (a nested popover is deeper than the dialog
 * that contains it) and, on ties, by registration order (the most recently
 * opened sibling wins).
 */
interface OverlayEntry {
  id: symbol
  element: () => Element | null
  close: () => void
}

const overlays: OverlayEntry[] = []

function depthOf(element: Element | null): number {
  let depth = 0
  let node: Element | null = element
  while (node) {
    depth += 1
    node = node.parentElement
  }
  return depth
}

export function topmostOverlay(): OverlayEntry | null {
  let best: OverlayEntry | null = null
  let bestDepth = -1
  for (const entry of overlays) {
    const depth = depthOf(entry.element())
    if (depth >= bestDepth) {
      best = entry
      bestDepth = depth
    }
  }
  return best
}

/** Escape closing, shared by every overlay. Uses refs so re-renders do not re-subscribe. */
export function useEscape(
  open: boolean,
  onClose: () => void,
  panelRef?: RefObject<Element | null>
): void {
  const closeRef = useRef(onClose)
  closeRef.current = onClose
  const panelRefHolder = useRef(panelRef)
  panelRefHolder.current = panelRef
  const idRef = useRef(Symbol('overlay'))

  useEffect(() => {
    if (!open || typeof document === 'undefined') {
      return
    }
    const id = idRef.current
    overlays.push({
      id,
      element: () => panelRefHolder.current?.current ?? null,
      close: () => closeRef.current(),
    })
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key !== 'Escape' || topmostOverlay()?.id !== id) {
        return
      }
      event.stopPropagation()
      closeRef.current()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      const index = overlays.findIndex((entry) => entry.id === id)
      if (index >= 0) {
        overlays.splice(index, 1)
      }
    }
  }, [open])
}

export interface ModalFocusOptions {
  initialFocusRef?: RefObject<HTMLElement | null>
  /** Move focus into the panel on open (default true). */
  autoFocus?: boolean
}

/**
 * Modal focus lifecycle: remember the trigger, move focus inside on open, and
 * hand focus back to the trigger on close / unmount.
 */
export function useModalFocus(
  open: boolean,
  panelRef: RefObject<HTMLElement | null>,
  options: ModalFocusOptions = {}
): void {
  const previousRef = useRef<HTMLElement | null>(null)
  const autoFocus = options.autoFocus ?? true
  const initialFocusRef = options.initialFocusRef

  useEffect(() => {
    if (!open) {
      return
    }
    previousRef.current = captureFocus()
    if (autoFocus) {
      const panel = panelRef.current
      const target = initialFocusRef?.current ?? firstFocusable(panel) ?? panel
      target?.focus()
    }
    return () => restoreFocus(previousRef.current)
  }, [open, autoFocus, initialFocusRef, panelRef])
}

/** Non-modal focus return (popover): only remembers and restores the trigger. */
export function useReturnFocus(open: boolean, enabled = true): void {
  const previousRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (!open || !enabled) {
      return
    }
    previousRef.current = captureFocus()
    return () => restoreFocus(previousRef.current)
  }, [open, enabled])
}
