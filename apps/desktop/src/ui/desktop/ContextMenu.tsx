/**
 * Right-click menu for the desktop shell (§20 右键菜单).
 *
 * Behaviour the design asks for:
 * - opens at the pointer and flips at the window edge (pure `placeMenu`);
 * - ↑/↓/Home/End walk the items, ⏎ runs one, → enters the single drill-in
 *   submenu, ← / Esc goes back one level, Esc at the root closes;
 * - Esc / outside press / window blur / resize close it, and focus returns to
 *   the element that was focused before the menu opened (usually the row);
 * - items carry `data-wired`: false means the label has no endpoint behind it.
 *
 * Markup/classes are the design's own `.cx-menu` tree, scoped by `.kv-states-root`.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { JSX, KeyboardEvent } from 'react'
import { useT } from '@/i18n'
import { actionItems, isMenuNavKey, MENU_ICONS, nextMenuIndex, placeMenu } from './menuModel'
import type { MenuDefinition, MenuItem, ViewportBounds } from './menuModel'
import { useInsideStatesRoot, withStatesRoot } from './scope'
import '../design/states.scoped.css'

export interface ContextMenuProps {
  open: boolean
  /** Pointer position in viewport coordinates. */
  x: number
  y: number
  menu: MenuDefinition | null
  /** Defaults to the live window; tests pass a fixed viewport. */
  bounds?: ViewportBounds
  onClose: () => void
  onSelect: (item: MenuItem) => void
}

const FALLBACK_WIDTH = 196

