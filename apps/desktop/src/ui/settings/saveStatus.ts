/**
 * In-flight save counter for the title bar's "已保存 / 保存中" indicator.
 *
 * Every config write (one PUT per row) bumps the counter, so the header shows the
 * real state instead of a decorative dot. Subscribed with `useSyncExternalStore`
 * like the other tiny stores in this app.
 */

import { useSyncExternalStore } from 'react'

let pending = 0
const listeners = new Set<() => void>()

function emit(): void {
  for (const listener of listeners) {
    listener()
  }
}

export const saveStatus = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener)
    return () => {
      listeners.delete(listener)
    }
  },
  getSnapshot(): number {
    return pending
  },
  /** A write started; the matching `end()` is always called in `finally`. */
  begin(): void {
    pending += 1
    emit()
  },
  end(): void {
    pending = Math.max(0, pending - 1)
    emit()
  },
  /** Test helper: drop any leaked count between cases. */
  reset(): void {
    pending = 0
    emit()
  },
}

export function usePendingSaves(): number {
  return useSyncExternalStore(saveStatus.subscribe, saveStatus.getSnapshot, saveStatus.getSnapshot)
}
