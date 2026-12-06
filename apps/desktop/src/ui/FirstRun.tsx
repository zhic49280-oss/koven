/**
 * First-run guide — `docs/ui-redesign/koven-states.html` §14 (`.kv-states-root`).
 *
 * Three steps, skippable at any point, and every step is backed by something real:
 *
 * 1. 工作方式 → writes the real `workMode` preference (`sidebar/workMode.ts`);
 * 2. 模型 → shows the real `GET /providers` count and opens the settings models screen.
 *    There is no fake inline key form: the one place a key can be stored is settings;
 * 3. 团队 → lists the real `GET /team-presets` rows and applies the chosen one through
 *    `POST /team-presets/{id}/apply`. When the engine has no presets (or no model
 *    source yet) the only honest offer is "稍后自建" — nothing is invented.
 *
 * The "seen it" flag is local-only (`localStorage`): the server has no onboarding
 * field and this component must not pretend it does.
 *
 * Structure/classes come from the design; `ui/design/states.scoped.css` is the
 * design's own `<style>` scoped to `.kv-states-root`.
 */

import { Fragment, useCallback, useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { WorkMode } from '@/components/sidebar/workMode'
import { useSettings } from '@/stores/settingsStore'
import { applyTeamPreset, fetchTeamPresets } from '@/ui/settingsApi'
import type { TeamPresetRecord } from '@/ui/settingsApi'
import './design/states.scoped.css'

export const FIRST_RUN_DONE_KEY = 'koven.desktop.firstRun.done'

export type FirstRunPath = 'solo' | 'studio' | 'both'

export interface FirstRunProps {
  /** Render the guide; the host decides from the real provider count. */
  open: boolean
  /** Real `GET /providers` length. */
  providerCount: number
  /** Current space preference, used to preselect step 1. */
  mode: WorkMode
  /** Persist the choice (`workMode` preference). */
  onModeChange: (mode: WorkMode) => void
  /** Open settings → models, where a real provider/key is added. */
  onOpenModels: () => void
  /** Skip, finish or Esc: the host remembers it and unmounts the guide. */
  onClose: () => void
}

export type FirstRunStorage = Pick<Storage, 'getItem' | 'setItem'>

const LAST_STEP = 3

const STEP_KEYS: readonly MessageKey[] = ['firstRun.step1', 'firstRun.step2', 'firstRun.step3']

interface PathSpec {
  id: FirstRunPath
  mode: WorkMode
  labelKey: MessageKey
  descKey: MessageKey
}

const PATHS: readonly PathSpec[] = [
  { id: 'solo', mode: 'normal', labelKey: 'firstRun.path.solo', descKey: 'firstRun.path.soloDesc' },
  { id: 'studio', mode: 'dev', labelKey: 'firstRun.path.studio', descKey: 'firstRun.path.studioDesc' },
  { id: 'both', mode: 'normal', labelKey: 'firstRun.path.both', descKey: 'firstRun.path.bothDesc' },
]

/** The "later" card never writes anything; it is the default, honest choice. */
const TEAM_LATER = 'later'

type PresetState =
  | { status: 'loading'; items: TeamPresetRecord[] }
  | { status: 'ready'; items: TeamPresetRecord[] }
  | { status: 'failed'; items: TeamPresetRecord[] }

function browserStorage(): FirstRunStorage | null {
  if (typeof window === 'undefined') {
    return null
  }
  try {
    return window.localStorage
  } catch {
    return null
  }
}

/** `true` once the user finished or skipped the guide on this machine. */
export function readFirstRunDone(target: FirstRunStorage | null = browserStorage()): boolean {
  if (target === null) {
    return false
  }
  try {
    return target.getItem(FIRST_RUN_DONE_KEY) === 'done'
  } catch {
    return false
  }
}

/** Never throws: a full/unavailable storage must not block onboarding. */
export function writeFirstRunDone(
  done = true,
  target: FirstRunStorage | null = browserStorage()
): void {
  if (target === null) {
    return
  }
  try {
    target.setItem(FIRST_RUN_DONE_KEY, done ? 'done' : '')
  } catch {
    // Ignore: the guide is a local preference, not server state.
  }
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

export default function FirstRun({
  open,
  providerCount,
  mode,
  onModeChange,
  onOpenModels,
  onClose,
}: FirstRunProps): JSX.Element | null {
  const t = useT()
  const settings = useSettings()

  const dialogRef = useRef<HTMLDialogElement | null>(null)
  const [step, setStep] = useState(1)
  const [path, setPath] = useState<FirstRunPath>(mode === 'dev' ? 'studio' : 'both')
  const [team, setTeam] = useState<string>(TEAM_LATER)
  const [presets, setPresets] = useState<PresetState>({ status: 'loading', items: [] })
  const [applying, setApplying] = useState(false)
  const [applyError, setApplyError] = useState<string | null>(null)

  // Settings is a full-screen overlay; a modal dialog lives in the top layer and
  // would cover it, so the guide steps aside (its state survives: only the
  // render output changes, the component stays mounted by the host).
  const visible = open && !settings.open

  // Real presets, read once per open. A failure is not an error banner: the
  // "稍后自建" card stays and the step says so.
  useEffect(() => {
    if (!visible) {
      return
    }
    const controller = new AbortController()
    setPresets({ status: 'loading', items: [] })
    void (async () => {
      try {
        const items = await fetchTeamPresets(controller.signal)
        if (!controller.signal.aborted) {
          setPresets({ status: 'ready', items })
        }
      } catch {
        if (!controller.signal.aborted) {
          setPresets({ status: 'failed', items: [] })
        }
      }
    })()
    return () => {
      controller.abort()
    }
  }, [visible])

  // The design opens §14 with `dialog.showModal()`; keep the same element so the
  // backdrop, Esc handling and top-layer stacking stay the design's.
  useEffect(() => {
    if (!visible) {
      return
    }
    const dialog = dialogRef.current
    if (dialog === null) {
      return
    }
    if (typeof dialog.showModal === 'function') {
      if (!dialog.open) {
        dialog.showModal()
      }
      return
    }
    // jsdom/older runtimes: fall back to the plain `open` attribute.
    dialog.setAttribute('open', '')
  }, [visible])

  const choosePath = useCallback(
    (spec: PathSpec): void => {
      setPath(spec.id)
      // Step 1 writes the real preference right away: no "apply" later.
      onModeChange(spec.mode)
    },
    [onModeChange]
  )

  const finish = useCallback((): void => {
    if (applying) {
      return
    }
    if (team === TEAM_LATER) {
      onClose()
      return
    }
    setApplying(true)
    setApplyError(null)
    void (async () => {
      try {
        await applyTeamPreset(team)
        setApplying(false)
        onClose()
      } catch (error) {
        setApplying(false)
        setApplyError(errorText(error))
      }
    })()
  }, [applying, onClose, team])

  if (!visible) {
    return null
  }

  const presetsReady = presets.status === 'ready' && presets.items.length > 0

  return (
    <div className="kv-states-root" data-testid="firstrun-root">
      <dialog
        ref={dialogRef}
        className="wide"
        aria-labelledby="onbTitle"
        data-testid="firstrun-dialog"
        onCancel={(event) => {
          event.preventDefault()
          onClose()
        }}
      >
        <div className="dlg-top accent" />
        <div className="dlg-head">
          <span className="dlg-ico accent">
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7">
              <path d="M4 15V8l6-4 6 4v7" />
              <path d="M8 15v-4h4v4" />
            </svg>
          </span>
          <div>
            <h2 id="onbTitle">{t('firstRun.title')}</h2>
            <div className="sub">{t('firstRun.sub')}</div>
          </div>
          <button type="button" className="x" aria-label={t('common.close')} onClick={onClose}>
            <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8">
              <path d="M4 4l8 8M12 4l-8 8" />
            </svg>
          </button>
        </div>

        <div className="dlg-body">
          <div className="onb-steps" data-testid="firstrun-steps">
            {STEP_KEYS.map((key, index) => {
              const position = index + 1
              const state = position === step ? ' on' : position < step ? ' done' : ''
              return (
                <Fragment key={key}>
                  {index > 0 ? <span className="ln" /> : null}
                  <span className={`s${state}`}>
                    <b>{position}</b>
                    {t(key)}
                  </span>
                </Fragment>
              )
            })}
          </div>

          <div className="onb-pane" data-pane="1" hidden={step !== 1} data-testid="firstrun-step1">
            <div className="pathgrid">
              {PATHS.map((spec) => (
                <button
                  key={spec.id}
                  type="button"
                  className="pathcard"
                  data-path={spec.id}
                  aria-pressed={path === spec.id}
                  onClick={() => {
                    choosePath(spec)
                  }}
                >
                  <b>{t(spec.labelKey)}</b>
                  <span>{t(spec.descKey)}</span>
                </button>
              ))}
            </div>
            <p className="tight">{t('firstRun.path.hint')}</p>
          </div>

          <div className="onb-pane" data-pane="2" hidden={step !== 2} data-testid="firstrun-step2">
            <p className="tight">
              {providerCount > 0
                ? t('firstRun.models.done', { count: providerCount })
                : t('firstRun.models.desc')}
            </p>
            <div className="row">
              <button type="button" className="btn pri" data-testid="firstrun-open-models" onClick={onOpenModels}>
                {t('firstRun.models.open')}
              </button>
            </div>
            <p className="hint">{t('firstRun.models.note')}</p>
          </div>

          <div className="onb-pane" data-pane="3" hidden={step !== 3} data-testid="firstrun-step3">
            {presetsReady ? (
              <div className="pathgrid" data-testid="firstrun-presets">
                {presets.items.map((preset) => (
                  <button
                    key={preset.id}
                    type="button"
                    className="pathcard"
                    data-team={preset.id}
                    aria-pressed={team === preset.id}
                    disabled={providerCount === 0}
                    onClick={() => {
                      setTeam(preset.id)
                      setApplyError(null)
                    }}
                  >
                    <b>{preset.name}</b>
                    <span>{preset.description}</span>
                  </button>
                ))}
                <button
                  type="button"
                  className="pathcard"
                  data-team={TEAM_LATER}
                  aria-pressed={team === TEAM_LATER}
                  onClick={() => {
                    setTeam(TEAM_LATER)
                    setApplyError(null)
                  }}
                >
                  <b>{t('firstRun.team.later')}</b>
                  <span>{t('firstRun.team.laterDesc')}</span>
                </button>
              </div>
            ) : (
              <div className="pathgrid">
                <button
                  type="button"
                  className="pathcard"
                  data-team={TEAM_LATER}
                  aria-pressed="true"
                  onClick={() => {
                    setTeam(TEAM_LATER)
                  }}
                >
                  <b>{t('firstRun.team.later')}</b>
                  <span>{t('firstRun.team.laterDesc')}</span>
                </button>
              </div>
            )}

            {presets.status === 'loading' ? (
              <p className="hint" data-testid="firstrun-presets-loading">
                {t('firstRun.team.loading')}
              </p>
            ) : null}
            {presets.status === 'failed' ? (
              <p className="hint" data-testid="firstrun-presets-unavailable">
                {t('firstRun.team.unavailable')}
              </p>
            ) : null}
            {presetsReady && providerCount === 0 ? (
              <p className="hint" data-testid="firstrun-presets-need-models">
                {t('firstRun.team.needModels')}
              </p>
            ) : null}
            {applyError !== null ? (
              <div className="warnbox" role="alert" data-testid="firstrun-preset-error">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7">
                  <path d="M8 2.6 14 13H2z" />
                  <path d="M8 6.6v3M8 11.4h.01" />
                </svg>
                <span>{t('firstRun.team.applyFailed', { message: applyError })}</span>
              </div>
            ) : null}
            <p className="tight">{t('firstRun.team.hint')}</p>
          </div>
        </div>

        <div className="dlg-foot">
          <button type="button" className="btn ghost" data-testid="firstrun-skip" onClick={onClose}>
            {t('firstRun.skip')}
          </button>
          <span className="spacer" />
          <button
            type="button"
            className="btn ghost"
            data-testid="firstrun-back"
            disabled={step === 1 || applying}
            onClick={() => {
              setStep((current) => Math.max(1, current - 1))
            }}
          >
            {t('firstRun.back')}
          </button>
          <button
            type="button"
            className="btn pri"
            data-testid="firstrun-next"
            disabled={applying}
            onClick={() => {
              if (step < LAST_STEP) {
                setStep(step + 1)
                return
              }
              finish()
            }}
          >
            {applying
              ? t('firstRun.team.applying')
              : step === LAST_STEP
                ? t('firstRun.done')
                : t('firstRun.next')}
          </button>
        </div>
      </dialog>
    </div>
  )
}
