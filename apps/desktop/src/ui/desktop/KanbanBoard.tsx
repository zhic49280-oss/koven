/**
 * Mini board drag & drop (§21 看板拖列).
 *
 * A drag answers three questions, per the design:
 * 1. which card is moving — the source card drops to 34% opacity with a dashed
 *    border, and the legend names the card;
 * 2. will the column accept it — the whole column lights up (`.drop-ok`) or
 *    turns red (`.drop-no`) before release;
 * 3. what changed — the count follows the drop, not the hover.
 *
 * "Done" refuses a card without acceptance evidence.
 *
 * Honesty rule: there is no card-status endpoint yet. Without `onMoveCard` the
 * optimistic move is undone after `rollbackMs` and the legend says the status
 * change is not wired — a drop never *looks* saved. With `onMoveCard` the same
 * optimistic move is confirmed or rolled back from the real result.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { DragEvent, JSX } from 'react'
import { useT } from '@/i18n'
import type { MessageKey, MessageVars } from '@/i18n/types'
import { useInsideStatesRoot, withStatesRoot } from './scope'
import '../design/states.scoped.css'

export const ROLLBACK_MS = 320

export type BoardColumnId = 'doing' | 'review' | 'done'

export interface BoardCard {
  id: string
  /** Short code shown above the title, e.g. `K-409`. */
  code: string
  role: string
  title: string
  column: BoardColumnId
  /** Acceptance evidence attached to the card; required to enter "done". */
  hasEvidence: boolean
}

export interface BoardMoveRequest {
  cardId: string
  from: BoardColumnId
  to: BoardColumnId
}

export type BoardMoveHandler = (request: BoardMoveRequest) => boolean | Promise<boolean>

export interface KanbanBoardProps {
  cards?: readonly BoardCard[]
  /** Real status-change call. Omitted today: the shell has no such endpoint. */
  onMoveCard?: BoardMoveHandler
  /** How long the optimistic move stays visible before it is rolled back. */
  rollbackMs?: number
}

const COLUMNS: readonly BoardColumnId[] = ['doing', 'review', 'done']

const COLUMN_LABEL: Record<BoardColumnId, MessageKey> = {
  doing: 'desktop.board.doing',
  review: 'desktop.board.review',
  done: 'desktop.board.done'
}

interface Notice {
  kind: 'ok' | 'warn' | 'err'
  key: MessageKey
  vars?: MessageVars
}

function seed(cards: readonly BoardCard[]): Record<string, BoardColumnId> {
  const next: Record<string, BoardColumnId> = {}
  for (const card of cards) {
    next[card.id] = card.column
  }
  return next
}

