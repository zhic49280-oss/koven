/**
 * 团队进化提案弹窗（P4-08 / OD-07）。
 *
 * 设计取舍：
 * - **非模态**（`aria-modal="false"`、无全屏遮罩）：OD-07 明确背景工作台仍可操作，
 *   所以用固定定位的「软件更新」式浮层 + Esc/关闭按钮，不抢走焦点陷阱；
 * - **双列 Diff**：左「当前」右「提案后」，同一份 unified diff 行对齐后着色，
 *   长行不换行、整个 diff 面板横向滚动（`white-space: pre` + `overflow-x: auto`）；
 * - **错误分色**：`BASE_SHA_MISMATCH` 用黄条 + 「刷新 Diff」；`EVOLUTION_TARGET_FORBIDDEN`
 *   用红条并显示被拦截的 `target_path`；其余错误走普通说明行；
 * - 所有可见文案走 i18n，组件内不写死中文。
 */

import { useEffect, useId, useMemo } from 'react'
import type { JSX } from 'react'
import { AlertTriangle, ChevronLeft, ChevronRight, ShieldAlert, X } from 'lucide-react'
import { useI18n } from '@/i18n'
import type { Locale } from '@/i18n/types'
import type { EvolutionProposal } from '@/types/swarm'
import {
  evolutionStore,
  selectBusy,
  selectHistory,
  selectLatestApplied,
  selectLoading,
  selectOpen,
  selectPending,
  selectProblem,
  selectSelected,
  useEvolution,
} from '@/stores/evolutionStore'
import type { EvolutionProblem } from '@/stores/evolutionStore'
import { countDiff, parseUnifiedDiff, shortSha } from './diff'
import type { DiffCell } from './diff'
import './evolution.css'

