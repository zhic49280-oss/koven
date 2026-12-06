/**
 * S8 boundary-state widgets — mountable on their own, no host edits needed.
 *
 * Each component wraps the design's own `<style>` scope (`.kv-states-root`) and
 * imports `boundary.css`, so a host can render them anywhere the root class is
 * allowed. Nothing here touches `ui/App.tsx`, workspace or settings.
 */

export { default as UpdateBoundary } from './UpdateBoundary'
export type { UpdateBoundaryProps, UpdatePhase } from './UpdateBoundary'

export { default as AuthDeviceCodeBoundary, authPhaseForState } from './AuthDeviceCodeBoundary'
export type {
  AuthDeviceCodeBoundaryProps,
  AuthPhase,
  StartOauthFn,
  StatusOauthFn,
} from './AuthDeviceCodeBoundary'

export {
  ATTACH_ALLOWED_EXTENSIONS,
  ATTACH_MAX_BYTES,
  ATTACH_MAX_COUNT,
  ATTACH_MAX_TOTAL_BYTES,
  attachmentProblem,
  default as AttachDropBoundary,
} from './AttachDropBoundary'
export type {
  AttachmentItem,
  AttachmentItemStatus,
  AttachDropBoundaryHandle,
  AttachDropBoundaryProps,
  UploadAttachmentFn,
} from './AttachDropBoundary'

export { default as BulkSessionsBoundary } from './BulkSessionsBoundary'
export type {
  BulkActionFn,
  BulkSessionItem,
  BulkSessionsBoundaryProps,
} from './BulkSessionsBoundary'

export { default as NarrowViewportBoundary, NARROW_WIDTHS } from './NarrowViewportBoundary'
export type { NarrowViewportBoundaryProps, NarrowWidth } from './NarrowViewportBoundary'

export { formatBytes, formatCountdown } from './util'
