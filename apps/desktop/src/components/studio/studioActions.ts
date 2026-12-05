/**
 * Studio side-effect helpers (W2).
 *
 * Two destructive / remote actions live here so they can be unit-tested with
 * injected dependencies instead of a DOM:
 * - merging a session branch (always behind an explicit confirmation);
 * - handing text to a member (must report "not delivered" honestly).
 *
 * The component owns the state and the copy; these functions only decide what
 * to call and what the honest outcome is.
 */

import { apiRequest, mergeSession } from '@/api/client'

/** Request shape used by the delete call; injectable for tests. */
export type StudioRequest = (options: {
  method: 'DELETE'
  path: string
  signal?: AbortSignal
}) => Promise<unknown>

/**
 * `DELETE /api/v1/sessions/{id}` — the backend releases locks, removes the
 * isolated working copy and then the DB row. Callers must confirm first.
 */
export async function deleteSwarmSession(
  sessionId: string,
  request: StudioRequest = (options) => apiRequest<unknown>(options)
): Promise<void> {
  await request({ method: 'DELETE', path: `/sessions/${encodeURIComponent(sessionId)}` })
}

export type MergeOutcome = 'merged' | 'cancelled' | 'no-run'

export interface MergeOptions {
  sessionId: string
  /** Current run id from the snapshot; null means there is nothing to merge yet. */
  runId: string | null
  /** Already-localized confirmation copy (branch → target). */
  message: string
  confirm: (message: string) => boolean
  /** Snapshot refresh after a successful merge. */
  reload: () => Promise<void>
  /** Test injection; production goes through `mergeSession`. */
  merge?: typeof mergeSession
}

/**
 * Confirm, merge, then refresh the snapshot. Throws the API error untouched so
 * the caller can surface it; a declined confirmation is *not* an error.
 */
export async function confirmAndMerge(options: MergeOptions): Promise<MergeOutcome> {
  if (options.runId === null || options.runId.length === 0) {
    return 'no-run'
  }
  if (!options.confirm(options.message)) {
    return 'cancelled'
  }
  const merge = options.merge ?? mergeSession
  await merge(options.sessionId, options.runId)
  await options.reload()
  return 'merged'
}

export interface SteerOptions {
  /** Already-trimmed text; empty input never reaches the network. */
  text: string
  /** Production wrapper around `steerActiveRun` (returns false when nothing is listening). */
  steer: (text: string) => Promise<boolean>
}

/**
 * Send guidance to the member drawer input. Returns false both for empty input
 * and for "no active worker accepted it" — the caller must show a failure, never
 * a fake success.
 */
export async function sendMemberSteer(options: SteerOptions): Promise<boolean> {
  const text = options.text.trim()
  if (text.length === 0) {
    return false
  }
  return options.steer(text)
}
