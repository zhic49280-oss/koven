/**
 * Context menu model + geometry for the states screen (§20 右键菜单).
 *
 * Pure, DOM-free helpers so the edge cases (viewport flipping, roving focus)
 * are unit-testable; the component in `ContextMenu.tsx` only wires events.
 *
 * Menu content comes from `menuTargets.ts`; every action declares `wired` so a
 * label that has no endpoint can never look like it succeeded.
 */

import type { MessageKey, MessageVars } from '@/i18n/types'

/** Space kept between the menu and the window edge (design: 6px). */
export const MENU_EDGE_MARGIN = 6

export interface MenuSize {
  width: number
  height: number
}

export interface ViewportBounds {
  width: number
  height: number
}

export interface MenuPlacement {
  left: number
  top: number
  /** True when the menu was mirrored to the left/up because it did not fit. */
  flippedX: boolean
  flippedY: boolean
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

/**
 * Place a `size` box at `(x, y)` inside `bounds`, flipping at the right/bottom
 * edge and clamping so a menu larger than the window still stays reachable.
 */
export function placeMenu(
  x: number,
  y: number,
  size: MenuSize,
  bounds: ViewportBounds,
  margin: number = MENU_EDGE_MARGIN
): MenuPlacement {
  const flippedX = x + size.width > bounds.width - margin
  const flippedY = y + size.height > bounds.height - margin
  const maxLeft = Math.max(margin, bounds.width - size.width - margin)
  const maxTop = Math.max(margin, bounds.height - size.height - margin)
  const left = clamp(flippedX ? x - size.width : x, margin, maxLeft)
  const top = clamp(flippedY ? y - size.height : y, margin, maxTop)
  return { left, top, flippedX, flippedY }
}

export type MenuNavKey = 'ArrowDown' | 'ArrowUp' | 'Home' | 'End'

export function isMenuNavKey(key: string): key is MenuNavKey {
  return key === 'ArrowDown' || key === 'ArrowUp' || key === 'Home' || key === 'End'
}

/**
 * Roving focus index, wrapping at both ends. `current < 0` means "nothing
 * focused yet", which the first arrow key resolves to the first/last item.
 */
export function nextMenuIndex(current: number, count: number, key: MenuNavKey): number {
  if (count <= 0) {
    return -1
  }
  switch (key) {
    case 'Home':
      return 0
    case 'End':
      return count - 1
    case 'ArrowDown':
      return current < 0 ? 0 : (current + 1) % count
    case 'ArrowUp':
      return current < 0 ? count - 1 : (current - 1 + count) % count
  }
}

/** Icons are the design's own 16×16 paths (`CXI` in koven-states.html). */
export type MenuIconName =
  | 'open'
  | 'edit'
  | 'copy'
  | 'branch'
  | 'archive'
  | 'trash'
  | 'hand'
  | 'user'
  | 'flag'
  | 'diff'

export const MENU_ICONS: Record<MenuIconName, string> = {
  open: '<path d="M1.8 8S4 4 8 4s6.2 4 6.2 4-2.2 4-6.2 4S1.8 8 1.8 8Z"/><circle cx="8" cy="8" r="1.7"/>',
  edit: '<path d="M11.4 2.8 13.2 4.6 6.4 11.4 3.6 12l.6-2.8Z"/>',
  copy: '<rect x="5.6" y="5.6" width="8" height="8" rx="1.6"/><path d="M10.4 5.6V3.8a1.4 1.4 0 0 0-1.4-1.4H3.8a1.4 1.4 0 0 0-1.4 1.4v5.2a1.4 1.4 0 0 0 1.4 1.4h1.8"/>',
  branch:
    '<circle cx="4.6" cy="3.6" r="1.5"/><circle cx="4.6" cy="12.4" r="1.5"/><circle cx="11.4" cy="8" r="1.5"/><path d="M4.6 5.1v5.8M6.1 8h3.8"/>',
  archive:
    '<rect x="2.4" y="3" width="11.2" height="3" rx="1"/><path d="M3.6 6v6.4a1 1 0 0 0 1 1h6.8a1 1 0 0 0 1-1V6M6.4 9h3.2"/>',
  trash: '<path d="M3 4.6h10M6.4 4.6V3.2h3.2v1.4M4.8 4.6l.6 8.2h5.2l.6-8.2"/>',
  hand: '<path d="M4.4 8.6V5a1 1 0 0 1 2 0v3M6.4 7.6V3.8a1 1 0 0 1 2 0v3.8M8.4 7.6V4.8a1 1 0 0 1 2 0v3.4M10.4 8.6V6.6a1 1 0 0 1 2 0V10a4.2 4.2 0 0 1-4.2 4.2H7A4.2 4.2 0 0 1 3.4 11l-.9-2.2"/>',
  user: '<circle cx="8" cy="5.6" r="2.4"/><path d="M3.4 13.6c.5-2.4 2.2-3.6 4.6-3.6s4.1 1.2 4.6 3.6"/>',
  flag: '<path d="M4 13.4V2.8M4 3.6h7.2l-1 2.4 1 2.4H4"/>',
  diff: '<rect x="2.4" y="3" width="11.2" height="10" rx="1.6"/><path d="M8 3v10"/>',
}

export interface MenuHeader {
  key: MessageKey
  vars?: MessageVars
}

export interface MenuItem {
  kind: 'item'
  id: string
  labelKey: MessageKey
  icon?: MenuIconName
  /** Shown right-aligned only when the design defines one. */
  shortcut?: string
  /** Danger items always sit last, below a separator. */
  danger?: boolean
  /** `false` = there is no endpoint behind this label yet. */
  wired: boolean
  /** The design allows exactly one level of drill-in. */
  submenu?: MenuDefinition
}

export interface MenuSeparator {
  kind: 'separator'
}

export type MenuEntry = MenuItem | MenuSeparator

export interface MenuDefinition {
  header: MenuHeader
  items: readonly MenuEntry[]
}

/** Only the actionable entries, in render order (separators are skipped). */
export function actionItems(menu: MenuDefinition): MenuItem[] {
  return menu.items.filter((entry): entry is MenuItem => entry.kind === 'item')
}
