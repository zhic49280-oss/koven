/**
 * Workspace v2 — the shell rebuilt from `docs/ui-redesign/koven-workspace.html`.
 *
 * Everything under `ui/workspace` renders the design's own DOM/classes and reads
 * the existing stores / APIs; it imports no old render component. `App.tsx`
 * switches over in a later step, so this module is a drop-in:
 *
 * ```tsx
 * <Workspace sources={sources} connectivity={connectivity} branch={branch} dirty={dirty} />
 * ```
 */

export { default as Workspace } from './Workspace'
export type { WorkspaceProps } from './Workspace'
export { default as Titlebar } from './Titlebar'
export type { TitlebarProps, TitlebarSource, SpaceId, EngineConnectivity } from './Titlebar'
export { default as Composer } from './Composer'
export type { ComposerProps } from './Composer'
export { default as Mainline } from './Mainline'
export type { MainlineProps } from './Mainline'
export { default as SoloSpace } from './SoloSpace'
export type { SoloSpaceProps } from './SoloSpace'
export { default as StudioSpace } from './StudioSpace'
export type { StudioSpaceProps, StudioView } from './StudioSpace'
