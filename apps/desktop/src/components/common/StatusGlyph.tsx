/**
 * StatusGlyph (UI redesign W2) — the seven task states from §09 / analysis §7.
 *
 * The status vocabulary is fixed: 待派 / 进行中 / 阻塞 / 待审 / 打回 / 完成 / 已合并.
 * Colour alone would fail for colour-blind users, so every state also has its
 * own silhouette (dashed ring, arc, octagon, eye, back-arrow, check, merge) and
 * the visible label comes from the i18n table when `showLabel` is set.
 */

import { Check, CircleDashed, CornerUpLeft, Eye, GitMerge, Loader, Octagon } from 'lucide-react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { cn } from './cn'
import './common.css'

export type TaskStatus = 'todo' | 'running' | 'blocked' | 'review' | 'changes' | 'done' | 'merged'

const STATUS_KEY: Record<TaskStatus, MessageKey> = {
  todo: 'taskStatus.todo',
  running: 'taskStatus.running',
  blocked: 'taskStatus.blocked',
  review: 'taskStatus.review',
  changes: 'taskStatus.changes',
  done: 'taskStatus.done',
  merged: 'taskStatus.merged',
}

const STATUS_ICON: Record<TaskStatus, JSX.Element> = {
  todo: <CircleDashed aria-hidden />,
  running: <Loader aria-hidden />,
  blocked: <Octagon aria-hidden />,
  review: <Eye aria-hidden />,
  changes: <CornerUpLeft aria-hidden />,
  done: <Check aria-hidden />,
  merged: <GitMerge aria-hidden />,
}

export interface StatusGlyphProps {
  status: TaskStatus
  size?: 'sm' | 'md'
  /** Render the localized status word next to the shape. */
  showLabel?: boolean
  /** Override the accessible name (defaults to the localized status word). */
  label?: string
  className?: string
}

export function StatusGlyph({ status, size = 'sm', showLabel = false, label, className }: StatusGlyphProps): JSX.Element {
  const t = useT()
  const text = label ?? t(STATUS_KEY[status])
  return (
    <span
      className={cn('kv-st', `kv-st--${status}`, size === 'md' && 'kv-st--md', className)}
      role={showLabel ? undefined : 'img'}
      aria-label={showLabel ? undefined : text}
    >
      <span className="kv-st__icon" aria-hidden>
        {STATUS_ICON[status]}
      </span>
      {showLabel ? <span className="kv-st__label">{text}</span> : null}
    </span>
  )
}
