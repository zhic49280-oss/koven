/**
 * Public surface of the shared state layer (UI redesign W2).
 *
 * App / Solo / Studio / Settings compose these primitives; nothing here reads a
 * store, calls the API or knows about a session, so the layer stays testable and
 * reusable. Icons come from lucide-react only.
 */

export { Button, IconButton } from './Button'
export type { ButtonProps, ButtonSize, ButtonVariant, IconButtonProps } from './Button'

export { Chip, Dot } from './Chip'
export type { ChipProps, ChipTone, DotProps, DotTone } from './Chip'

export { Segmented } from './Segmented'
export type { SegmentedOption, SegmentedProps } from './Segmented'

export { Switch } from './Switch'
export type { SwitchProps } from './Switch'

export { Field, Input } from './Field'
export type { FieldProps, InputProps } from './Field'

export { Dialog, OverlayPortal } from './Dialog'
export type { DialogProps, DialogTone } from './Dialog'

export { ConfirmDialog, isConfirmUnlocked } from './ConfirmDialog'
export type { ConfirmDialogProps } from './ConfirmDialog'

export { Sheet } from './Sheet'
export type { SheetProps } from './Sheet'

export {
  ToastProvider,
  useToast,
  resolveToastDuration,
  TOAST_ACTION_MS,
  TOAST_DEFAULT_MS,
  TOAST_MAX_VISIBLE,
  TOAST_PROGRESS_MS,
} from './Toast'
export type { ToastAction, ToastApi, ToastOptions, ToastProviderProps, ToastTone } from './Toast'

export { Popover } from './Popover'
export type { PopoverPoint, PopoverProps } from './Popover'

export { EmptyState } from './EmptyState'
export type { EmptyStateProps } from './EmptyState'

export { ErrorBanner } from './ErrorBanner'
export type { BannerTone, ErrorBannerProps } from './ErrorBanner'

export { Skeleton, SkeletonFeed } from './Skeleton'
export type { SkeletonFeedProps, SkeletonProps } from './Skeleton'

export { StatusGlyph } from './StatusGlyph'
export type { StatusGlyphProps, TaskStatus } from './StatusGlyph'

export { cn } from './cn'
export {
  computePopoverPosition,
  FOCUSABLE_SELECTOR,
  focusableWithin,
  restoreFocus,
  tabTarget,
  trapTabKey,
} from './overlay'
export type { AnchorRect, PopoverGeometry } from './overlay'
