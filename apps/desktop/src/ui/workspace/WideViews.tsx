/**
 * Wide views of the studio canvas — `#view-board` / `#view-timeline` /
 * `#view-merge` / `#view-diff` from `docs/ui-redesign/koven-workspace.html`.
 *
 * The canvas keeps all four mounted and the mock's CSS shows the one matching
 * `data-view`, so switching is a state flip and never a remount.
 *
 * Honest limits (marked `data-wired="false"` in the DOM):
 * - the board has no drag-and-drop yet, so cards are not `draggable`;
 * - 改动审阅 needs a diff endpoint that this build does not have; the mock's
 *   skeleton is drawn, no line is invented.
 */

import type { JSX } from 'react'
import Portrait from './Portrait'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { roleKey } from '@/lib/chat/roles'
import { DiffReview } from '@/ui/desktop'
import type { LiveActivity, MergeQueueView, TeamCardView } from '@/stores/teamStore'
import {
  BOARD_COLUMNS,
  cardFootNote,
  cardTone,
  cardsByColumn,
  clockLabel,
  formatToolMeta,
  mergeStatusKey,
  mergeTone,
  oldestAge,
  shortId,
} from './model'

export interface BoardViewProps {
  cards: readonly TeamCardView[]
  filter: string
  onFilter: (role: string) => void
  /** Real file names of the run, shown in the kicker when known. */
  projectName: string
}

const BOARD_FILTERS: ReadonlyArray<{ id: string; labelKey: MessageKey | null }> = [
  { id: 'all', labelKey: null },
  { id: 'backend', labelKey: 'roles.backend' },
  { id: 'architect', labelKey: 'roles.architect' },
  { id: 'frontend', labelKey: 'roles.frontend' },
  { id: 'researcher', labelKey: 'roles.researcher' },
  { id: 'verifier', labelKey: 'roles.verifier' },
]

export function BoardView({ cards, filter, onFilter, projectName }: BoardViewProps): JSX.Element {
  const t = useT()
  const visible = filter === 'all' ? cards : cards.filter((card) => card.role === filter)
  const columns = cardsByColumn(visible)

  return (
    <section className="wide-view" id="view-board" aria-label={t('studio.board.aria')} data-wired="false">
      <div className="view-head">
        <div>
          <div className="kicker">
            {projectName.length > 0 ? projectName : t('app.noProject')} ·{' '}
            {t('studio.board.kicker', { count: visible.length })}
          </div>
          <h1>{t('studio.board.aria')}</h1>
        </div>
        <div className="filters">
          {BOARD_FILTERS.map((item) => (
            <button
              type="button"
              key={item.id}
              className="filter"
              aria-pressed={filter === item.id}
              data-filter={item.id}
              onClick={() => {
                onFilter(item.id)
              }}
            >
              {item.labelKey === null ? t('studio.logs.filter.all') : t(item.labelKey)}
            </button>
          ))}
        </div>
      </div>

      <div className="board-grid" data-testid="workspace-board">
        {BOARD_COLUMNS.map((column) => {
          const items = columns[column.id]
          const age = oldestAge(items)
          return (
            <div className="kanban-col" data-col={column.dom} key={column.dom}>
              <div className="col-head">
                <span>{t(column.labelKey)}</span>
                <span className="n">{items.length}</span>
                {age === null ? null : <span className="age">{age}</span>}
              </div>
              <div className="kanban">
                {items.map((card) => (
                  <button
                    type="button"
                    className={`kcard ${cardTone(card)}`}
                    key={card.id}
                    data-owner={card.role}
                    data-card-id={card.id}
                  >
                    <span className="id">
                      <i className="dot" aria-hidden="true" />
                      {shortId(card.id, 8)}
                    </span>
                    <h3>{card.title}</h3>
                    <span className="foot">
                      <Portrait role={card.role ?? 'neutral'} />
                      {t(roleKey(card.role))}
                      <span className="sep">{cardFootNote(card)}</span>
                    </span>
                  </button>
                ))}
                {items.length === 0 ? <span className="dim">{t('studio.board.empty')}</span> : null}
              </div>
            </div>
          )
        })}
      </div>
    </section>
  )
}

export interface TimelineViewProps {
  activities: readonly LiveActivity[]
}

