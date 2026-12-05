/**
 * First-run guide (UI redesign W3) — koven-states.html §14.
 *
 * Shown only while the engine is reachable and no model source is configured.
 * Three steps, skippable at any point:
 *  1. how you want to work → writes the real `workMode` preference (日常/工作室);
 *  2. connect a model source → opens the existing settings page, no fake form;
 *  3. team preset → there is no backend write endpoint for presets yet, so the
 *     only honest offer is "set it up later in the studio".
 *
 * The "done" flag is local-only (`localStorage`): the server has no onboarding
 * field and we must not pretend it does.
 */

import { useEffect, useState } from 'react'
import type { JSX } from 'react'
import { ArrowRight, Boxes, Users } from 'lucide-react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { Button, Dialog } from '@/components/common'
import type { WorkMode } from '@/components/sidebar/workMode'
import './firstRun.css'

export const FIRST_RUN_DONE_KEY = 'koven.desktop.firstRun.done'

export type FirstRunPath = 'solo' | 'studio' | 'both'

export interface FirstRunProps {
  open: boolean
  /** Real provider count from `GET /providers`. */
  providerCount: number
  /** Current space preference, used to preselect step 1. */
  mode: WorkMode
  onModeChange: (mode: WorkMode) => void
  onOpenModels: () => void
  /** Skip or finish: the host closes the guide and remembers it. */
  onClose: () => void
}

export type FirstRunStorage = Pick<Storage, 'getItem' | 'setItem'>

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
    if (done) {
      target.setItem(FIRST_RUN_DONE_KEY, 'done')
      return
    }
    target.setItem(FIRST_RUN_DONE_KEY, '')
  } catch {
    // Ignore: the guide is a local preference, not server state.
  }
}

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

const STEP_KEYS: readonly MessageKey[] = ['firstRun.step1', 'firstRun.step2', 'firstRun.step3']

const LAST_STEP = 3

export default function FirstRun({
  open,
  providerCount,
  mode,
  onModeChange,
  onOpenModels,
  onClose,
}: FirstRunProps): JSX.Element | null {
  const t = useT()
  const [step, setStep] = useState(1)
  const [path, setPath] = useState<FirstRunPath>(mode === 'dev' ? 'studio' : 'both')

  // Reopening (or closing) always starts from a clean step 1.
  useEffect(() => {
    if (!open) {
      setStep(1)
      setPath(mode === 'dev' ? 'studio' : 'both')
    }
  }, [open, mode])

  if (!open) {
    return null
  }

  const choosePath = (spec: PathSpec): void => {
    setPath(spec.id)
    // Step 1 writes the real preference right away: no "apply" later.
    onModeChange(spec.mode)
  }

  const footer = (
    <>
      <Button variant="ghost" className="kv-firstrun__skip" onClick={onClose}>
        {t('firstRun.skip')}
      </Button>
      <span className="kv-firstrun__spacer" aria-hidden="true" />
      <Button
        variant="ghost"
        disabled={step === 1}
        onClick={() => {
          setStep((current) => Math.max(1, current - 1))
        }}
      >
        {t('firstRun.back')}
      </Button>
      <Button
        variant="primary"
        data-testid="firstrun-next"
        onClick={() => {
          if (step >= LAST_STEP) {
            onClose()
            return
          }
          setStep((current) => Math.min(LAST_STEP, current + 1))
        }}
      >
        {step >= LAST_STEP ? t('firstRun.done') : t('firstRun.next')}
      </Button>
    </>
  )

  return (
    <Dialog
      open
      size="lg"
      tone="accent"
      icon={<Boxes aria-hidden />}
      title={t('firstRun.title')}
      description={t('firstRun.sub')}
      actions={footer}
      className="kv-firstrun"
      closeOnBackdrop={false}
      onClose={onClose}
    >
      <ol className="kv-firstrun__rail" aria-label={t('firstRun.title')}>
        {STEP_KEYS.map((key, index) => (
          <li
            key={key}
            className="kv-firstrun__railstep"
            data-state={index + 1 === step ? 'on' : index + 1 < step ? 'done' : 'off'}
            aria-current={index + 1 === step ? 'step' : undefined}
          >
            <b className="kv-firstrun__railnum" aria-hidden="true">
              {index + 1}
            </b>
            <span>{t(key)}</span>
          </li>
        ))}
      </ol>

      {step === 1 ? (
        <div className="kv-firstrun__pane" data-testid="firstrun-step1">
          <div className="kv-firstrun__paths">
            {PATHS.map((spec) => (
              <button
                key={spec.id}
                type="button"
                className="kv-firstrun__path"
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
          <p className="kv-firstrun__note">{t('firstRun.path.hint')}</p>
        </div>
      ) : null}

      {step === 2 ? (
        <div className="kv-firstrun__pane" data-testid="firstrun-step2">
          <p className="kv-firstrun__lead">
            {providerCount > 0
              ? t('firstRun.models.done', { count: providerCount })
              : t('firstRun.models.desc')}
          </p>
          <Button variant="primary" onClick={onOpenModels}>
            {t('firstRun.models.open')}
            <ArrowRight aria-hidden />
          </Button>
          <p className="kv-firstrun__note">{t('firstRun.models.note')}</p>
        </div>
      ) : null}

      {step === 3 ? (
        <div className="kv-firstrun__pane" data-testid="firstrun-step3">
          <div className="kv-firstrun__paths">
            <div className="kv-firstrun__path" data-path="later" aria-pressed="true">
              <b>
                <Users size={13} aria-hidden="true" /> {t('firstRun.team.later')}
              </b>
              <span>{t('firstRun.team.laterDesc')}</span>
            </div>
          </div>
          <p className="kv-firstrun__note">{t('firstRun.team.hint')}</p>
        </div>
      ) : null}
    </Dialog>
  )
}
