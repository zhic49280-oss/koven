/**
 * Desktop interactions (§20–§24) — mountable pieces, exported for the shell.
 * `ui/App.tsx` is intentionally not touched; a host mounts what it needs.
 */

export { ContextMenu } from './ContextMenu'
export type { ContextMenuProps } from './ContextMenu'
export {
  actionItems,
  isMenuNavKey,
  MENU_EDGE_MARGIN,
  MENU_ICONS,
  nextMenuIndex,
  placeMenu
} from './menuModel'
export type {
  MenuDefinition,
  MenuEntry,
  MenuHeader,
  MenuIconName,
  MenuItem,
  MenuPlacement,
  MenuSeparator,
  MenuSize,
  MenuNavKey,
  ViewportBounds
} from './menuModel'
export { buildContextMenu } from './menuTargets'
export type { ContextTarget } from './menuTargets'
export { KanbanBoard, ROLLBACK_MS } from './KanbanBoard'
export type { BoardCard, BoardColumnId, BoardMoveHandler, BoardMoveRequest, KanbanBoardProps } from './KanbanBoard'
export { DiffReview } from './DiffReview'
export type { DiffFile, DiffLine, DiffLineKind, DiffReviewProps } from './DiffReview'
export { CrashBoundary, CrashScreen } from './CrashBoundary'
export type { CrashBoundaryProps, CrashScreenProps } from './CrashBoundary'
export { MotionPreferences } from './MotionPreferences'
export { StatesRoot, useInsideStatesRoot, withStatesRoot } from './scope'
export type { StatesRootProps } from './scope'
export { DesktopStates } from './DesktopStates'
export type { DesktopStatesProps } from './DesktopStates'