function formatTime(seconds: number, locale: Locale): string {
  if (!Number.isFinite(seconds) || seconds <= 0) {
    return ''
  }
  return new Date(seconds * 1000).toLocaleString(locale === 'zh-CN' ? 'zh-CN' : 'en-US', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function statusKey(status: string): 'evolution.status.applied' | 'evolution.status.rolledBack' | 'evolution.status.pending' {
  if (status === 'applied') {
    return 'evolution.status.applied'
  }
  if (status === 'rolled_back') {
    return 'evolution.status.rolledBack'
  }
  return 'evolution.status.pending'
}

function DiffCellView({ cell }: { cell: DiffCell }): JSX.Element {
  const marker = cell.kind === 'del' ? '−' : cell.kind === 'add' ? '+' : ''
  return (
    <div className={`evo-diff__cell is-${cell.kind}`} data-kind={cell.kind}>
      <span className="evo-diff__no" aria-hidden="true">
        {cell.no === null ? '' : cell.no}
      </span>
      <span className="evo-diff__marker" aria-hidden="true">
        {marker}
      </span>
      <span className="evo-diff__code">{cell.text}</span>
    </div>
  )
}

function ProblemBanner({ problem }: { problem: EvolutionProblem }): JSX.Element | null {
  const { t } = useI18n()
  if (problem.code === 'BASE_SHA_MISMATCH') {
    return (
      <div className="evo-alert evo-alert--conflict" role="alert" data-testid="evolution-conflict">
        <AlertTriangle aria-hidden="true" className="evo-alert__icon" />
        <div className="evo-alert__main">
          <p className="evo-alert__title">{t('evolution.conflictTitle')}</p>
          <p className="evo-alert__body">{t('evolution.conflictBody')}</p>
        </div>
        <button
          type="button"
          className="kv-btn kv-btn--quiet kv-btn--sm"
          onClick={() => {
            void evolutionStore.refreshDiff()
          }}
          data-testid="evolution-refresh"
        >
          {t('evolution.refreshDiff')}
        </button>
      </div>
    )
  }
  if (problem.code === 'EVOLUTION_TARGET_FORBIDDEN') {
    return (
      <div className="evo-alert evo-alert--blocked" role="alert" data-testid="evolution-forbidden">
        <ShieldAlert aria-hidden="true" className="evo-alert__icon" />
        <div className="evo-alert__main">
          <p className="evo-alert__title">{t('evolution.forbiddenTitle')}</p>
          <p className="evo-alert__body">{t('evolution.forbiddenBody')}</p>
          {problem.targetPath !== null ? (
            <code className="evo-alert__target" data-testid="evolution-forbidden-target">
              {t('evolution.forbiddenTarget', { path: problem.targetPath })}
            </code>
          ) : null}
        </div>
      </div>
    )
  }
  return (
    <div className="evo-alert evo-alert--error" role="alert" data-testid="evolution-error">
      <AlertTriangle aria-hidden="true" className="evo-alert__icon" />
      <div className="evo-alert__main">
        <p className="evo-alert__body">{t('evolution.actionFailed', { message: problem.message })}</p>
      </div>
    </div>
  )
}

function DiffPanel({ proposal }: { proposal: EvolutionProposal }): JSX.Element {
  const { t } = useI18n()
  const rows = useMemo(() => parseUnifiedDiff(proposal.unified_diff), [proposal.unified_diff])
  const stats = useMemo(() => countDiff(rows), [rows])

  return (
    <section className="evo-diff" aria-label={t('evolution.diffAria', { path: proposal.target_path })} data-testid="evolution-diff">
      <header className="evo-diff__head">
        <span className="evo-diff__label">{t('evolution.target')}</span>
        <code className="evo-diff__path">{proposal.target_path || '—'}</code>
        <span className="evo-diff__stat">{t('evolution.diffStat', { added: stats.added, removed: stats.removed })}</span>
        <span className="evo-diff__sha" title={proposal.base_sha256}>
          {t('evolution.baseSha', { sha: shortSha(proposal.base_sha256) })}
        </span>
      </header>
      <div className="evo-diff__columns" aria-hidden="true">
        <span className="evo-diff__col-label is-del">{t('evolution.current')}</span>
        <span className="evo-diff__col-label is-add">{t('evolution.proposal')}</span>
      </div>
      <div className="evo-diff__scroll">
        <div className="evo-diff__grid">
          {rows.length === 0 ? (
            <p className="evo-diff__empty">{t('evolution.diffUnreadable')}</p>
          ) : (
            rows.map((row) =>
              row.kind === 'hunk' ? (
                <div className="evo-diff__hunk" key={row.key}>
                  {row.hunk}
                </div>
              ) : (
                <div className="evo-diff__row" key={row.key} data-kind={`${row.left.kind}/${row.right.kind}`}>
                  <DiffCellView cell={row.left} />
                  <DiffCellView cell={row.right} />
                </div>
              )
            )
          )}
        </div>
      </div>
    </section>
  )
}

export default function EvolutionDialog(): JSX.Element | null {
  const { t, locale } = useI18n()
  const open = useEvolution(selectOpen)
  const pending = useEvolution(selectPending)
  const history = useEvolution(selectHistory)
  const selected = useEvolution(selectSelected)
  const loading = useEvolution(selectLoading)
  const busy = useEvolution(selectBusy)
  const problem = useEvolution(selectProblem)
  const latestApplied = useEvolution(selectLatestApplied)
  const titleId = useId()

  useEffect(() => {
    if (!open) {
      return
    }
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        evolutionStore.close()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  if (!open) {
    return null
  }

  const index = selected === null ? 0 : pending.findIndex((item) => item.id === selected.id) + 1
  const disabled = busy !== null

  return (
    <section
      className="ds-evo"
      role="dialog"
      aria-modal="false"
      aria-labelledby={titleId}
      data-testid="evolution-dialog"
    >
      <header className="ds-evo__head">
        <div className="ds-evo__head-main">
          <div className="ds-evo__title-row">
            <h2 className="ds-evo__title" id={titleId}>
              {t('evolution.title')}
            </h2>
            {selected !== null ? (
              <span className="ds-evo__version" data-testid="evolution-version">
                {t('evolution.version', { version: selected.version ?? 1 })}
              </span>
            ) : null}
          </div>
          <p className="ds-evo__sub">{t('evolution.ruleNote')}</p>
        </div>
        <button
          type="button"
          className="ds-evo__close"
          aria-label={t('evolution.close')}
          title={t('evolution.close')}
          onClick={() => evolutionStore.close()}
        >
          <X aria-hidden="true" className="size-3.5" />
          <span>{t('evolution.later')}</span>
        </button>
      </header>

      <div className="ds-evo__body">
        {loading && selected === null ? <p className="ds-evo__muted">{t('evolution.loading')}</p> : null}

        {problem !== null ? <ProblemBanner problem={problem} /> : null}

        {selected === null ? (
          <div className="ds-evo__empty" data-testid="evolution-empty">
            <p className="ds-evo__empty-title">{t('evolution.empty')}</p>
            <p className="ds-evo__muted">
              {history.length > 0 ? t('evolution.emptyOpenHint') : t('evolution.emptyHint')}
            </p>
          </div>
        ) : (
          <>
            <div className="ds-evo__meta">
              <span className="ds-evo__meta-item">
                {t('evolution.generatedAt', { time: formatTime(selected.created_at, locale) })}
              </span>
              {pending.length > 1 ? (
                <span className="ds-evo__pager">
                  <button
                    type="button"
                    className="ds-evo__pager-btn"
                    aria-label={t('evolution.prev')}
                    title={t('evolution.prev')}
                    onClick={() => evolutionStore.step(-1)}
                  >
                    <ChevronLeft aria-hidden="true" className="size-3.5" />
                  </button>
                  <span className="ds-evo__position" data-testid="evolution-position">
                    {t('evolution.position', { index, total: pending.length })}
                  </span>
                  <button
                    type="button"
                    className="ds-evo__pager-btn"
                    aria-label={t('evolution.next')}
                    title={t('evolution.next')}
                    onClick={() => evolutionStore.step(1)}
                  >
                    <ChevronRight aria-hidden="true" className="size-3.5" />
                  </button>
                </span>
              ) : null}
            </div>

            {selected.summary !== undefined || selected.risk_note !== undefined ? (
              <div className="ds-evo__notes">
                {(selected.summary ?? '').length > 0 ? (
                  <div className="ds-evo__note">
                    <span className="ds-evo__note-label">{t('evolution.summary')}</span>
                    <span className="ds-evo__note-body">{selected.summary}</span>
                  </div>
                ) : null}
                {(selected.risk_note ?? '').length > 0 ? (
                  <div className="ds-evo__note">
                    <span className="ds-evo__note-label">{t('evolution.risk')}</span>
                    <span className="ds-evo__note-body">{selected.risk_note}</span>
                  </div>
                ) : null}
              </div>
            ) : null}

            <DiffPanel proposal={selected} />
          </>
        )}

        <div className="ds-evo__actions">
          <button
            type="button"
            className="kv-btn kv-btn--primary kv-btn--sm"
            disabled={disabled || selected === null}
            onClick={() => {
              void evolutionStore.apply()
            }}
            data-testid="evolution-apply"
          >
            {busy === 'apply' ? t('evolution.applying') : t('evolution.apply')}
          </button>
          <button
            type="button"
            className="kv-btn kv-btn--quiet kv-btn--sm"
            disabled={disabled || selected === null}
            onClick={() => {
              void evolutionStore.dismiss()
            }}
            data-testid="evolution-dismiss"
          >
            {t('evolution.dismiss')}
          </button>
          <button
            type="button"
            className="kv-btn kv-btn--quiet kv-btn--sm"
            disabled={disabled || latestApplied === null}
            onClick={() => {
              void evolutionStore.rollback()
            }}
            data-testid="evolution-rollback"
          >
            {t('evolution.rollback')}
          </button>
        </div>

        <section className="ds-evo__history" aria-label={t('evolution.history')}>
          <div className="ds-evo__history-head">
            <span className="ds-evo__history-label">{t('evolution.history')}</span>
            <span className="ds-evo__history-count">{history.length}</span>
          </div>
          {history.length === 0 ? (
            <p className="ds-evo__muted">{t('evolution.historyEmpty')}</p>
          ) : (
            <ul className="ds-evo__history-list">
              {history.map((item) => (
                <li className="ds-evo__history-row" key={item.id}>
                  <span className="ds-evo__history-version">
                    {t('evolution.version', { version: item.version ?? 1 })}
                  </span>
                  <span className="ds-evo__history-time">
                    {formatTime(item.applied_at ?? item.created_at, locale)}
                  </span>
                  <span
                    className={`ds-evo__history-status is-${item.status ?? 'pending'}`}
                    data-testid={`evolution-history-${item.id}`}
                  >
                    {t(statusKey(item.status ?? 'pending'))}
                  </span>
                  {item.status === 'applied' ? (
                    <button
                      type="button"
                      className="kv-btn kv-btn--quiet kv-btn--sm"
                      disabled={disabled}
                      onClick={() => {
                        void evolutionStore.rollback(item.id)
                      }}
                      aria-label={t('evolution.historyRollback', { version: item.version ?? 1 })}
                    >
                      {t('evolution.rollback')}
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <footer className="ds-evo__safety">
        <ShieldAlert aria-hidden="true" className="size-3" />
        <span>{t('evolution.safety')}</span>
      </footer>
    </section>
  )
}

/** 应用/忽略/回滚成功后的轻提示；与弹窗分离，弹窗收起后仍能显示。 */
export function EvolutionToast(): JSX.Element | null {
  const { t } = useI18n()
  const notice = useEvolution((current) => current.notice)
  if (notice === null) {
    return null
  }
  const message =
    notice.code === 'applied'
      ? t('evolution.toastApplied')
      : notice.code === 'dismissed'
        ? t('evolution.toastDismissed')
        : t('evolution.toastRolledBack')
  return (
    <div className="ds-evo-toast" role="status" aria-live="polite" data-testid="evolution-toast">
      {message}
    </div>
  )
}
