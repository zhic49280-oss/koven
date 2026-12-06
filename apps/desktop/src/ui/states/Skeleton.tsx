/**
 * Loading shapes — `docs/ui-redesign/koven-states.html` §10.
 *
 * Three different waits, three different shapes (§10's own words): a skeleton
 * whose outline matches the real content, a typing cursor for streamed text, and
 * a step list for multi-step work. One spinner for all three is what the design
 * forbids.
 *
 * `useDelayedVisible` implements the design's "over 400ms before showing a
 * skeleton" rule so short reads never flash.
 */

import { useEffect, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { useT } from '@/i18n'
import './states.css'

export type SkeletonShape = 'line' | 'avatar' | 'block'

export interface SkeletonProps {
  shape?: SkeletonShape
  /** CSS width for lines/blocks (number = px). */
  width?: number | string
  height?: number | string
}

export function Skeleton({ shape = 'line', width, height }: SkeletonProps): JSX.Element {
  const style: Record<string, string | number> = {}
  if (width !== undefined) {
    style.width = width
  }
  if (height !== undefined) {
    style.height = height
  }
  if (shape === 'avatar') {
    style.width = 24
    style.height = 24
    style.borderRadius = '50%'
  }
  return <div className={`skel${shape === 'line' ? ' skel-line' : ''}`} style={style} aria-hidden="true" />
}

export interface FirstRunSkeletonProps {
  /** Line widths as percentages, exactly like the design's three lines. */
  widths?: number[]
  /** Hide the avatar row (content has no author). */
  avatar?: boolean
  testId?: string
}

/** The §10 "首启骨架": 3 text lines + one avatar row, not random grey bars. */
export function FirstRunSkeleton({ widths = [62, 88, 74], avatar = true, testId }: FirstRunSkeletonProps): JSX.Element {
  return (
    <div style={{ display: 'grid', gap: 8 }} data-testid={testId} aria-hidden="true">
      {widths.map((width) => (
        <Skeleton key={width} shape="line" width={`${width}%`} />
      ))}
      {avatar ? (
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 2 }}>
          <Skeleton shape="avatar" />
          <div style={{ flex: 1 }}>
            <Skeleton shape="line" />
          </div>
        </div>
      ) : null}
    </div>
  )
}

export interface StreamingTextProps {
  /** Text received so far; the design's cursor trails it. */
  text: string
  /** While the first token has not arrived, say what is happening instead. */
  pendingLabel?: ReactNode
  testId?: string
}

/** §10 "流式生成": real text plus the cursor; nothing renders as an empty box. */
export function StreamingText({ text, pendingLabel, testId }: StreamingTextProps): JSX.Element {
  return (
    <div
      className="stream"
      data-testid={testId}
      data-streaming={text.length === 0 ? 'true' : 'false'}
      style={{ fontSize: 12.5, lineHeight: 1.7, color: 'oklch(86% .02 258)', minHeight: 86 }}
    >
      {text.length === 0 ? pendingLabel ?? null : text}
      <span className="cur" aria-hidden="true" />
    </div>
  )
}

export type StepState = 'done' | 'now' | 'todo'

export interface StepItem {
  label: ReactNode
  state: StepState
  /** Duration / state text shown on the right (`0:12`, `运行中`, `待执行`). */
  meta?: ReactNode
}

export interface StepListProps {
  steps: StepItem[]
  testId?: string
}

/** §10 "多步任务": where it is and how many steps are left — never a percentage. */
export function StepList({ steps, testId }: StepListProps): JSX.Element {
  const t = useT()
  return (
    <div className="steps" data-testid={testId}>
      {steps.map((step, index) => (
        <div key={index} className={`step${step.state === 'now' ? ' now' : step.state === 'done' ? ' done' : ''}`}>
          <span className="d" aria-hidden="true" />
          <span>{step.label}</span>
          <span className="t">
            {step.meta ?? (step.state === 'now' ? t('states.loading.stepNow') : t('states.loading.stepTodo'))}
          </span>
        </div>
      ))}
    </div>
  )
}

/** `true` only after `active` stayed true for `delayMs` (design: 400ms). */
export function useDelayedVisible(active: boolean, delayMs = 400): boolean {
  const [visible, setVisible] = useState(false)

  useEffect(() => {
    if (!active) {
      setVisible(false)
      return
    }
    const timer = window.setTimeout(() => {
      setVisible(true)
    }, delayMs)
    return () => {
      window.clearTimeout(timer)
    }
  }, [active, delayMs])

  return active && visible
}
