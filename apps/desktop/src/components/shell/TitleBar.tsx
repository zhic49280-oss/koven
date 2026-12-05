/**
 * Application title bar (UI redesign W3) — 52px, from
 * `docs/ui-redesign/koven-workspace.html` (§titlebar).
 *
 * Layout: brand mark · 日常/工作室 segmented switch · project·branch crumbs ·
 * [run state chip] [model sources popover] [settings] · reserved native controls.
 *
 * Hard rules:
 * - height comes from `shared/titlebar.ts` (`TITLEBAR_HEIGHT`) and the CSS token
 *   `--titlebar-h`; the native overlay is drawn at exactly that height;
 * - the bar itself is a drag region, every interactive child is `no-drag`
 *   (otherwise the buttons cannot be clicked in Electron);
 * - the trailing reserved block is `WINDOW_CONTROLS_RESERVED_PX` wide and never
 *   covered by web content;
 * - every value is real: the branch comes from `GET /projects/{id}/git-status`,
 *   the run chip from the snapshot run phase, the sources from `/providers`.
 *   There is no updater endpoint, so no update badge is drawn at all.
 */

import { useRef, useState } from 'react'
import type { JSX } from 'react'
import { Boxes, Folder, GitBranch, Settings } from 'lucide-react'
import { TITLEBAR_HEIGHT, WINDOW_CONTROLS_RESERVED_PX } from '../../../shared/titlebar'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { Popover } from '@/components/common'
import type { WorkMode } from '@/components/sidebar/workMode'
import brandMark from '@/assets/brand/koven-mark.png'
import './shell.css'

export type EngineConnectivity = 'connected' | 'connecting' | 'offline'

/** One configured model source, mirrored from `ProviderSummary`. */
export interface TitleBarSource {
  id: string
  name: string
  hasKey: boolean
}

export interface TitleBarProps {
  /** 日常 (`normal`) / 工作室 (`dev`) — the same value `workMode.ts` stores. */
  mode: WorkMode
  onModeChange: (mode: WorkMode) => void
  /** Current project name; empty string means "no project selected yet". */
  projectName: string
  /** Real `git-status.current_branch`; `null` = folder without git. */
  branch: string | null
  /** Real `git-status.is_dirty` (rendered as the `*` suffix). */
  dirty?: boolean
  /** `activeRun.phase` from the snapshot; `null` when nothing is running. */
  runPhase?: string | null
  /** `activeRun.id`; only rendered next to a live phase. */
  runId?: string | null
  connectivity: EngineConnectivity
  /** `null` = not read yet (rendered as unknown, never as zero). */
  sources: readonly TitleBarSource[] | null
  onOpenSettings: () => void
  /** Opens the model sources page (sources popover footer). */
  onManageSources?: () => void
  /** Screenshot smoke test only: visualises the reserved native-controls area. */
  debugReserved?: boolean
}

const CONNECTIVITY_KEY: Record<EngineConnectivity, MessageKey> = {
  connected: 'titlebar.connected',
  connecting: 'titlebar.connecting',
  offline: 'titlebar.offline',
}

const PHASE_KEY: Record<string, MessageKey> = {
  planning: 'activity.phase.planning',
  contract_locked: 'activity.phase.contract_locked',
  running: 'activity.phase.running',
  paused: 'activity.phase.paused',
  verifying: 'activity.phase.verifying',
  completed: 'activity.phase.completed',
  cancelled: 'activity.phase.cancelled',
  interrupted: 'activity.phase.interrupted',
}

interface SpaceSpec {
  id: 'solo' | 'studio'
  mode: WorkMode
  labelKey: MessageKey
  ariaKey: MessageKey
  key: string
}

const SPACES: readonly SpaceSpec[] = [
  { id: 'solo', mode: 'normal', labelKey: 'app.space.solo', ariaKey: 'app.space.soloKey', key: '1' },
  { id: 'studio', mode: 'dev', labelKey: 'app.space.studio', ariaKey: 'app.space.studioKey', key: '2' },
]

/** `⌘` on macOS, `Ctrl+` elsewhere — mirrors the real accelerators in App. */
export function modifierLabel(): string {
  if (typeof navigator === 'undefined') {
    return '⌘'
  }
  const platform = `${navigator.platform ?? ''} ${navigator.userAgent ?? ''}`.toLowerCase()
  return platform.includes('mac') ? '⌘' : 'Ctrl+'
}

function shortId(id: string): string {
  return id.length > 6 ? id.slice(0, 6) : id
}

