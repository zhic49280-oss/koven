/**
 * Diff review (§22 改动审阅).
 *
 * Left: the changed-file list with `+/−` and a read mark. Right: the unified
 * diff as two line-number columns — exactly the design's `.diffcard` tree.
 *
 * Honesty rules:
 * - the component renders only the lines it is given; with no files it shows
 *   the empty state instead of inventing a diff;
 * - there is no diff review endpoint, so `接受` / `拒绝` carry
 *   `data-wired="false"` and, when pressed, say they are not connected instead
 *   of claiming the change was applied;
 * - `接受` stays disabled until every file is marked read (design's gate).
 */

import { useEffect, useMemo, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { useInsideStatesRoot, withStatesRoot } from './scope'
import '../design/states.scoped.css'

export type DiffLineKind = 'context' | 'add' | 'delete' | 'hunk'

export interface DiffLine {
  kind: DiffLineKind
  oldNumber: number | null
  newNumber: number | null
  text: string
}

export interface DiffFile {
  path: string
  additions: number
  deletions: number
  /** Binary files only report the size change; they cannot show lines. */
  binary?: boolean
  lines?: readonly DiffLine[]
}

export interface DiffReviewProps {
  files?: readonly DiffFile[]
  /**
   * Real review endpoints do not exist yet. Leave these out; the buttons then
   * report `data-wired="false"`. Only pass them once the calls are real.
   */
  onAccept?: (path: string) => void
  onReject?: (path: string) => void
}

const LINE_CLASS: Record<DiffLineKind, string> = {
  context: 'dl c',
  add: 'dl a',
  delete: 'dl d',
  hunk: 'dl h'
}

function lineNumbers(line: DiffLine): { old: string; next: string } {
  return {
    old: line.oldNumber === null ? '' : String(line.oldNumber),
    next: line.newNumber === null ? '' : String(line.newNumber)
  }
}

export function DiffReview({ files = [], onAccept, onReject }: DiffReviewProps): JSX.Element {
  const t = useT()
  const inside = useInsideStatesRoot()
  const [selectedPath, setSelectedPath] = useState<string | null>(files[0]?.path ?? null)
  const [read, setRead] = useState<ReadonlySet<string>>(() => new Set<string>())
  const [notice, setNotice] = useState<MessageKey | null>(null)

  // Reset read progress only when the file set itself changes — a host that
  // rebuilds its array every render must not wipe "read" marks.
  const fileSignature = files.map((file) => `${file.path}:${file.additions}:${file.deletions}`).join('\u0000')
  useEffect(() => {
    setSelectedPath(files[0]?.path ?? null)
    setRead(new Set<string>())
    setNotice(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- seeded by content signature
  }, [fileSignature])

  const selected = useMemo(
    () => files.find((file) => file.path === selectedPath) ?? null,
    [files, selectedPath]
  )
  const unread = files.length - read.size
  const allRead = files.length > 0 && unread === 0
  const acceptWired = onAccept !== undefined
  const rejectWired = onReject !== undefined

  const markRead = (path: string): void => {
    setRead((previous) => {
      if (previous.has(path)) {
        return previous
      }
      const next = new Set(previous)
      next.add(path)
      return next
    })
  }

  const accept = (): void => {
    if (!acceptWired) {
      setNotice('desktop.diff.notWired')
      return
    }
    if (selected !== null) {
      onAccept?.(selected.path)
    }
  }

  const reject = (): void => {
    if (!rejectWired) {
      setNotice('desktop.diff.notWired')
      return
    }
    if (selected !== null) {
      onReject?.(selected.path)
    }
  }

  if (files.length === 0) {
    return withStatesRoot(
      inside,
      <div className="statebox" data-testid="diff-empty">
        <span className="glyph" aria-hidden="true">
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth={1.6}>
            <rect x="2.4" y="3" width="11.2" height="10" rx="1.6" />
            <path d="M8 3v10" />
          </svg>
        </span>
        <b>{t('desktop.diff.empty')}</b>
        <small>{t('desktop.diff.emptyWhy')}</small>
      </div>
    )
  }

  return withStatesRoot(
    inside,
    <div
      className="diff-review grid"
      style={{ gridTemplateColumns: 'minmax(0,220px) minmax(0,1fr)' }}
      data-testid="diff-review"
    >
      <div className="cx-stage" aria-label={t('desktop.diff.files')}>
        {files.map((file) => (
          <button
            key={file.path}
            type="button"
            className={`cx-row${file.path === selectedPath ? ' hot' : ''}`}
            data-file={file.path}
            data-read={String(read.has(file.path))}
            onClick={() => setSelectedPath(file.path)}
          >
            <span>{file.path}</span>
            <span className="sub">
              {`+${file.additions} −${file.deletions}`}
              {read.has(file.path) ? ` · ${t('desktop.diff.readDone')}` : ''}
            </span>
          </button>
        ))}
      </div>

      {selected === null ? null : (
        <div className="diffcard" data-testid="diff-card" data-file={selected.path}>
          <div className="dh">
            <span>{selected.path}</span>
            <span className="mc">{`+${selected.additions} −${selected.deletions}`}</span>
            <span className="st">{t('desktop.diff.read', { done: read.size, total: files.length })}</span>
            <button
              type="button"
              className="btn sm ghost"
              data-testid="diff-mark-read"
              aria-pressed={read.has(selected.path)}
              onClick={() => markRead(selected.path)}
            >
              {t(read.has(selected.path) ? 'desktop.diff.readDone' : 'desktop.diff.markRead')}
            </button>
          </div>

          {selected.binary === true ? (
            <div className="dl c">
              <span className="ln" />
              <span className="ln" />
              <span className="tx">{t('desktop.diff.binary')}</span>
            </div>
          ) : (
            (selected.lines ?? []).map((line, index) => {
              const numbers = lineNumbers(line)
              return (
                <div key={`${index}-${line.kind}`} className={LINE_CLASS[line.kind]}>
                  <span className="ln">{numbers.old}</span>
                  <span className="ln">{numbers.next}</span>
                  <span className="tx">{line.text}</span>
                </div>
              )
            })
          )}

          <div className="difffoot">
            <span>{t('desktop.diff.read', { done: read.size, total: files.length })}</span>
            <span className="mc warn">{t('desktop.diff.needRead', { count: unread })}</span>
            <span className="sp" />
            <span role="status" aria-live="polite" data-testid="diff-status">
              {notice === null ? '' : t(notice)}
            </span>
            <button
              type="button"
              className="btn sm ghost"
              data-testid="diff-reject"
              data-wired={String(rejectWired)}
              onClick={reject}
            >
              {t('desktop.diff.reject')}
            </button>
            <button
              type="button"
              className="btn sm pri"
              data-testid="diff-accept"
              data-wired={String(acceptWired)}
              disabled={!allRead}
              title={allRead ? undefined : t('desktop.diff.needRead', { count: unread })}
              onClick={accept}
            >
              {t('desktop.diff.accept')}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