export function ContextMenu({
  open,
  x,
  y,
  menu,
  bounds,
  onClose,
  onSelect
}: ContextMenuProps): JSX.Element | null {
  const t = useT()
  const inside = useInsideStatesRoot()
  const menuRef = useRef<HTMLDivElement | null>(null)
  const returnFocusRef = useRef<HTMLElement | null>(null)
  const wasOpenRef = useRef(false)
  const [stack, setStack] = useState<MenuDefinition[]>([])
  const [activeIndex, setActiveIndex] = useState(0)
  const [position, setPosition] = useState({ left: 0, top: 0 })

  const current = stack.length > 0 ? stack[stack.length - 1] : null
  const items = useMemo(() => (current === null ? [] : actionItems(current)), [current])

  // Reset the drill-in stack whenever a new menu is opened.
  useEffect(() => {
    if (!open) {
      return
    }
    if (menu !== null) {
      setStack([menu])
      setActiveIndex(0)
      const active = typeof document === 'undefined' ? null : document.activeElement
      returnFocusRef.current = active instanceof HTMLElement ? active : null
    }
  }, [open, menu])

  // Give focus back when the menu closes (Esc, outside press, window blur).
  useEffect(() => {
    if (open) {
      wasOpenRef.current = true
      return
    }
    if (!wasOpenRef.current) {
      return
    }
    wasOpenRef.current = false
    setStack([])
    setActiveIndex(0)
    const target = returnFocusRef.current
    returnFocusRef.current = null
    if (target !== null && target.isConnected && typeof target.focus === 'function') {
      target.focus({ preventScroll: true })
    }
  }, [open])

  // Edge-aware placement: measure after mount, then position (fixed, so the
  // window edge is the only edge that matters).
  useEffect(() => {
    if (!open || current === null) {
      return
    }
    const element = menuRef.current
    const width = element !== null && element.offsetWidth > 0 ? element.offsetWidth : FALLBACK_WIDTH
    const height = element !== null ? element.offsetHeight : 0
    const viewport: ViewportBounds =
      bounds ??
      (typeof window === 'undefined'
        ? { width: width + 2 * 6, height: height + 2 * 6 }
        : { width: window.innerWidth, height: window.innerHeight })
    const placement = placeMenu(x, y, { width, height }, viewport)
    setPosition({ left: placement.left, top: placement.top })
  }, [open, current, x, y, bounds])

  // Roving focus: the first item takes focus as soon as the menu appears.
  useEffect(() => {
    if (!open || current === null) {
      return
    }
    const focusable = menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]')
    focusable?.[activeIndex]?.focus({ preventScroll: true })
  }, [open, current, activeIndex])

  const activate = useCallback(
    (item: MenuItem): void => {
      if (item.submenu !== undefined) {
        setStack((previous) => [...previous, item.submenu as MenuDefinition])
        setActiveIndex(0)
        return
      }
      onClose()
      onSelect(item)
    },
    [onClose, onSelect]
  )

  const goBack = useCallback((): void => {
    setStack((previous) => (previous.length > 1 ? previous.slice(0, -1) : previous))
    setActiveIndex(0)
  }, [])

  // Close on outside press, window blur and resize (desktop menu convention).
  useEffect(() => {
    if (!open) {
      return
    }
    const onPointerDown = (event: PointerEvent): void => {
      const element = menuRef.current
      if (element !== null && event.target instanceof Node && element.contains(event.target)) {
        return
      }
      onClose()
    }
    const onBlur = (): void => onClose()
    document.addEventListener('pointerdown', onPointerDown, true)
    window.addEventListener('blur', onBlur)
    window.addEventListener('resize', onBlur)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true)
      window.removeEventListener('blur', onBlur)
      window.removeEventListener('resize', onBlur)
    }
  }, [open, onClose])

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>): void => {
    const count = items.length
    if (isMenuNavKey(event.key)) {
      event.preventDefault()
      if (count > 0) {
        setActiveIndex(nextMenuIndex(activeIndex, count, event.key))
      }
      return
    }
    switch (event.key) {
      case 'ArrowRight': {
        const item = items[activeIndex]
        if (item?.submenu !== undefined) {
          event.preventDefault()
          activate(item)
        }
        return
      }
      case 'ArrowLeft':
        if (stack.length > 1) {
          event.preventDefault()
          goBack()
        }
        return
      case 'Escape':
        event.preventDefault()
        event.stopPropagation()
        if (stack.length > 1) {
          goBack()
        } else {
          onClose()
        }
        return
      case 'Tab':
        onClose()
        return
      case 'Enter':
      case ' ':
        event.preventDefault()
        if (count > 0) {
          activate(items[Math.min(activeIndex, count - 1)])
        }
        return
      default:
        return
    }
  }

  if (!open || current === null) {
    return null
  }

  const header = t(current.header.key, current.header.vars)

  return withStatesRoot(
    inside,
    <div
      ref={menuRef}
      className="cx-menu on"
      role="menu"
      aria-label={header}
      data-testid="context-menu"
      data-depth={stack.length}
      style={{ position: 'fixed', left: position.left, top: position.top }}
      onKeyDown={onKeyDown}
    >
      <div className="hd">{header}</div>
      {current.items.map((entry, index) => {
        if (entry.kind === 'separator') {
          return <div key={`separator-${index}`} className="sp" role="separator" />
        }
        const itemIndex = items.indexOf(entry)
        return (
          <button
            key={entry.id}
            type="button"
            role="menuitem"
            tabIndex={-1}
            className={`it${entry.danger === true ? ' dg' : ''}`}
            data-menu-id={entry.id}
            data-wired={String(entry.wired)}
            onMouseEnter={() => setActiveIndex(itemIndex)}
            onClick={() => activate(entry)}
          >
            {entry.icon === undefined ? (
              <span />
            ) : (
              <svg
                viewBox="0 0 16 16"
                fill="none"
                stroke="currentColor"
                strokeWidth={1.4}
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
                dangerouslySetInnerHTML={{ __html: MENU_ICONS[entry.icon] }}
              />
            )}
            <span>{t(entry.labelKey)}</span>
            <span className="k">{entry.shortcut ?? ''}</span>
          </button>
        )
      })}
    </div>
  )
}
