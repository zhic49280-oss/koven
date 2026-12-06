/**
 * Status glyph — one shape *and* one colour per state, never colour alone.
 *
 * Seven states cover what the product actually shows: waiting to start, running,
 * waiting on a human, in review, done, blocked, interrupted. Shapes differ so the
 * glyph still reads in greyscale / for colour-blind users; colours are the design
 * variables (`--muted`, `--accent`, `--amber`, `--role-docs`, `--ok`, `--danger`).
 *
 * `statusGlyphOf` maps the real `CardStatus` strings (`types/swarm.ts`) and the run
 * phases the shell sees; unknown strings fall back to `pending` instead of
 * inventing a state.
 */

import type { JSX } from 'react'
import './states.css'

export type StatusKind = 'pending' | 'running' | 'waiting' | 'review' | 'done' | 'blocked' | 'interrupted'

const COLOR: Record<StatusKind, string> = {
  pending: 'var(--muted)',
  running: 'var(--accent)',
  waiting: 'var(--amber)',
  review: 'var(--role-docs)',
  done: 'var(--ok)',
  blocked: 'var(--danger)',
  interrupted: 'var(--muted)',
}

const SHAPE: Record<StatusKind, JSX.Element> = {
  pending: <circle cx="8" cy="8" r="5.4" />,
  running: (
    <>
      <circle cx="8" cy="8" r="6" opacity="0.45" />
      <circle cx="8" cy="8" r="3" fill="currentColor" stroke="none" />
    </>
  ),
  waiting: (
    <>
      <circle cx="8" cy="8" r="5.6" />
      <path d="M8 4.8V8l2.3 1.4" />
    </>
  ),
  review: <path d="M8 2.6 13.4 8 8 13.4 2.6 8Z" />,
  done: <path d="M2.6 8.4 6.2 12l7.2-8" />,
  blocked: (
    <>
      <path d="M8 2.4 14.2 13H1.8Z" />
      <path d="M8 6.2v3.2M8 11.4h.01" />
    </>
  ),
  interrupted: (
    <>
      <rect x="3.4" y="3.4" width="9.2" height="9.2" rx="1.6" />
      <path d="M6.2 8h3.6" />
    </>
  ),
}

export interface StatusGlyphProps {
  kind: StatusKind
  /** `lg` for headings / empty rows; default matches the design's 14px marks. */
  size?: 'sm' | 'lg'
  /** Accessible name; without it the glyph is decorative. */
  label?: string
  testId?: string
}

export default function StatusGlyph({ kind, size = 'sm', label, testId }: StatusGlyphProps): JSX.Element {
  return (
    <span
      className={`stg${size === 'lg' ? ' lg' : ''}`}
      style={{ color: COLOR[kind] }}
      data-status={kind}
      data-testid={testId}
      aria-label={label}
      aria-hidden={label === undefined ? 'true' : undefined}
      role={label === undefined ? undefined : 'img'}
    >
      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
        {SHAPE[kind]}
      </svg>
    </span>
  )
}

const CARD_STATUS_MAP: Record<string, StatusKind> = {
  contract: 'pending',
  queued: 'pending',
  planning: 'pending',
  developing: 'running',
  running: 'running',
  merging: 'running',
  review: 'review',
  verifying: 'review',
  awaiting_human: 'waiting',
  waiting: 'waiting',
  done: 'done',
  merged: 'done',
  completed: 'done',
  blocked: 'blocked',
  failed: 'blocked',
  rejected: 'blocked',
  interrupted: 'interrupted',
  stopped: 'interrupted',
}

/** Real status string → glyph; unknowns become `pending`, never a made-up shape. */
export function statusGlyphOf(status: string): StatusKind {
  return CARD_STATUS_MAP[status] ?? 'pending'
}

export { COLOR as STATUS_GLYPH_COLOR }
