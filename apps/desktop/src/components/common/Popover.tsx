/**
 * Popover (UI redesign W2) — light floating layer from §08 / §15.
 *
 * Used by the title-bar source badge, the update notice and member quick cards.
 * It is deliberately *not* modal: no scrim, no focus trap, no scroll lock.
 *
 * Positioning accepts either a caret point (`anchor: {x, y}`) or a trigger
 * element (`anchorEl`); `computePopoverPosition` flips above the anchor when
 * there is no room below and clamps inside the viewport. Esc and an outside
 * click close it, and focus returns to the trigger when `returnFocus` is on.
 */

import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { CSSProperties, JSX, MouseEvent as ReactMouseEvent, ReactNode } from 'react'
import { cn } from './cn'
import { computePopoverPosition, firstFocusable, useEscape, useReturnFocus } from './overlay'
import type { AnchorRect } from './overlay'
import './common.css'

export interface PopoverPoint {
  x: number
  y: number
}

export interface PopoverProps {
  open: boolean
  onClose: () => void
  /** Caret position (e.g. context-click). */
  anchor?: PopoverPoint | null
  /** Trigger element the panel is attached to. */
  anchorEl?: HTMLElement | null
  align?: 'start' | 'end'
  width?: number
  role?: 'dialog' | 'menu'
  ariaLabel?: string
  /** Quick cards do not steal focus; menus do. */
  autoFocus?: boolean
  returnFocus?: boolean
  className?: string
  children?: ReactNode
}

const useIsomorphicLayoutEffect = typeof window === 'undefined' ? useEffect : useLayoutEffect

function anchorRectFor(anchorEl: HTMLElement | null | undefined, point: PopoverPoint | null | undefined): AnchorRect | null {
  if (anchorEl) {
    return anchorEl.getBoundingClientRect()
  }
  if (point) {
    return { top: point.y, bottom: point.y, left: point.x, right: point.x, width: 0, height: 0 }
  }
  return null
}

function viewportSize(): { width: number; height: number } {
  if (typeof window === 'undefined') {
    return { width: 1024, height: 768 }
  }
  return {
    width: window.innerWidth || document.documentElement.clientWidth || 1024,
    height: window.innerHeight || document.documentElement.clientHeight || 768,
  }
}

export function Popover({
  open,
  onClose,
  anchor,
  anchorEl,
  align = 'start',
  width,
  role = 'dialog',
  ariaLabel,
  autoFocus = false,
  returnFocus = true,
  className,
  children,
}: PopoverProps): JSX.Element | null {
  const panelRef = useRef<HTMLDivElement>(null)
  const [position, setPosition] = useState<{ top: number; left: number } | null>(null)
  const anchorX = anchor?.x
  const anchorY = anchor?.y

  useEscape(open, onClose, panelRef)
  useReturnFocus(open, returnFocus)

  useIsomorphicLayoutEffect(() => {
    if (!open) {
      setPosition(null)
      return
    }
    const place = (): void => {
      const panel = panelRef.current
      const rect = anchorRectFor(anchorEl, anchorX !== undefined && anchorY !== undefined ? { x: anchorX, y: anchorY } : null)
      if (!panel || !rect) {
        return
      }
      const measured = panel.getBoundingClientRect()
      const size = {
        width: measured.width || width || 240,
        height: measured.height || panel.offsetHeight || 0,
      }
      const next = computePopoverPosition(rect, viewportSize(), size, { align })
      setPosition({ top: next.top, left: next.left })
    }
    place()
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true)
    return () => {
      window.removeEventListener('resize', place)
      window.removeEventListener('scroll', place, true)
    }
  }, [open, anchorEl, anchorX, anchorY, align, width])

  useEffect(() => {
    if (!open) {
      return
    }
    const onPointerDown = (event: Event): void => {
      const target = event.target as Node | null
      const panel = panelRef.current
      if (panel && target && panel.contains(target)) {
        return
      }
      if (anchorEl && target && anchorEl.contains(target)) {
        return
      }
      onClose()
    }
    document.addEventListener('mousedown', onPointerDown)
    return () => document.removeEventListener('mousedown', onPointerDown)
  }, [open, anchorEl, onClose])

  useEffect(() => {
    if (!open || !autoFocus) {
      return
    }
    const panel = panelRef.current
    const target = firstFocusable(panel) ?? panel
    target?.focus()
  }, [open, autoFocus])

  if (!open) {
    return null
  }

  const style: CSSProperties = {
    top: position?.top ?? 0,
    left: position?.left ?? 0,
    visibility: position ? 'visible' : 'hidden',
    minWidth: width,
    width,
  }

  return (
    <div
      ref={panelRef}
      role={role}
      aria-label={ariaLabel}
      tabIndex={-1}
      style={style}
      className={cn('kv-popover', className)}
      onMouseDown={(event: ReactMouseEvent<HTMLDivElement>) => event.stopPropagation()}
    >
      {children}
    </div>
  )
}
