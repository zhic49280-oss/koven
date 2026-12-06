/**
 * S8 §19 Narrow — three simulated widths (1440 / 1200 / 820).
 *
 * Pure CSS degradation: the frame carries the design's `data-w` attribute and
 * the stylesheet hides the presence rail at 1200 and folds the project list
 * into an icon rail at 820. JS only sets the preview width and scales the
 * frame to the available space (the same thing the design page does).
 */

import { useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import './boundary.css'

export type NarrowWidth = 1440 | 1200 | 820

export const NARROW_WIDTHS: readonly NarrowWidth[] = [1440, 1200, 820]

export interface NarrowViewportBoundaryProps {
  initialWidth?: NarrowWidth
}

const PREVIEW_HEIGHT = 300

const NOTE_KEYS = {
  1440: 'boundary.narrow.note1440',
  1200: 'boundary.narrow.note1200',
  820: 'boundary.narrow.note820',
} as const

export default function NarrowViewportBoundary({
  initialWidth = 1440,
}: NarrowViewportBoundaryProps): JSX.Element {
  const t = useT()
  const [width, setWidth] = useState<NarrowWidth>(initialWidth)
  const [scale, setScale] = useState(1)
  const stageRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const stage = stageRef.current
    if (stage === null) {
      return
    }
    const recompute = (): void => {
      const available = stage.clientWidth - 16
      setScale(available > 0 && available < width ? available / width : 1)
    }
    recompute()
    if (typeof ResizeObserver === 'undefined') {
      return
    }
    const observer = new ResizeObserver(recompute)
    observer.observe(stage)
    return () => {
      observer.disconnect()
    }
  }, [width])

  return (
    <div className="kv-states-root" data-testid="narrow-boundary">
      <div className="demo">
        <h3>{t('boundary.narrow.title')}</h3>
        <div className="vp-bar" role="group" aria-label={t('boundary.narrow.simulated')}>
          <span className="mono">{t('boundary.narrow.simulated')}</span>
          {NARROW_WIDTHS.map((candidate) => (
            <button
              key={candidate}
              type="button"
              className="btn sm"
              data-vp={candidate}
              aria-pressed={width === candidate}
              aria-label={t('boundary.narrow.width', { width: candidate })}
              data-testid={`narrow-${candidate}`}
              onClick={() => {
                setWidth(candidate)
              }}
            >
              {candidate}
            </button>
          ))}
          <span className="sp" style={{ marginLeft: 'auto' }} />
          <span className="mono" data-testid="narrow-note">
            {t(NOTE_KEYS[width])}
          </span>
        </div>
        <div
          className="vp-stage"
          ref={stageRef}
          style={scale === 1 ? undefined : { height: PREVIEW_HEIGHT * scale + 16 }}
          data-testid="narrow-stage"
        >
          <div
            className="vp-frame"
            data-w={width}
            data-testid="narrow-frame"
            style={{ width, transform: scale === 1 ? undefined : `scale(${scale})` }}
          >
            <div className="vpf-nav">
              <div className="vpf-brand">
                <i />
                <b>KOVEN</b>
              </div>
              {['architect', 'researcher', 'frontend', 'backend', 'security', 'verifier'].map(
                (role, index) => (
                  <div key={role} className={`vpf-item${index === 0 ? ' on' : ''}`}>
                    <span
                      className="dot"
                      data-role={role}
                      style={index === 0 ? { background: 'var(--role-architect)' } : undefined}
                    />
                    <span />
                  </div>
                )
              )}
            </div>
            <div className="vpf-main">
              <span className="vp-rail-chip" data-testid="narrow-rail-chip">
                {t('boundary.narrow.railChip')}
              </span>
              <div className="vpf-mrow">
                <span className="p" data-role="architect" />
                <span className="c">
                  <span className="vpf-line m" />
                  <span className="vpf-line s" />
                </span>
              </div>
              <div className="vpf-card">
                <span className="vpf-line m" style={{ background: 'var(--ac-wash)' }} />
                <span className="vpf-line" />
                <span className="vpf-line s" />
              </div>
              <div className="vpf-mrow">
                <span className="p" data-role="backend" />
                <span className="c">
                  <span className="vpf-line" />
                  <span className="vpf-line s" />
                </span>
              </div>
              <div className="vpf-mrow">
                <span className="p" data-role="verifier" />
                <span className="c">
                  <span className="vpf-line m" />
                </span>
              </div>
            </div>
            <div className="vpf-rail">
              <div className="hd">
                <i
                  className="dot"
                  style={{
                    width: 5,
                    height: 5,
                    borderRadius: '50%',
                    background: 'var(--accent)',
                    display: 'inline-block',
                  }}
                />
                <span className="lbl">{t('boundary.narrow.rail', { count: 4 })}</span>
              </div>
              {['architect', 'backend', 'researcher', 'verifier'].map((role) => (
                <div key={role} className="vpf-who">
                  <span className="p" data-role={role} />
                  <span className="b">
                    <i />
                    <i />
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
        <div className="vp-legend">
          <span>
            <i style={{ background: 'var(--fg-5)' }} />
            {t('boundary.narrow.legendNav')}
          </span>
          <span>
            <i style={{ background: 'var(--accent)' }} />
            {t('boundary.narrow.legendMain')}
          </span>
          <span>
            <i style={{ background: 'var(--role-architect)' }} />
            {t('boundary.narrow.legendRole')}
          </span>
        </div>
        <div className="note">{t('boundary.narrow.note')}</div>
      </div>
    </div>
  )
}
