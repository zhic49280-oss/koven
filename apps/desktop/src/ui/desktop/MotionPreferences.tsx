/**
 * Reduce-motion control (§24 减少动效).
 *
 * Two sources, one effective state — exactly what the design criticises the old
 * screens for missing:
 * - the persisted preference (`koven-motion`, shared with settings/workspace);
 * - the system `prefers-reduced-motion` query, subscribed live.
 *
 * The effective value is written as `.reduce-motion` on this block's root, which
 * is the class `ui/design/states.scoped.css` keys off (1ms transitions, the
 * handoff line parks at 58%, pulses stop). Toggling therefore takes effect on
 * the very next frame — no reload.
 */

import { useEffect, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { motionSourceKey, useMotionPreference } from '../settings/motion'
import '../design/states.scoped.css'

function systemPrefersReduced(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false
  }
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

/** Re-render when the OS preference flips while the dialog stays open. */
function useSystemReduceMotion(): boolean {
  const [reduce, setReduce] = useState<boolean>(() => systemPrefersReduced())
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return
    }
    const query = window.matchMedia('(prefers-reduced-motion: reduce)')
    setReduce(query.matches)
    const onChange = (event: MediaQueryListEvent): void => setReduce(event.matches)
    query.addEventListener?.('change', onChange)
    return () => query.removeEventListener?.('change', onChange)
  }, [])
  return reduce
}

export function MotionPreferences(): JSX.Element {
  const t = useT()
  const motion = useMotionPreference()
  const systemReduce = useSystemReduceMotion()
  const reduce = motion.preference === 'reduce' ? true : motion.preference === 'full' ? false : systemReduce

  const toggle = (): void => {
    motion.setPreference(reduce ? 'full' : 'reduce')
  }

  return (
    <div
      className={`kv-states-root${reduce ? ' reduce-motion' : ''}`}
      data-testid="motion-root"
      data-reduce={String(reduce)}
    >
      <div className="row">
        <button
          type="button"
          className="mswitch"
          role="switch"
          aria-checked={reduce}
          aria-label={t('settings.v2.general.r.motion.label')}
          data-testid="motion-switch"
          onClick={toggle}
        >
          <i />
        </button>
        <span className="dim">{t('settings.v2.general.r.motion.label')}</span>
        <span className="mchip" data-testid="motion-source">
          {t(motionSourceKey(motion.preference) as MessageKey)}
        </span>
      </div>

      <div className="motion-demo">
        <div className="md-row">
          <span className="lbl">{t('desktop.motion.handoff')}</span>
          <div className="md-wire">
            <span className="md-pulse" />
            <span className="line">
              <i />
            </span>
            <span className="md-pulse" />
          </div>
        </div>
        <div className="md-row">
          <span className="lbl">{t('desktop.motion.pulse')}</span>
          <div className="md-wire">
            <span className="md-pulse" />
            <span className="mono dim">RUNNING · run 03</span>
          </div>
        </div>
        <div className="md-row">
          <span className="lbl">{t('desktop.motion.toast')}</span>
          <div className="md-toastline">
            <b />
          </div>
        </div>
      </div>
    </div>
  )
}
