/**
 * State layer — the whole `docs/ui-redesign/koven-states.html` surface as one module.
 *
 * ```tsx
 * <I18nProvider>
 *   <ModalsProvider>
 *     <App />
 *   </ModalsProvider>
 * </I18nProvider>
 * ```
 *
 * Then, from any component:
 *
 * ```ts
 * const modals = useModals()
 * modals.openDeleteSession({ sessionId, name: run.title, impacts })
 * const toast = useToast()
 * toast.success(title, description)
 * ```
 *
 * Everything renders the design's own DOM/classes (`ui/design/states.scoped.css`
 * scoped to `.kv-states-root`). No retired design-system class, no retired token.
 */

export { ModalsProvider, useModals } from './ModalsProvider'
export type { ModalsApi, SheetPayload } from './ModalsProvider'

export { default as StatesRoot } from './StatesRoot'
export type { StatesRootProps } from './StatesRoot'

export { ToastProvider, useToast, TOAST_LIMIT, TOAST_MS, TOAST_UNDO_MS } from './Toast'
export type { ToastApi, ToastKind, ToastInput, ToastAction } from './Toast'

export { default as Dialog, EscHint, focusableWithin } from './Dialog'
export type { DialogProps, DialogTone } from './Dialog'

export { default as ConfirmDialog } from './ConfirmDialog'
export type { ConfirmDialogProps, RequireText } from './ConfirmDialog'

export { default as Sheet } from './Sheet'
export type { SheetProps } from './Sheet'

export { default as EmptyState } from './EmptyState'
export type { EmptyStateProps, EmptyGlyph } from './EmptyState'

export { ErrorBanner, ErrorCard } from './ErrorBanner'
export type { ErrorBannerProps, ErrorCardProps, ErrorCardAction } from './ErrorBanner'

export {
  Skeleton,
  FirstRunSkeleton,
  StreamingText,
  StepList,
  useDelayedVisible,
} from './Skeleton'
export type { SkeletonProps, SkeletonShape, FirstRunSkeletonProps, StreamingTextProps, StepListProps, StepItem, StepState } from './Skeleton'

export { default as FormField, Segmented, Switch } from './FormField'
export type { FormFieldProps, FormFieldOption, SegmentedProps, SegmentedOption, SwitchProps } from './FormField'

export { default as StatusGlyph, statusGlyphOf, STATUS_GLYPH_COLOR } from './StatusGlyph'
export type { StatusGlyphProps, StatusKind } from './StatusGlyph'

export { default as DeleteSessionDialog } from './dialogs/DeleteSessionDialog'
export type { DeleteSessionPayload } from './dialogs/DeleteSessionDialog'
export { default as RemoveMemberDialog } from './dialogs/RemoveMemberDialog'
export type { RemoveMemberPayload, PendingTask, TakeoverCandidate } from './dialogs/RemoveMemberDialog'
export { default as CommandApprovalDialog } from './dialogs/CommandApprovalDialog'
export type { CommandApprovalPayload, ApprovalDecision, ApprovalMetaItem, ApprovalScope } from './dialogs/CommandApprovalDialog'
export { default as InterruptDialog } from './dialogs/InterruptDialog'
export type { InterruptPayload } from './dialogs/InterruptDialog'
export { default as NewMemberDialog } from './dialogs/NewMemberDialog'
export type { NewMemberPayload, ModelOption, HueConflict } from './dialogs/NewMemberDialog'
export { default as MergeGateDialog } from './dialogs/MergeGateDialog'
export type { MergeGatePayload, MergeCheck, MergeCheckState } from './dialogs/MergeGateDialog'
export { default as BudgetDialog } from './dialogs/BudgetDialog'
export type { BudgetPayload } from './dialogs/BudgetDialog'

export { deleteSession } from './sessionApi'
