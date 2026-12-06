/**
 * Workspace shell — `.app` from `docs/ui-redesign/koven-workspace.html`.
 *
 * Owns the three things the mock's `<script>` owns and nothing else:
 * 1. which space is on screen (日常 / 工作室) — persisted through the existing
 *    `components/sidebar/workMode.ts` key so the choice survives a restart, and
 *    mirrored on `Ctrl/⌘ + 1|2` like the `kbd` hints promise;
 * 2. a single error channel: children report a message, the shell shows it in the
 *    mock's `.toast` and (when the host passes `reportError`) forwards it to the
 *    app-level banner. No child can claim a success it did not get;
 * 3. the title bar, fed with real store data; the host can override the git /
 *    provider facts it owns (`branch`, `sources`, `connectivity`).
 *
 * Both spaces stay mounted, exactly like the mock's `is-active` toggle, so a
 * switch keeps scroll position and the composer draft.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import { readWorkMode, writeWorkMode } from '@/lib/sidebar/workMode'
import { settingsStore } from '@/stores/settingsStore'
import { selectActiveProjectId, selectProjects, selectSessions, useWorkspace, workspaceStore } from '@/stores/workspaceStore'
import SoloSpace from './SoloSpace'
import StudioSpace from './StudioSpace'
import CommandPalette from './CommandPalette'
import Titlebar from './Titlebar'
import type { EngineConnectivity, SpaceId, TitlebarSource } from './Titlebar'
import './workspace.css'

export interface WorkspaceProps {
  /** Host error channel (app banner). Always also shown in the shell toast. */
  reportError?: (message: string) => void
  /** `GET /providers` rows; `null`/absent = not read yet. */
  sources?: readonly TitlebarSource[] | null
  /** Engine reachability; absent = unknown, rendered as offline. */
  connectivity?: EngineConnectivity
  /** `git-status.current_branch`; absent = folder without git. */
  branch?: string | null
  dirty?: boolean
  /** Initial space; defaults to the stored `workMode` preference. */
  initialSpace?: SpaceId
  onOpenSettings?: () => void
  onManageSources?: () => void
}

const TOAST_MS = 5000

function spaceFromPreference(): SpaceId {
  return readWorkMode() === 'dev' ? 'studio' : 'solo'
}

export default function Workspace({
  reportError,
  sources = null,
  connectivity = 'offline',
  branch = null,
  dirty = false,
  initialSpace,
  onOpenSettings,
  onManageSources,
}: WorkspaceProps): JSX.Element {
  const t = useT()
  const projects = useWorkspace(selectProjects)
  const activeProjectId = useWorkspace(selectActiveProjectId)
  const sessions = useWorkspace(selectSessions)

  const [space, setSpace] = useState<SpaceId>(() => initialSpace ?? spaceFromPreference())
  const [toast, setToast] = useState<{ text: string; error: boolean } | null>(null)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [requestedView, setRequestedView] = useState<'chat' | 'board' | 'timeline' | 'merge' | 'diff' | null>(null)
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const project = projects.find((item) => item.id === activeProjectId) ?? null

  useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setPaletteOpen((open) => !open)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const changeSpace = useCallback((next: SpaceId): void => {
    setSpace(next)
    writeWorkMode(next === 'studio' ? 'dev' : 'normal')
  }, [])

  const notify = useCallback(
    (message: string): void => {
      if (toastTimer.current !== null) {
        clearTimeout(toastTimer.current)
      }
      setToast({ text: message, error: true })
      toastTimer.current = setTimeout(() => {
        setToast(null)
        toastTimer.current = null
      }, TOAST_MS)
      reportError?.(message)
    },
    [reportError]
  )

  useEffect(() => {
    return () => {
      if (toastTimer.current !== null) {
        clearTimeout(toastTimer.current)
      }
    }
  }, [])

  // The `kbd` hints in the title bar are real shortcuts, not decoration.
  useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      if (!(event.metaKey || event.ctrlKey) || event.altKey) {
        return
      }
      if (event.key === '1') {
        event.preventDefault()
        changeSpace('solo')
        return
      }
      if (event.key === '2') {
        event.preventDefault()
        changeSpace('studio')
      }
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
    }
  }, [changeSpace])

  const openSettings = useCallback((): void => {
    if (onOpenSettings !== undefined) {
      onOpenSettings()
      return
    }
    settingsStore.open('general')
  }, [onOpenSettings])

  return (
    <div className="app" data-space={space} data-testid="workspace-root">
      <Titlebar
        space={space}
        onSpaceChange={changeSpace}
        projectName={project?.name ?? ''}
        branch={branch}
        dirty={dirty}
        connectivity={connectivity}
        sources={sources}
        onOpenSettings={openSettings}
        onManageSources={onManageSources}
        onOpenPalette={() => {
          setPaletteOpen(true)
        }}
      />

      <SoloSpace
        active={space === 'solo'}
        reportError={notify}
        onOpenStudio={() => {
          changeSpace('studio')
        }}
      />
      <StudioSpace active={space === 'studio'} reportError={notify} requestedView={requestedView} />

      <CommandPalette
        open={paletteOpen}
        sessions={sessions}
        onClose={() => {
          setPaletteOpen(false)
        }}
        onSpace={(next) => {
          changeSpace(next)
        }}
        onView={(next) => {
          changeSpace('studio')
          setRequestedView(next)
        }}
        onSession={(sessionId) => {
          workspaceStore.setActiveSession(sessionId)
        }}
        onOpenSettings={onOpenSettings}
        onManageSources={onManageSources}
      />

      <div
        className={`toast${toast === null ? '' : ' on'}${toast !== null && toast.error ? ' err' : ''}`}
        role="status"
        aria-live="polite"
        data-testid="workspace-toast"
      >
        {toast === null ? null : (
          <>
            <span className="tag">{t('ws.toast.error')}</span>
            {toast.text}
          </>
        )}
      </div>
    </div>
  )
}