export function KanbanBoard({ cards = [], onMoveCard, rollbackMs = ROLLBACK_MS }: KanbanBoardProps): JSX.Element {
  const t = useT()
  const inside = useInsideStatesRoot()
  const [placement, setPlacement] = useState<Record<string, BoardColumnId>>(() => seed(cards))
  const [dragging, setDragging] = useState<{ cardId: string; from: BoardColumnId } | null>(null)
  const [hover, setHover] = useState<{ column: BoardColumnId; allowed: boolean } | null>(null)
  const [notice, setNotice] = useState<Notice | null>(null)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  // A new card tree (new snapshot) resets local placement — compare content, not
  // identity, so a host that rebuilds its array on every render does not wipe an
  // optimistic move.
  const seedSignature = cards.map((card) => `${card.id}:${card.column}`).join('\u0000')
  useEffect(() => {
    setPlacement(seed(cards))
    // eslint-disable-next-line react-hooks/exhaustive-deps -- seeded by content signature
  }, [seedSignature])

  useEffect(
    () => () => {
      if (timerRef.current !== null) {
        clearTimeout(timerRef.current)
      }
    },
    []
  )

  const byId = useMemo(() => new Map(cards.map((card) => [card.id, card])), [cards])
  const columnOf = useCallback(
    (card: BoardCard): BoardColumnId => placement[card.id] ?? card.column,
    [placement]
  )
  const inColumn = useCallback(
    (column: BoardColumnId): BoardCard[] => cards.filter((card) => columnOf(card) === column),
    [cards, columnOf]
  )

  const blocked = (card: BoardCard, column: BoardColumnId): boolean => column === 'done' && !card.hasEvidence

  const scheduleRollback = useCallback(
    (cardId: string, from: BoardColumnId) => {
      if (timerRef.current !== null) {
        clearTimeout(timerRef.current)
      }
      timerRef.current = setTimeout(() => {
        timerRef.current = null
        setPlacement((previous) => ({ ...previous, [cardId]: from }))
      }, rollbackMs)
    },
    [rollbackMs]
  )

  const onDragStart = (event: DragEvent<HTMLButtonElement>, card: BoardCard): void => {
    setDragging({ cardId: card.id, from: columnOf(card) })
    setNotice(null)
    setHover(null)
    if (event.dataTransfer !== undefined) {
      event.dataTransfer.effectAllowed = 'move'
      try {
        event.dataTransfer.setData('text/plain', card.id)
      } catch {
        // Some webviews restrict setData; the drag still works from state.
      }
    }
  }

  const onDragEnd = (): void => {
    setDragging(null)
    setHover(null)
  }

  const onDragOver = (event: DragEvent<HTMLDivElement>, column: BoardColumnId): void => {
    if (dragging === null) {
      return
    }
    event.preventDefault()
    const card = byId.get(dragging.cardId)
    const refused = card !== undefined && blocked(card, column)
    setHover({ column, allowed: !refused })
    if (event.dataTransfer !== undefined) {
      event.dataTransfer.dropEffect = refused ? 'none' : 'move'
    }
  }

  const onDragLeave = (event: DragEvent<HTMLDivElement>, column: BoardColumnId): void => {
    if (event.currentTarget.contains(event.relatedTarget as Node | null)) {
      return
    }
    setHover((previous) => (previous !== null && previous.column === column ? null : previous))
  }

  const onDrop = (event: DragEvent<HTMLDivElement>, column: BoardColumnId): void => {
    event.preventDefault()
    const current = dragging
    setDragging(null)
    setHover(null)
    if (current === null) {
      return
    }
    const card = byId.get(current.cardId)
    if (card === undefined) {
      return
    }
    if (blocked(card, column)) {
      setNotice({ kind: 'warn', key: 'desktop.board.rejectedDoneWhy' })
      return
    }
    if (current.from === column) {
      return
    }
    setPlacement((previous) => ({ ...previous, [card.id]: column }))

    if (onMoveCard === undefined) {
      setNotice({ kind: 'warn', key: 'desktop.board.unwired' })
      scheduleRollback(card.id, current.from)
      return
    }

    void Promise.resolve(onMoveCard({ cardId: card.id, from: current.from, to: column }))
      .then((saved) => {
        if (saved) {
          setNotice({ kind: 'ok', key: 'desktop.board.moved', vars: { column: t(COLUMN_LABEL[column]) } })
          return
        }
        setNotice({ kind: 'err', key: 'desktop.board.saveFailed' })
        setPlacement((previous) => ({ ...previous, [card.id]: current.from }))
      })
      .catch(() => {
        setNotice({ kind: 'err', key: 'desktop.board.saveFailed' })
        setPlacement((previous) => ({ ...previous, [card.id]: current.from }))
      })
  }

  let status = t('desktop.board.idle')
  if (dragging !== null) {
    const card = byId.get(dragging.cardId)
    status = t('desktop.board.moving', { code: card?.code ?? dragging.cardId })
  } else if (notice !== null) {
    status = t(notice.key, notice.vars)
  }

  return withStatesRoot(
    inside,
    <div className="board" data-testid="kanban-board" data-wired={String(onMoveCard !== undefined)}>
      <div className="mini-board">
        {COLUMNS.map((column) => {
          const cardsInColumn = inColumn(column)
          const dropState =
            hover !== null && hover.column === column ? (hover.allowed ? ' drop-ok' : ' drop-no') : ''
          return (
            <div
              key={column}
              className={`mb-col${dropState}`}
              data-col={column}
              data-testid={`board-column-${column}`}
              onDragOver={(event) => onDragOver(event, column)}
              onDragLeave={(event) => onDragLeave(event, column)}
              onDrop={(event) => onDrop(event, column)}
            >
              <h4>
                {t(COLUMN_LABEL[column])}
                <span className="n" data-testid={`board-count-${column}`}>
                  {cardsInColumn.length}
                </span>
              </h4>
              {cardsInColumn.map((card) => (
                <button
                  key={card.id}
                  type="button"
                  className={`mb-card${dragging?.cardId === card.id ? ' is-drag' : ''}`}
                  draggable
                  data-card={card.id}
                  data-testid={`board-card-${card.id}`}
                  onDragStart={(event) => onDragStart(event, card)}
                  onDragEnd={onDragEnd}
                >
                  <span className="id">
                    {card.code} · {card.role}
                  </span>
                  {card.title}
                </button>
              ))}
            </div>
          )
        })}
      </div>
      <div className="mb-legend">
        <span>
          <i style={{ background: 'var(--border)' }} />
          {t('desktop.board.legend.idle')}
        </span>
        <span>
          <i style={{ background: 'var(--ac-wash)' }} />
          {t('desktop.board.legend.ok')}
        </span>
        <span>
          <i style={{ background: 'var(--dg-tint-2)' }} />
          {t('desktop.board.legend.no')}
        </span>
        <span
          id="mbMsg"
          role="status"
          aria-live="polite"
          data-testid="board-status"
          data-notice={notice?.kind ?? ''}
        >
          {status}
        </span>
      </div>
    </div>
  )
}
