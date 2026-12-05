/**
 * Skeleton (UI redesign W2) — loading shapes from §10.
 *
 * A skeleton must mirror the real layout instead of being a stack of random
 * grey bars: `Skeleton` renders one line/block/avatar, `SkeletonFeed` is the
 * first-run shape (avatar + two text lines per row). `delayMs` exists so callers
 * can hold the skeleton back for ~400ms and avoid a flash on fast loads.
 */

import { useEffect, useState } from 'react'
import type { CSSProperties, JSX } from 'react'
import { useT } from '@/i18n'
import { cn } from './cn'
import './common.css'

function useDelayedVisible(delayMs: number): boolean {
  const [visible, setVisible] = useState(delayMs <= 0)
  useEffect(() => {
    if (delayMs <= 0) {
      setVisible(true)
      return
    }
    setVisible(false)
    const timer = setTimeout(() => setVisible(true), delayMs)
    return () => clearTimeout(timer)
  }, [delayMs])
  return visible
}

export interface SkeletonProps {
  variant?: 'line' | 'block' | 'avatar'
  /** CSS width for lines/blocks (e.g. "62%"). */
  width?: string
  delayMs?: number
  className?: string
}

export function Skeleton({ variant = 'line', width, delayMs = 0, className }: SkeletonProps): JSX.Element | null {
  const visible = useDelayedVisible(delayMs)
  if (!visible) {
    return null
  }
  const style: CSSProperties | undefined = width ? { width } : undefined
  return <span className={cn('kv-skel', `kv-skel--${variant}`, className)} style={style} aria-hidden />
}

export interface SkeletonFeedProps {
  rows?: number
  delayMs?: number
  className?: string
}

/** First-run placeholder: same rhythm as a transcript row (avatar + two lines). */
export function SkeletonFeed({ rows = 3, delayMs = 0, className }: SkeletonFeedProps): JSX.Element {
  const t = useT()
  const visible = useDelayedVisible(delayMs)
  return (
    <div
      className={cn('kv-skel-feed', className)}
      role="status"
      aria-busy="true"
      aria-label={t('common.loading')}
    >
      {visible
        ? Array.from({ length: rows }, (_, index) => (
            <div className="kv-skel-feed__row" key={index}>
              <span className="kv-skel kv-skel--avatar" aria-hidden />
              <span className="kv-skel-feed__lines" aria-hidden>
                <span className="kv-skel kv-skel--line" style={{ width: index % 2 === 0 ? '62%' : '48%' }} />
                <span className="kv-skel kv-skel--line" style={{ width: index % 2 === 0 ? '88%' : '74%' }} />
              </span>
            </div>
          ))
        : null}
    </div>
  )
}