/** One `.tl-group` per clock minute; rows keep the store's real order. */
export function TimelineView({ activities }: TimelineViewProps): JSX.Element {
  const t = useT()
  const ordered = [...activities].sort((a, b) => a.ts - b.ts)
  const groups: Array<{ key: string; clock: string; rows: LiveActivity[] }> = []
  for (const activity of ordered) {
    const clock = clockLabel(activity.ts)
    const last = groups[groups.length - 1]
    if (last !== undefined && last.clock === clock) {
      last.rows.push(activity)
    } else {
      groups.push({ key: `${clock}-${groups.length}`, clock, rows: [activity] })
    }
  }

  return (
    <section className="wide-view" id="view-timeline" aria-label={t('studio.timeline.aria')}>
      <div className="view-head">
        <div>
          <div className="kicker">{t('studio.timeline.kicker', { count: activities.length })}</div>
          <h1>{t('studio.timeline.aria')}</h1>
        </div>
      </div>
      {groups.length === 0 ? (
        <p className="dim">{t('studio.timeline.empty')}</p>
      ) : (
        <div className="timeline-day" data-testid="workspace-timeline">
          {groups.map((group) => (
            <GroupRows key={group.key} clock={group.clock} rows={group.rows} />
          ))}
        </div>
      )}
    </section>
  )
}

function GroupRows({ clock, rows }: { clock: string; rows: readonly LiveActivity[] }): JSX.Element {
  return (
    <>
      <div className="timeline-rail">{clock}</div>
      <div className="tl-group">
        <h3>{rows.length > 0 ? rows[0].tag : ''}</h3>
        {rows.map((activity) => (
          <div className="tl-row" key={activity.seq}>
            <Portrait role={activity.role ?? 'neutral'} />
            <span>
              <b>{activity.actor}</b> {activity.summary}
              <span className="meta">{formatToolMeta(activity)}</span>
            </span>
          </div>
        ))}
      </div>
    </>
  )
}

export interface MergeViewProps {
  merges: readonly MergeQueueView[]
  onReview: () => void
  onMerge: (merge: MergeQueueView) => void
  mergeDisabled: boolean
}

export function MergeView({ merges, onReview, onMerge, mergeDisabled }: MergeViewProps): JSX.Element {
  const t = useT()
  return (
    <section className="wide-view" id="view-merge" aria-label={t('studio.merge.aria')}>
      <div className="view-head">
        <div>
          <div className="kicker">{t('studio.merge.kicker', { count: merges.length })}</div>
          <h1>{t('studio.merge.aria')}</h1>
        </div>
      </div>
      {merges.length === 0 ? <p className="dim">{t('studio.merge.empty')}</p> : null}
      <div data-testid="workspace-merge">
        {merges.map((merge) => {
          const tone = mergeTone(merge)
          return (
            <div className="merge-row" key={merge.id}>
              <div className="br">
                {merge.branch}
                <small>{t('studio.merge.target', { branch: merge.targetBranch })}</small>
              </div>
              <div className="what">
                {merge.detail}
                <small>
                  {merge.conflictFiles.length === 0
                    ? t(mergeStatusKey(merge.status))
                    : t('studio.merge.conflictFiles', { count: merge.conflictFiles.length })}
                </small>
              </div>
              <div className="ver">
                <span className={`chip ${tone === 'ok' ? 'chip-ok' : 'chip-block'}`}>
                  {t(mergeStatusKey(merge.status))}
                </span>
                <button type="button" className="ghost" onClick={onReview}>
                  {t('ws.merge.review')}
                </button>
                <button
                  type="button"
                  className="ghost"
                  disabled={mergeDisabled}
                  title={mergeDisabled ? t('studio.merge.noRun') : undefined}
                  data-testid={`workspace-merge-confirm-${merge.id}`}
                  onClick={() => {
                    onMerge(merge)
                  }}
                >
                  {t('ws.merge.merge')}
                </button>
              </div>
            </div>
          )
        })}
      </div>
    </section>
  )
}

export interface DiffViewProps {
  kicker: string
  onBack: () => void
}

/**
 * 改动审阅 (§22): the section frame is the workspace's, the review body is the
 * desktop `DiffReview`. There is no diff endpoint in this build, so it gets an
 * empty file list and keeps its own empty state — no line is invented, and
 * 接受 / 拒绝 stay `data-wired="false"` until a review call really exists.
 */
export function DiffView({ kicker, onBack }: DiffViewProps): JSX.Element {
  const t = useT()
  return (
    <section
      className="wide-view"
      id="view-diff"
      aria-label={t('ws.diff.aria')}
      data-wired="false"
      data-testid="workspace-diff"
    >
      <div className="view-head">
        <div>
          <div className="kicker">{kicker}</div>
          <h1>{t('ws.diff.aria')}</h1>
        </div>
        <div className="filters">
          <button type="button" className="filter" onClick={onBack}>
            {t('ws.diff.back')}
          </button>
        </div>
      </div>
      <DiffReview files={[]} />
    </section>
  )
}
