/**
 * S8 §15 Update — `docs/ui-redesign/koven-states.html` `#update`.
 *
 * The desktop has no update channel yet: there is no endpoint that reports an
 * available version, a download progress or an install result. So this widget
 * is a *presentational* boundary that takes every value from its host and
 * never invents one:
 *
 * - `version` is only rendered when the host actually has one;
 * - `downloadedBytes` / `totalBytes` are only shown when both are real;
 * - every download/install action is `disabled` + `data-wired="false"`,
 *   because nothing behind it exists in this build.
 *
 * The only wired control is the title-bar badge: it opens/closes the popover.
 */

import { useId, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import { formatBytes } from './util'
import './boundary.css'

export type UpdatePhase = 'available' | 'downloading' | 'install-failed'

export interface UpdateBoundaryProps {
  /** Which update state the host is really in (no state is assumed). */
  phase: UpdatePhase
  /** Real version string from an update source; omitted when unknown. */
  version?: string
  /** Real download progress, both required before a number is shown. */
  downloadedBytes?: number
  totalBytes?: number
}

export default function UpdateBoundary({
  phase,
  version,
  downloadedBytes,
  totalBytes,
}: UpdateBoundaryProps): JSX.Element {
  const t = useT()
  const [open, setOpen] = useState(false)
  const popId = useId()

  const badgeLabel = version ? t('boundary.update.version', { version }) : t('boundary.update.available')
  const progressKnown =
    typeof downloadedBytes === 'number' &&
    typeof totalBytes === 'number' &&
    totalBytes > 0 &&
    downloadedBytes >= 0

  const headText =
    phase === 'downloading'
      ? progressKnown
        ? t('boundary.update.downloadingProgress', {
            done: formatBytes(downloadedBytes),
            total: formatBytes(totalBytes),
          })
        : t('boundary.update.downloadingUnknown')
      : phase === 'install-failed'
        ? t('boundary.update.installFailed')
        : badgeLabel

  return (
    <div className="kv-states-root" data-testid="update-boundary">
      <div className="demo">
        <h3>
          {t('boundary.update.title')} <span className="pill">{t('boundary.update.pill')}</span>
        </h3>
        <div className="row">
          <div className="pop-wrap">
            <button
              type="button"
              className="btn"
              id="updBtn"
              aria-expanded={open}
              aria-controls={popId}
              data-testid="update-trigger"
              onClick={() => {
                setOpen((value) => !value)
              }}
            >
              <span className="badge-dot" />
              {badgeLabel}
            </button>
            <div
              className={`pop${open ? ' on' : ''}`}
              id={popId}
              role="dialog"
              aria-label={t('boundary.update.title')}
              data-testid="update-pop"
            >
              <div className="pop-head" data-testid="update-head">
                {headText}
              </div>
              <div className="pop-row">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
                  <path d="M3 8.5 6 11.5l7-7.5" />
                </svg>
                {t('boundary.update.sessionsSafe')}
              </div>
              <div className="pop-row">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
                  <circle cx="8" cy="8" r="5.6" />
                  <path d="M8 5v3.4l2 1.4" />
                </svg>
                {t('boundary.update.background')}
              </div>
              {phase === 'install-failed' ? (
                <div className="inline-err" data-testid="update-failed-hint">
                  {t('boundary.update.installFailedHint')}
                </div>
              ) : null}
              <button
                type="button"
                className="btn pop-action"
                data-testid="update-view"
                data-wired="false"
                disabled
                title={t('boundary.update.notWired')}
              >
                {t('boundary.update.view')}
              </button>
              {phase === 'available' ? null : (
                <button
                  type="button"
                  className="btn pri pop-action"
                  data-testid="update-install"
                  data-wired="false"
                  disabled
                  title={t('boundary.update.notWired')}
                >
                  {phase === 'install-failed'
                    ? t('boundary.update.retry')
                    : t('boundary.update.install')}
                </button>
              )}
            </div>
          </div>
        </div>
        <div className="note">{t('boundary.update.notWired')}</div>
      </div>
    </div>
  )
}
