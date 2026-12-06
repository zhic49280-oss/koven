/**
 * Titlebar — `.titlebar` from `docs/ui-redesign/koven-workspace.html`.
 *
 * Same structure as the mock: brand · mode switch · project/branch crumbs ·
 * [run state] [palette] [settings] [update] [sources popover].
 *
 * Every value is real: the branch comes from `GET /projects/{id}/git-status`
 * (passed in by the host), the run chip from the snapshot run phase, the source
 * count from `/providers`. Two blocks the backend cannot back yet — the command
 * palette and the update badge — are drawn exactly as the mock has them and
 * marked `data-wired="false"` so nobody mistakes them for working controls.
 */

import { useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { phaseKey, shortId } from './model'

export type SpaceId = 'solo' | 'studio'
export type EngineConnectivity = 'connected' | 'connecting' | 'offline'

/** One configured model source, mirrored from `/providers`. */
export interface TitlebarSource {
  id: string
  name: string
  hasKey: boolean
}

export interface TitlebarProps {
  space: SpaceId
  onSpaceChange: (space: SpaceId) => void
  /** Current project name; empty string means "no project selected yet". */
  projectName: string
  /** Real `git-status.current_branch`; `null` = folder without git. */
  branch: string | null
  /** Real `git-status.is_dirty` (rendered as the `*` suffix). */
  dirty?: boolean
  runPhase?: string | null
  runId?: string | null
  connectivity: EngineConnectivity
  /** `null` = not read yet (rendered as unknown, never as zero). */
  sources: readonly TitlebarSource[] | null
  onOpenSettings: () => void
  onManageSources?: () => void
}

const CONNECTIVITY_KEY: Record<EngineConnectivity, MessageKey> = {
  connected: 'titlebar.connected',
  connecting: 'titlebar.connecting',
  offline: 'titlebar.offline',
}

/** `⌘` on macOS, `Ctrl+` elsewhere — mirrors the real accelerators. */
export function modifierLabel(): string {
  if (typeof navigator === 'undefined') {
    return '⌘'
  }
  const platform = `${navigator.platform ?? ''} ${navigator.userAgent ?? ''}`.toLowerCase()
  return platform.includes('mac') ? '⌘' : 'Ctrl+'
}

export default function Titlebar({
  space,
  onSpaceChange,
  projectName,
  branch,
  dirty = false,
  runPhase = null,
  runId = null,
  connectivity,
  sources,
  onOpenSettings,
  onManageSources,
}: TitlebarProps): JSX.Element {
  const t = useT()
  const [sourcesOpen, setSourcesOpen] = useState(false)
  const mod = modifierLabel()

  const phase = phaseKey(runPhase)
  const phaseLabel = phase === null ? t('app.run.idle') : t(phase)
  const live = connectivity === 'connected' && runPhase !== null
  const chipLabel = connectivity === 'connected' ? phaseLabel : t(CONNECTIVITY_KEY[connectivity])
  const sourceCount = sources === null ? null : sources.length
  const sourcesLabel =
    sourceCount === null
      ? t('app.sources.unknown')
      : sourceCount === 0
        ? t('app.sources.triggerEmpty')
        : t('app.sources.trigger', { count: sourceCount })

  return (
    <header className="titlebar" data-testid="workspace-titlebar">
      <div className="brand">
        <span className="brand-mark" aria-hidden="true">
          <i />
        </span>
        <span className="brand-name">{t('app.brand')}</span>
      </div>

      <div className="mode-switch" role="tablist" aria-label={t('app.space.aria')}>
        <button
          type="button"
          role="tab"
          data-space="solo"
          aria-selected={space === 'solo'}
          aria-label={t('app.space.soloKey')}
          onClick={() => {
            onSpaceChange('solo')
          }}
        >
          {t('app.space.solo')}
          <kbd>
            {mod}1
          </kbd>
        </button>
        <button
          type="button"
          role="tab"
          data-space="studio"
          aria-selected={space === 'studio'}
          aria-label={t('app.space.studioKey')}
          onClick={() => {
            onSpaceChange('studio')
          }}
        >
          {t('app.space.studio')}
          <kbd>
            {mod}2
          </kbd>
        </button>
      </div>

      <div className="crumbs">
        <span className="repo" title={projectName.length > 0 ? projectName : undefined}>
          <svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.4">
            <path d="M2.5 5.5h11v7h-11z" />
            <path d="M2.5 5.5 4 3.5h4l1.4 2" />
          </svg>
          {projectName.length > 0 ? projectName : t('app.noProject')}
        </span>
        {branch !== null ? (
          <span className="branch" title={t('titlebar.branchHint', { branch })}>
            {branch}
            {dirty ? '*' : ''}
          </span>
        ) : projectName.length > 0 ? (
          <span className="branch" title={t('titlebar.folderHint')}>
            {t('titlebar.folder')}
          </span>
        ) : null}
      </div>

      <div className="titlebar-right">
        {/* The command palette exists in the mock but has no implementation yet. */}
        <button
          type="button"
          className="icon-btn"
          aria-label={t('ws.palette.aria')}
          title={t('ws.palette.aria')}
          data-wired="false"
          disabled
        >
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
            <circle cx="7" cy="7" r="4.2" />
            <path d="m10.2 10.2 3 3" />
          </svg>
          <kbd>
            {mod}K
          </kbd>
        </button>

        <div
          className="run-state"
          role="status"
          aria-live="polite"
          aria-label={t('app.run.chipAria', { phase: chipLabel })}
          data-testid="workspace-run-state"
        >
          <i className={`dot${live ? ' live' : ''}`} aria-hidden="true" />
          {live && runId !== null ? <span>{t('ws.run.id', { id: shortId(runId) })}</span> : null}
          <b>{chipLabel}</b>
        </div>

        <button
          type="button"
          className="icon-btn"
          aria-label={t('app.settings.aria')}
          title={t('app.settings.aria')}
          onClick={onOpenSettings}
        >
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4">
            <circle cx="8" cy="8" r="2.2" />
            <path d="M8 1.8v1.6M8 12.6v1.6M2.4 8h1.6M12 8h1.6M3.9 3.9l1.2 1.2M10.9 10.9l1.2 1.2M12.1 3.9l-1.2 1.2M5.1 10.9l-1.2 1.2" />
          </svg>
        </button>

        {/* No updater endpoint on this build: the badge is drawn, not wired. */}
        <div className="tb-wrap" data-wired="false">
          <button
            type="button"
            className="icon-btn"
            aria-label={t('ws.update.aria')}
            title={t('ws.update.aria')}
            disabled
          >
            <span className="tb-dot" />
            <span className="tb-upd-txt">{t('ws.update.badge')}</span>
          </button>
        </div>

        <div className="tb-wrap">
          <button
            type="button"
            className="tb-user"
            aria-expanded={sourcesOpen}
            aria-label={sourcesLabel}
            title={sourcesLabel}
            onClick={() => {
              setSourcesOpen((open) => !open)
            }}
          >
            <span className="conn-ico" aria-hidden="true">
              <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
                <path d="M6.6 9.4a2.6 2.6 0 0 0 3.7 0l2.1-2.1a2.6 2.6 0 1 0-3.7-3.7l-1 1" />
                <path d="M9.4 6.6a2.6 2.6 0 0 0-3.7 0L3.6 8.7a2.6 2.6 0 1 0 3.7 3.7l1-1" />
              </svg>
            </span>
            <span className="nm">
              {sourceCount === null
                ? t('app.sources.unknown')
                : t('app.sources.count', { count: sourceCount })}
            </span>
            <span className="conn-dot" aria-hidden="true" data-state={connectivity} />
          </button>
          <div className={`tb-pop${sourcesOpen ? ' on' : ''}`} aria-label={t('app.sources.title', { count: sourceCount ?? 0 })}>
            <div className="hd">
              {sourceCount === null
                ? t('app.sources.unknown')
                : t('app.sources.title', { count: sourceCount })}
            </div>
            {sources === null ? (
              <div className="tb-note">{t('app.sources.unknown')}</div>
            ) : sources.length === 0 ? (
              <div className="tb-note">{t('app.sources.empty')}</div>
            ) : (
              sources.map((source) => (
                <div className="tb-acct" key={source.id}>
                  <span className="ava" data-role="architect">
                    {source.name.slice(0, 1).toUpperCase()}
                  </span>
                  <span className="tx">
                    <b>{source.name}</b>
                    <small>{source.hasKey ? t('app.sources.ready') : t('app.sources.missing')}</small>
                  </span>
                </div>
              ))
            )}
            <button
              type="button"
              className="tb-act"
              onClick={() => {
                setSourcesOpen(false)
                if (onManageSources !== undefined) {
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
      </div>
    </header>
  )
}
