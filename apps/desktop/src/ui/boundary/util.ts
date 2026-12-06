/**
 * Small pure helpers shared by the boundary widgets. No React, no fetch.
 */

/** Byte count for user-facing labels; empty string when the size is unknown. */
export function formatBytes(bytes: number | null | undefined): string {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) {
    return ''
  }
  if (bytes >= 1024 * 1024) {
    const mb = bytes / (1024 * 1024)
    return `${mb.toFixed(1).replace(/\.0$/, '')} MB`
  }
  if (bytes >= 1024) {
    return `${String(Math.round(bytes / 1024))} KB`
  }
  return `${String(Math.round(bytes))} B`
}

/** Countdown text for a real `expires_in` value (seconds). */
export function formatCountdown(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds))
  const minutes = Math.floor(safe / 60)
  const seconds = safe % 60
  return `${String(minutes)}:${String(seconds).padStart(2, '0')}`
}

export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}
