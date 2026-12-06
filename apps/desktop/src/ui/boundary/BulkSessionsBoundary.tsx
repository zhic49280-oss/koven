/**
 * S8 §18 Bulk — multi-select list, sequential bulk actions.
 *
 * There is no bulk endpoint: archiving and deleting go through the per-session
 * routes (`PATCH /sessions/{id}` archived, `DELETE /sessions/{id}`) one by one.
 * A failure keeps the row and reports it; the widget never reports success for
 * a session that was not actually processed.
 *
 * Running sessions are visible but not selectable (design §18 rule: "全选只选
 * 可删的项；运行中的不算已选"), so the destructive action can never target one.
 */

import { useCallback, useEffect, useState } from 'react'
import type { JSX, KeyboardEvent } from 'react'
import { useT } from '@/i18n'
import { apiRequest } from '@/api/client'
import { errorText } from './util'
import './boundary.css'

export interface BulkSessionItem {
  id: string
  title: string
  meta: string
  running?: boolean
}

export type BulkActionFn = (id: string) => Promise<void>

export interface BulkSessionsBoundaryProps {
  items?: BulkSessionItem[]
  /** Injectable for tests; defaults to the real per-session DELETE. */
  deleteOne?: BulkActionFn
  /** Injectable for tests; defaults to the real per-session PATCH. */
  archiveOne?: BulkActionFn
  /**
   * `widget` (default) = the standalone demo card with its own 「多选」 entry.
   * `nav` = hosted inside the session nav: no demo chrome, starts in select
   * mode, and reports every finished id so the host can drop its own row.
   */
  variant?: 'widget' | 'nav'
  /** Start already selecting (the nav host owns the toggle). */
  initialSelecting?: boolean
  /** Called when select mode ends (取消 / Escape / all rows processed). */
  onExit?: () => void
  /** One id really finished (its request resolved); the host updates its store. */
  onProcessed?: (id: string, action: 'delete' | 'archive') => void
}

async function defaultDeleteOne(id: string): Promise<void> {
  await apiRequest<unknown>({ method: 'DELETE', path: `/sessions/${encodeURIComponent(id)}` })
}

async function defaultArchiveOne(id: string): Promise<void> {
  await apiRequest<unknown>({
    method: 'PATCH',
    path: `/sessions/${encodeURIComponent(id)}`,
    body: { archived: true },
  })
}

const CONFIRM_THRESHOLD = 3

