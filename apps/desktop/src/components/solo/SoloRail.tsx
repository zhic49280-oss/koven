/**
 * Solo rail (64px): new chat / history / memory / settings + the local user mark.
 *
 * Icons only — every button keeps a translated `aria-label` and a tooltip, so
 * the 64px column stays usable with a screen reader. The portrait is the SVG
 * `Portrait` (never a photo asset).
 */

import type { JSX } from 'react'
import { Brain, History, Plus, Settings } from 'lucide-react'
import { useT } from '@/i18n'
import Portrait from '@/components/sprites/Portrait'
import './solo.css'

export interface SoloRailProps {
  creating: boolean
  historyOpen: boolean
  onNewSession: () => void
  onToggleHistory: () => void
  onMemory: () => void
  onSettings: () => void
  onAccount: () => void
}

export default function SoloRail({
  creating,
  historyOpen,
  onNewSession,
  onToggleHistory,
  onMemory,
  onSettings,
  onAccount,
}: SoloRailProps): JSX.Element {
  const t = useT()
  return (
    <nav className="kv-solo-rail" aria-label={t('solo.rail.aria')}>
      <button
        type="button"
        className="kv-solo-railbtn"
        data-testid="solo-new"
        aria-label={t('solo.rail.new')}
        title={t('solo.rail.new')}
        aria-busy={creating}
        disabled={creating}
        onClick={onNewSession}
      >
        <Plus aria-hidden="true" />
      </button>

      <button
        type="button"
        className="kv-solo-railbtn"
        data-testid="solo-history"
        aria-label={t('solo.rail.history')}
        title={t('solo.rail.history')}
        aria-expanded={historyOpen}
        onClick={onToggleHistory}
      >
        <History aria-hidden="true" />
      </button>

      <button
        type="button"
        className="kv-solo-railbtn"
        data-testid="solo-memory"
        aria-label={t('solo.rail.memory')}
        title={t('solo.rail.memory')}
        onClick={onMemory}
      >
        <Brain aria-hidden="true" />
      </button>

      <span className="kv-solo-railsep" aria-hidden="true" />

      <button
        type="button"
        className="kv-solo-railbtn"
        data-testid="solo-settings"
        aria-label={t('solo.rail.settings')}
        title={t('solo.rail.settings')}
        onClick={onSettings}
      >
        <Settings aria-hidden="true" />
      </button>

      <button
        type="button"
        className="kv-solo-railbtn kv-solo-me"
        data-testid="solo-me"
        aria-label={t('solo.rail.account')}
        title={t('solo.rail.account')}
        onClick={onAccount}
      >
        <Portrait role="neutral" size={40} />
      </button>
    </nav>
  )
}