export default function TitleBar({
  mode,
  onModeChange,
  projectName,
  branch,
  dirty = false,
  runPhase = null,
  runId = null,
  connectivity,
  sources,
  onOpenSettings,
  onManageSources,
  debugReserved = false,
}: TitleBarProps): JSX.Element {
  const t = useT()
  const sourcesRef = useRef<HTMLButtonElement>(null)
  const [sourcesOpen, setSourcesOpen] = useState(false)

  const mod = modifierLabel()
  const sourceCount = sources === null ? null : sources.length
  const phaseLabel = runPhase !== null ? t(PHASE_KEY[runPhase] ?? 'app.run.idle') : t('app.run.idle')
  const live = connectivity === 'connected' && runPhase !== null
  const chipLabel = connectivity === 'connected' ? phaseLabel : t(CONNECTIVITY_KEY[connectivity])
  const sourcesLabel =
    sourceCount === null
      ? t('app.sources.unknown')
      : sourceCount === 0
        ? t('app.sources.triggerEmpty')
        : t('app.sources.trigger', { count: sourceCount })

  return (
    <header className="kv-titlebar" style={{ height: TITLEBAR_HEIGHT }} data-testid="app-titlebar">
      <span className="kv-titlebar__brand">
        <img className="kv-titlebar__mark" src={brandMark} alt="" aria-hidden="true" draggable={false} />
        <span className="kv-titlebar__name">{t('app.brand')}</span>
      </span>

      <div className="kv-titlebar__modes" role="tablist" aria-label={t('app.space.aria')}>
        {SPACES.map((space) => (
          <button
            key={space.id}
            type="button"
            role="tab"
            className="kv-titlebar__mode"
            data-space={space.id}
            aria-selected={mode === space.mode}
            aria-label={t(space.ariaKey)}
            onClick={() => {
              onModeChange(space.mode)
            }}
          >
            <span>{t(space.labelKey)}</span>
            <kbd className="kv-titlebar__kbd">
              {mod}
              {space.key}
            </kbd>
          </button>
        ))}
      </div>

      <div className="kv-titlebar__crumbs">
        <span className="kv-titlebar__repo" title={projectName.length > 0 ? projectName : undefined}>
          {branch === null ? (
            <Folder size={13} aria-hidden="true" />
          ) : (
            <GitBranch size={13} aria-hidden="true" />
          )}
          <span>{projectName.length > 0 ? projectName : t('app.noProject')}</span>
        </span>
        {branch !== null ? (
          <span
            className="kv-titlebar__branch"
            data-dirty={dirty ? 'true' : 'false'}
            title={t('titlebar.branchHint', { branch })}
          >
            {branch}
            {dirty ? '*' : null}
          </span>
        ) : projectName.length > 0 ? (
          <span className="kv-titlebar__folder" title={t('titlebar.folderHint')}>
            {t('titlebar.folder')}
          </span>
        ) : null}
      </div>

      <div className="kv-titlebar__right">
        <span
          className="kv-titlebar__run"
          role="status"
          aria-live="polite"
          aria-label={t('app.run.chipAria', { phase: chipLabel })}
        >
          <i className="kv-titlebar__dot" data-live={live ? 'true' : 'false'} aria-hidden="true" />
          {live && runId !== null ? <span className="kv-titlebar__run-id">{shortId(runId)}</span> : null}
          <b className="kv-titlebar__run-phase">{chipLabel}</b>
        </span>

        <button
          type="button"
          ref={sourcesRef}
          className="kv-titlebar__src"
          aria-expanded={sourcesOpen}
          aria-label={sourcesLabel}
          title={sourcesLabel}
          onClick={() => {
            setSourcesOpen((open) => !open)
          }}
        >
          <Boxes size={15} aria-hidden="true" />
          <span className="kv-titlebar__src-count">
            {sourceCount === null ? t('app.sources.unknown') : t('app.sources.count', { count: sourceCount })}
          </span>
        </button>

        <button
          type="button"
          className="kv-titlebar__gear"
          aria-label={t('app.settings.aria')}
          title={t('app.settings.aria')}
          onClick={onOpenSettings}
        >
          <Settings size={15} aria-hidden="true" />
        </button>
      </div>

      <Popover
        open={sourcesOpen}
        anchorEl={sourcesRef.current}
        align="end"
        width={320}
        ariaLabel={t('app.sources.title', { count: sourceCount ?? 0 })}
        onClose={() => {
          setSourcesOpen(false)
        }}
      >
        <div className="kv-titlebar__pop">
          <div className="kv-titlebar__pop-head">
            {sourceCount === null ? t('app.sources.unknown') : t('app.sources.title', { count: sourceCount })}
          </div>
          {sources === null ? (
            <p className="kv-titlebar__pop-empty">{t('app.sources.unknown')}</p>
          ) : sources.length === 0 ? (
            <p className="kv-titlebar__pop-empty">{t('app.sources.empty')}</p>
          ) : (
            sources.map((source) => (
              <div className="kv-titlebar__pop-row" key={source.id}>
                <i className="kv-titlebar__dot" data-live={source.hasKey ? 'true' : 'false'} aria-hidden="true" />
                <span className="kv-titlebar__pop-name" title={source.name}>
                  {source.name}
                </span>
                <span className="kv-titlebar__pop-state">
                  {source.hasKey ? t('app.sources.ready') : t('app.sources.missing')}
                </span>
              </div>
            ))
          )}
          <div className="kv-titlebar__pop-foot">
            <button
              type="button"
              className="kv-btn kv-btn--ghost kv-btn--sm kv-titlebar__pop-act"
              onClick={() => {
                setSourcesOpen(false)
                if (onManageSources) {
                  onManageSources()
                  return
                }
                onOpenSettings()
              }}
            >
              {t('app.sources.manage')}
            </button>
          </div>
        </div>
      </Popover>

      {/* Reserved for the native `- □ ×` overlay; web content never enters it. */}
      <div
        className="kv-titlebar__reserved"
        data-debug={debugReserved ? 'true' : 'false'}
        aria-hidden="true"
        style={{ width: WINDOW_CONTROLS_RESERVED_PX }}
      >
        {debugReserved ? <span>{WINDOW_CONTROLS_RESERVED_PX}px</span> : null}
      </div>
    </header>
  )
}
