/**
 * Presentation helpers for the real search fallback trace (B-D4 / B-D5).
 *
 * The backend already reports which source actually returned the results and
 * what failed along the way. These helpers only shape that data for rendering:
 * no source is ever guessed, and a missing count/latency stays `null` so the
 * UI can say "unknown" instead of printing 0.
 */

import type { MessageKey } from '@/i18n/types'
import type { SearchOutcomeRecord } from '@/api/settings'

/** Stable backend error code → user-facing reason key. */
export const SEARCH_FAILURE_KEYS: Record<string, MessageKey> = {
  RATE_LIMITED: 'settings.search.fail.rateLimited',
  TIMEOUT: 'settings.search.fail.timeout',
  EMPTY_RESULTS: 'settings.search.fail.empty',
  MISSING_KEY: 'settings.search.fail.noKey',
  SKIPPED_NO_KEY: 'settings.search.fail.noKey',
  DISABLED: 'settings.search.fail.disabled',
  NETWORK_ERROR: 'settings.search.fail.network',
  PARSE_ERROR: 'settings.search.fail.parse',
  BROWSER_UNAVAILABLE: 'settings.search.fail.browser',
  UNKNOWN: 'settings.search.fail.unknown',
}

/**
 * Resolve a reason key for a backend code.
 *
 * `HTTP_4xx/5xx` maps to the generic HTTP copy; unknown codes return `null`
 * so the caller can show the raw code rather than inventing a meaning.
 */
export function searchFailureKey(code: string): MessageKey | null {
  if (code.startsWith('HTTP_')) {
    return 'settings.search.fail.http'
  }
  return SEARCH_FAILURE_KEYS[code] ?? null
}

export interface SearchFailedStage {
  source: string
  code: string
}

/**
 * Sources that actually failed before the hit.
 *
 * `attempt_details` is authoritative (it also carries skipped stages, which
 * are not degradations). Older payloads without it fall back to `failures`.
 */
export function failedStages(trace: SearchOutcomeRecord): SearchFailedStage[] {
  const fromDetails: SearchFailedStage[] = []
  for (const attempt of trace.attempt_details) {
    if (attempt.status === 'failed') {
      fromDetails.push({ source: attempt.source, code: attempt.error_code })
    }
  }
  if (fromDetails.length > 0) {
    return fromDetails
  }
  if (trace.attempt_details.length === 0) {
    return trace.failures.map((failure) => ({ source: failure.source, code: failure.code }))
  }
  return []
}

/**
 * Display status for one trace row. `status` is authoritative; when an older
 * payload omits it, fall back to `ok` and otherwise report unknown.
 */
export function attemptStatus(attempt: { status: string; ok: boolean }): 'ok' | 'failed' | 'skipped' | '' {
  if (attempt.status === 'ok' || attempt.status === 'failed' || attempt.status === 'skipped') {
    return attempt.status
  }
  if (attempt.ok) {
    return 'ok'
  }
  return ''
}
