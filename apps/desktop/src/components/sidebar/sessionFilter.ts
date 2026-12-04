/**
 * Sidebar session filters (BACKLOG B-A1): all / in-progress / blocked.
 *
 * Pure helpers so the counts and the filtered list are computed from real
 * session data only — no placeholders, no optimistic numbers. Archived
 * sessions never reach these helpers (they live in their own collapsed area).
 */

import type { SwarmSession } from '@/types/swarm'

export type SessionFilter = 'all' | 'active' | 'blocked'

export const SESSION_FILTERS: SessionFilter[] = ['all', 'active', 'blocked']

/**
 * Statuses that count as "in progress".
 * `blocked` is deliberately excluded: it has its own chip, otherwise the two
 * chips would overlap and the numbers would not add up. `done`/`idle` are
 * finished or waiting, so they only show under "all".
 */
const ACTIVE_STATUSES: ReadonlySet<string> = new Set([
  'live',
  'running',
  'planning',
  'active',
  'paused',
])

/** Missing status behaves like `idle` (see `sessionStatus`), i.e. not running. */
export function isSessionInProgress(status: string | undefined): boolean {
  if (status === undefined || status.length === 0) {
    return false
  }
  return ACTIVE_STATUSES.has(status)
}

export function isSessionBlocked(status: string | undefined): boolean {
  return status === 'blocked'
}

export interface SessionFilterCounts {
  all: number
  active: number
  blocked: number
}

/** Real counts straight from the sessions array; no archived rows. */
export function sessionFilterCounts(sessions: SwarmSession[]): SessionFilterCounts {
  let active = 0
  let blocked = 0
  for (const session of sessions) {
    if (isSessionBlocked(session.status)) {
      blocked += 1
    } else if (isSessionInProgress(session.status)) {
      active += 1
    }
  }
  return { all: sessions.length, active, blocked }
}

export function applySessionFilter(
  sessions: SwarmSession[],
  filter: SessionFilter
): SwarmSession[] {
  if (filter === 'all') {
    return sessions
  }
  if (filter === 'blocked') {
    return sessions.filter((session) => isSessionBlocked(session.status))
  }
  return sessions.filter(
    (session) => !isSessionBlocked(session.status) && isSessionInProgress(session.status)
  )
}
