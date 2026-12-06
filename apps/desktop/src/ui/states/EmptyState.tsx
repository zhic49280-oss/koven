/**
 * Empty states — `docs/ui-redesign/koven-states.html` §09 (`.statebox`).
 *
 * Four boxes, four different next steps. Every one says what will appear here and
 * offers exactly one action; when the host has no action yet, pass `action`
 * `undefined` and the box honestly shows nothing to click.
 */

import type { JSX, ReactNode } from 'react'
import './states.css'

export type EmptyGlyph = 'sessions' | 'team' | 'search' | 'notifications'

export interface EmptyStateProps {
  glyph: EmptyGlyph
  title: ReactNode
  description: ReactNode
  /** Design: `sm` for the primary action, `sm ghost` for secondary paths. */
  action?: {
    label: ReactNode
    onClick: () => void
    ghost?: boolean
  }
  testId?: string
}

const GLYPHS: Record<EmptyGlyph, JSX.Element> = {
  sessions: (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6">
      <path d="M3 5.5h14v9H3z" />
      <path d="M3 8.5h14" />
    </svg>
  ),
  team: (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6">
      <circle cx="7" cy="7.5" r="2.6" />
      <circle cx="13.6" cy="8.2" r="2.1" />
      <path d="M2.6 16c.6-2.6 2.4-3.9 4.6-3.9s4 1.3 4.6 3.9M12 12.4c1.7 0 3 .9 3.6 2.6" />
    </svg>
  ),
  search: (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6">
      <circle cx="9" cy="9" r="5.4" />
      <path d="m13.2 13.2 3.4 3.4" />
    </svg>
  ),
  notifications: (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6">
      <path d="M10 3a5 5 0 0 0-5 5v3.2L3.6 14h12.8L15 11.2V8a5 5 0 0 0-5-5Z" />
      <path d="M8.4 16.2a1.7 1.7 0 0 0 3.2 0" />
    </svg>
  ),
}

export default function EmptyState({ glyph, title, description, action, testId }: EmptyStateProps): JSX.Element {
  return (
    <div className="statebox" data-testid={testId} data-glyph={glyph}>
      <span className="glyph" aria-hidden="true">
        {GLYPHS[glyph]}
      </span>
      <b>{title}</b>
      <small>{description}</small>
      {action === undefined ? null : (
        <button
          type="button"
          className={`btn sm${action.ghost === true ? ' ghost' : ''}`}
          onClick={action.onClick}
        >
          {action.label}
        </button>
      )}
    </div>
  )
}
