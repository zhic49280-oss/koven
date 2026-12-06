/**
 * Reduced-motion preference (`koven-motion`, shared with the workspace and states
 * screens in the design). `null` = follow the system; `reduce` / `full` override it.
 *
 * The effective value is applied as `.reduce-motion` on the settings root element,
 * which is what `ui/design/settings.scoped.css` keys off.
 */

import { useSyncExternalStore } from 'react'
import type { MessageKey } from '@/i18n/types'

export type MotionPreference = 'system' | 'reduce' | 'full'

const STORAGE_KEY = 'koven-motion'
const listeners = new Set<() => void>()

function emit(): void {
  for (const listener of listeners) {
    listener()
  }
}

function read(): MotionPreference {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    return raw === 'reduce' || raw === 'full' ? raw : 'system'
  } catch {
    return 'system'
  }
}

let preference: MotionPreference = read()

function systemReduced(): boolean {
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches
  } catch {
    return false
  }
}

export const motionStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener)
    return () => {
      listeners.delete(listener)
    }
  },
  getSnapshot(): MotionPreference {
    return preference
  },
  set(next: MotionPreference): void {
    preference = next
    try {
      window.localStorage.setItem(STORAGE_KEY, next)
    } catch {
      // Storage can be unavailable (private mode); the in-memory value still works.
    }
    emit()
  },
}

/** Effective state: explicit override, else the system media query. */
export function effectiveReduceMotion(next: MotionPreference = preference): boolean {
  if (next === 'reduce') {
    return true
  }
  if (next === 'full') {
    return false
  }
  return systemReduced()
}

export function useMotionPreference(): {
  preference: MotionPreference
  reduce: boolean
  setPreference: (next: MotionPreference) => void
} {
  const current = useSyncExternalStore(
    motionStore.subscribe,
    motionStore.getSnapshot,
    motionStore.getSnapshot
  )
  return {
    preference: current,
    reduce: effectiveReduceMotion(current),
    setPreference: (next) => motionStore.set(next),
  }
}

/** One-line description under the switch, matching the design's own wording. */
export function motionSourceKey(preference: MotionPreference): MessageKey {
  if (preference === 'reduce') {
    return 'settings.v2.general.motion.manualOn'
  }
  if (preference === 'full') {
    return 'settings.v2.general.motion.manualOff'
  }
  return systemReduced()
    ? 'settings.v2.general.motion.systemOn'
    : 'settings.v2.general.motion.systemOff'
}