export default function BulkSessionsBoundary({
  items = [],
  deleteOne = defaultDeleteOne,
  archiveOne = defaultArchiveOne,
  variant = 'widget',
  initialSelecting = false,
  onExit,
  onProcessed,
}: BulkSessionsBoundaryProps): JSX.Element {
  const t = useT()
  const nav = variant === 'nav'
  const [rows, setRows] = useState<BulkSessionItem[]>(items)
  const [selecting, setSelecting] = useState(initialSelecting)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [confirming, setConfirming] = useState(false)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    setRows(items)
  }, [items])

  const runningCount = rows.filter((row) => row.running === true).length
  const selectedIds = Array.from(selected)
  const selectingMode = nav || selecting

  const exitSelecting = useCallback((): void => {
    setSelecting(false)
    setSelected(new Set())
    setConfirming(false)
    onExit?.()
  }, [onExit])

  const toggle = useCallback(
    (row: BulkSessionItem): void => {
      if (!selectingMode || working || row.running === true) {
        return
      }
      setConfirming(false)
      setSelected((current) => {
        const next = new Set(current)
        if (next.has(row.id)) {
          next.delete(row.id)
        } else {
          next.add(row.id)
        }
        return next
      })
    },
    [selectingMode, working]
  )

  const runDelete = useCallback(
    async (ids: string[]): Promise<void> => {
      if (ids.length === 0 || working) {
        return
      }
      setWorking(true)
      setError('')
      setNotice('')
      setConfirming(false)
      const failed: string[] = []
      let firstError = ''
      for (const id of ids) {
        try {
          await deleteOne(id)
          setRows((current) => current.filter((row) => row.id !== id))
          setSelected((current) => {
            const next = new Set(current)
            next.delete(id)
            return next
          })
          onProcessed?.(id, 'delete')
        } catch (cause) {
          failed.push(id)
          if (firstError.length === 0) {
            firstError = errorText(cause)
          }
        }
      }
      setWorking(false)
      if (failed.length > 0) {
        setError(t('boundary.bulk.failed', { count: failed.length, message: firstError }))
        setSelected(new Set(failed))
        return
      }
      setSelected(new Set())
      setSelecting(false)
      setNotice(t('boundary.bulk.deleted', { count: ids.length }))
      onExit?.()
    },
    [deleteOne, onExit, onProcessed, t, working]
  )

  const runArchive = useCallback(
    async (ids: string[]): Promise<void> => {
      if (ids.length === 0 || working) {
        return
      }
      setWorking(true)
      setError('')
      setNotice('')
      const failed: string[] = []
      let firstError = ''
      for (const id of ids) {
        try {
          await archiveOne(id)
          setRows((current) => current.filter((row) => row.id !== id))
          setSelected((current) => {
            const next = new Set(current)
            next.delete(id)
            return next
          })
          onProcessed?.(id, 'archive')
        } catch (cause) {
          failed.push(id)
          if (firstError.length === 0) {
            firstError = errorText(cause)
          }
        }
      }
      setWorking(false)
      if (failed.length > 0) {
        setError(t('boundary.bulk.failed', { count: failed.length, message: firstError }))
        setSelected(new Set(failed))
        return
      }
      setSelected(new Set())
      setSelecting(false)
      setNotice(t('boundary.bulk.archived', { count: ids.length }))
      onExit?.()
    },
    [archiveOne, onExit, onProcessed, t, working]
  )

  const requestDelete = useCallback((): void => {
    const ids = Array.from(selected)
    if (ids.length === 0) {
      return
    }
    if (ids.length >= CONFIRM_THRESHOLD) {
      setConfirming(true)
      return
    }
    void runDelete(ids)
  }, [runDelete, selected])

  const onKeyDown = useCallback(
    (event: KeyboardEvent<HTMLDivElement>): void => {
      if (event.key === 'Escape' && (selectingMode || confirming)) {
        event.stopPropagation()
        exitSelecting()
      }
    },
    [confirming, exitSelecting, selectingMode]
  )

  const enterButton = (
    <div className="bulkhead">
      <button
        type="button"
        className="btn sm"
        data-testid="bulk-enter"
        disabled={rows.length === 0}
        onClick={() => {
          setSelecting(true)
        }}
      >
        {t('boundary.bulk.enter')}
      </button>
    </div>
  )

  const bar = (
    <div className="bulkbar on" data-testid="bulk-bar">
      <span className="cnt" data-testid="bulk-count">
        {t('boundary.bulk.selected', { count: selectedIds.length })}
      </span>
      <span className="sp" />
      <button
        type="button"
        className="btn"
        data-testid="bulk-archive"
        disabled={selectedIds.length === 0 || working}
        onClick={() => {
          void runArchive(selectedIds)
        }}
      >
        {t('boundary.bulk.archive')}
      </button>
      <button
        type="button"
        className="btn danger"
        data-testid="bulk-delete"
        disabled={selectedIds.length === 0 || working}
        onClick={requestDelete}
      >
        {t('boundary.bulk.delete')}
      </button>
      <button
        type="button"
        className="btn ghost"
        data-testid="bulk-cancel"
        disabled={working}
        onClick={exitSelecting}
      >
        {t('boundary.bulk.cancel')}
      </button>
    </div>
  )

  const body = (
    <>
      {selectingMode ? bar : enterButton}

      {runningCount > 0 ? (
        <p className="hint" data-testid="bulk-running-hint">
          {t('boundary.bulk.runningHint', { count: runningCount })}
        </p>
      ) : null}

      {confirming ? (
        <div className="warnbox bulkconfirm" role="alertdialog" aria-label={t('boundary.bulk.confirmTitle', { count: selectedIds.length })} data-testid="bulk-confirm">
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7">
            <path d="M8 2.6 14 13H2z" />
            <path d="M8 6.6v3M8 11.4h.01" />
          </svg>
          <div>
            <b>{t('boundary.bulk.confirmTitle', { count: selectedIds.length })}</b>
            <div>{t('boundary.bulk.confirmBody')}</div>
            <div className="row">
              <button
                type="button"
                className="btn sm danger"
                data-testid="bulk-confirm-yes"
                disabled={working}
                onClick={() => {
                  void runDelete(selectedIds)
                }}
              >
                {t('boundary.bulk.confirm')}
              </button>
              <button
                type="button"
                className="btn sm ghost"
                data-testid="bulk-confirm-no"
                onClick={() => {
                  setConfirming(false)
                }}
              >
                {t('boundary.bulk.back')}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {working ? (
        <p className="hint" data-testid="bulk-working">
          {t('boundary.bulk.working')}
        </p>
      ) : null}
      {error.length > 0 ? (
        <div className="inline-err" data-testid="bulk-error">
          {error}
        </div>
      ) : null}
      {notice.length > 0 ? (
        <p className="hint ok" data-testid="bulk-notice">
          {notice}
        </p>
      ) : null}

      <div className={`mslist${selectingMode ? ' selecting' : ''}`} data-testid="bulk-list">
        {rows.map((row) => {
          const isSelected = selected.has(row.id)
          return (
            <button
              key={row.id}
              type="button"
              className={`msrow${isSelected ? ' on' : ''}${row.running === true ? ' dim' : ''}`}
              data-sel
              data-running={row.running === true ? '' : undefined}
              aria-pressed={isSelected}
              aria-disabled={row.running === true}
              data-testid={`bulk-row-${row.id}`}
              onClick={() => {
                toggle(row)
              }}
            >
              <span className="cbx">
                <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2.4">
                  <path d="M3 8.5 6.5 12 13 4.5" />
                </svg>
              </span>
              <span className="t">
                {row.title}
                {row.running === true ? ` · ${t('boundary.bulk.running')}` : ''}
              </span>
              <span className="m">{row.meta}</span>
            </button>
          )
        })}
        {rows.length === 0 ? (
          <p className="hint" data-testid="bulk-empty">
            {t('boundary.bulk.empty')}
          </p>
        ) : null}
      </div>
    </>
  )

  // Hosted in the session nav: no demo card, no second 「多选」 entry.
  if (nav) {
    return (
      <div className="kv-states-root bulk-nav" data-testid="bulk-boundary" onKeyDown={onKeyDown}>
        {body}
      </div>
    )
  }

  return (
    <div className="kv-states-root" data-testid="bulk-boundary" onKeyDown={onKeyDown}>
      <div className="demo">
        <h3>{t('boundary.bulk.title')}</h3>
        {body}
        <div className="note">{t('boundary.bulk.note')}</div>
      </div>
    </div>
  )
}
