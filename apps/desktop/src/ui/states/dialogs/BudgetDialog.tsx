/**
 * 07 · Budget warning — `docs/ui-redesign/koven-states.html` §07.
 *
 * There is no billing endpoint in this build, so this dialog shows **only** the
 * two real run fields the API does return: `max_run_cost_usd` and
 * `estimated_cost_usd`. When either is missing it says "未知" and skips the bar —
 * it never fills in a monthly total, a daily burn rate or a projected overrun.
 *
 * The three design routes are kept as options, but none of them has a write path
 * here, so the submit is `data-wired="false"` and disabled.
 */

import { useState } from 'react'
import type { JSX } from 'react'
import Dialog from '../Dialog'
import { useT } from '@/i18n'

export interface BudgetPayload {
  /** `run.estimated_cost_usd`; undefined = the engine did not report it. */
  usedUsd?: number
  /** `run.max_run_cost_usd`; undefined = unknown limit. */
  limitUsd?: number
}

export interface BudgetDialogProps extends BudgetPayload {
  open: boolean
  onClose: () => void
}

type BudgetRoute = 'raise' | 'downgrade' | 'pause'

function money(value: number): string {
  return value.toFixed(2)
}

export default function BudgetDialog({ open, onClose, usedUsd, limitUsd }: BudgetDialogProps): JSX.Element | null {
  const t = useT()
  const [route, setRoute] = useState<BudgetRoute>('downgrade')

  if (!open) {
    return null
  }

  const known = usedUsd !== undefined && limitUsd !== undefined && limitUsd > 0
  const percent = known ? Math.min(100, Math.round((usedUsd / limitUsd) * 100)) : null
  const remaining = known ? Math.max(0, limitUsd - usedUsd) : null

  const options: Array<{ id: BudgetRoute; title: string; desc: string }> = [
    { id: 'raise', title: t('states.budget.raise'), desc: t('states.budget.raiseDesc') },
    { id: 'downgrade', title: t('states.budget.downgrade'), desc: t('states.budget.downgradeDesc') },
    { id: 'pause', title: t('states.budget.pause'), desc: t('states.budget.pauseDesc') },
  ]

  return (
    <Dialog
      open={open}
      onClose={onClose}
      tone="warn"
      icon={
        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7">
          <path d="M3 16V9M8 16V4M13 16v-5M18 16v-8" />
        </svg>
      }
      title={percent === null ? t('states.budget.titleUnknown') : t('states.budget.title', { percent })}
      subtitle={
        known
          ? t('states.budget.sub', { limit: money(limitUsd), used: money(usedUsd) })
          : t('states.budget.subUnknown')
      }
      testId="kv-budget"
      actions={
        <>
          <button type="button" className="btn ghost" data-close="" onClick={onClose}>
            {t('states.budget.later')}
          </button>
          <button
            type="button"
            className="btn pri"
            disabled
            data-wired="false"
            data-testid="kv-budget-apply"
            title={t('states.budget.unwired')}
          >
            {t('states.budget.apply')}
          </button>
        </>
      }
    >
      <div>
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            font: '400 10.5px var(--font-mono)',
            color: 'var(--muted)',
            marginBottom: 5,
          }}
        >
          <span>
            {known ? `$${money(usedUsd)} / $${money(limitUsd)}` : t('states.budget.unknown')}
          </span>
          <span>{remaining === null ? t('states.budget.unknown') : t('states.budget.remaining', { amount: money(remaining) })}</span>
        </div>
        <div style={{ height: 6, borderRadius: 3, background: 'oklch(26% .02 261)', overflow: 'hidden' }}>
          <div
            style={{
              width: `${percent ?? 0}%`,
              height: '100%',
              background: 'linear-gradient(90deg,oklch(76% .12 80),oklch(74% .15 60))',
            }}
          />
        </div>
      </div>

      <p className="tight">{t('states.budget.intro')}</p>

      <div role="radiogroup" aria-label={t('states.budget.group')} style={{ display: 'grid', gap: 6 }}>
        {options.map((option) => (
          <button
            key={option.id}
            type="button"
            className="opt"
            role="radio"
            aria-checked={route === option.id}
            data-route={option.id}
            data-wired="false"
            onClick={() => {
              setRoute(option.id)
            }}
          >
            <span className="radio" />
            <span>
              <b>{option.title}</b>
              <small>{option.desc}</small>
            </span>
          </button>
        ))}
      </div>

      <p className="hint" data-testid="kv-unwired-note">
        {t('states.budget.unwired')}
      </p>
    </Dialog>
  )
}
