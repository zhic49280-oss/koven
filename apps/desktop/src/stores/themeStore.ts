/**
 * Consolidated appearance & motion store (`koven-theme` + `koven-motion`).
 *
 * Single source of truth for Electron & Web:
 * - reads persisted preferences from localStorage and paints `data-theme`,
 *   `data-theme-pref`, `data-motion`, and `data-motion-pref` before first render;
 * - listens to OS `prefers-color-scheme` and `prefers-reduced-motion` while
 *   preference is `system`;
 * - syncs native Electron titlebar via `window.ds?.setThemeSource?.()` when running
 *   inside Electron, and degrades cleanly in Web browser mode.
 */

import { useSyncExternalStore } from 'react'

export type ThemePreference = 'system' | 'light' | 'dark'
export type ResolvedTheme = 'light' | 'dark'
export type MotionPreference = 'system' | 'reduce' | 'full'

export const THEME_STORAGE_KEY = 'koven-theme'
export const MOTION_STORAGE_KEY = 'koven-motion'

export const THEME_PREFERENCES: readonly ThemePreference[] = ['system', 'light', 'dark']
export const MOTION_PREFERENCES: readonly MotionPreference[] = ['system', 'reduce', 'full']

export interface ThemeStorage {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
}

export interface ThemeRoot {
  dataset: Record<string, string | undefined>
  style: { colorScheme?: string }
  setAttribute?: (name: string, value: string) => void
  removeAttribute?: (name: string) => void
}

export interface ThemeMediaQuery {
  matches: boolean
  addEventListener?: (type: 'change', listener: (event: { matches: boolean }) => void) => void
  removeEventListener?: (type: 'change', listener: (event: { matches: boolean }) => void) => void
  addListener?: (listener: (event: { matches: boolean }) => void) => void
  removeListener?: (listener: (event: { matches: boolean }) => void) => void
}

export interface ThemeState {
  preference: ThemePreference
  resolved: ResolvedTheme
}

export interface MotionState {
  preference: MotionPreference
  reduced: boolean
}

export interface ThemeDeps {
  storage: ThemeStorage | null
  root: ThemeRoot | null
  /** `matchMedia('(prefers-color-scheme: dark)')`; null during SSR/tests. */
  mediaQuery: ThemeMediaQuery | null
  /** Push the preference to Electron (nativeTheme.themeSource). */
  notifyMain?: (preference: ThemePreference) => void
}

export interface MotionDeps {
  storage: ThemeStorage | null
  root: ThemeRoot | null
  /** `matchMedia('(prefers-reduced-motion: reduce)')`; null during SSR/tests. */
  mediaQuery: ThemeMediaQuery | null
}

export interface ThemeStore {
  subscribe(listener: () => void): () => void
  getSnapshot(): ThemeState
  setPreference(next: ThemePreference): void
  dispose(): void
}

export interface MotionStore {
  subscribe(listener: () => void): () => void
  getSnapshot(): MotionState
  setPreference(next: MotionPreference): void
  dispose(): void
}

export function isThemePreference(value: unknown): value is ThemePreference {
  return value === 'system' || value === 'light' || value === 'dark'
}

export function isMotionPreference(value: unknown): value is MotionPreference {
  return value === 'system' || value === 'reduce' || value === 'full'
}

export function resolveTheme(
  preference: ThemePreference,
  systemPrefersDark: boolean
): ResolvedTheme {
  if (preference === 'system') {
    return systemPrefersDark ? 'dark' : 'light'
  }
  return preference
}

export function resolveMotionReduced(
  preference: MotionPreference,
  systemPrefersReduced: boolean
): boolean {
  if (preference === 'reduce') {
    return true
  }
  if (preference === 'full') {
    return false
  }
  return systemPrefersReduced
}

export function readThemePreference(storage: ThemeStorage | null | undefined): ThemePreference | null {
  if (storage === null || storage === undefined) {
    return null
  }
  try {
    const raw = storage.getItem(THEME_STORAGE_KEY)
    return isThemePreference(raw) ? raw : null
  } catch {
    return null
  }
}

export function writeThemePreference(
  storage: ThemeStorage | null | undefined,
  preference: ThemePreference
): boolean {
  if (storage === null || storage === undefined) {
    return false
  }
  try {
    storage.setItem(THEME_STORAGE_KEY, preference)
    return true
  } catch {
    return false
  }
}

export function readMotionPreference(storage: ThemeStorage | null | undefined): MotionPreference | null {
  if (storage === null || storage === undefined) {
    return null
  }
  try {
    const raw = storage.getItem(MOTION_STORAGE_KEY)
    return isMotionPreference(raw) ? raw : null
  } catch {
    return null
  }
}

export function writeMotionPreference(
  storage: ThemeStorage | null | undefined,
  preference: MotionPreference
): boolean {
  if (storage === null || storage === undefined) {
    return false
  }
  try {
    storage.setItem(MOTION_STORAGE_KEY, preference)
    return true
  } catch {
    return false
  }
}

export function applyResolvedTheme(
  root: ThemeRoot | null | undefined,
  resolved: ResolvedTheme,
  preference?: ThemePreference
): void {
  if (root === null || root === undefined) {
    return
  }
  root.dataset.theme = resolved
  if (preference !== undefined) {
    root.dataset.themePref = preference
  }
  root.style.colorScheme = resolved
}

export function applyResolvedMotion(
  root: ThemeRoot | null | undefined,
  reduced: boolean,
  preference?: MotionPreference
): void {
  if (root === null || root === undefined) {
    return
  }
  if (preference !== undefined) {
    root.dataset.motionPref = preference
  }
  if (reduced) {
    root.dataset.motion = 'reduced'
  } else if (typeof root.removeAttribute === 'function') {
    root.removeAttribute('data-motion')
  } else {
    delete root.dataset.motion
  }
}

function attachMediaListener(
  query: ThemeMediaQuery | null,
  onChange: (event: { matches: boolean }) => void
): (() => void) | null {
  if (query === null) {
    return null
  }
  if (typeof query.addEventListener === 'function') {
    query.addEventListener('change', onChange)
    return () => query.removeEventListener?.('change', onChange)
  }
  if (typeof query.addListener === 'function') {
    query.addListener(onChange)
    return () => query.removeListener?.(onChange)
  }
  return null
}

export function createThemeStore(deps: ThemeDeps): ThemeStore {
  const listeners = new Set<() => void>()
  const initialPreference = readThemePreference(deps.storage) ?? 'dark'
  let state: ThemeState = {
    preference: initialPreference,
    resolved: resolveTheme(initialPreference, deps.mediaQuery?.matches === true),
  }

  function emit(): void {
    for (const listener of listeners) {
      listener()
    }
  }

  function commit(next: ThemeState): void {
    state = next
    applyResolvedTheme(deps.root, next.resolved, next.preference)
    emit()
  }

  applyResolvedTheme(deps.root, state.resolved, state.preference)
  deps.notifyMain?.(state.preference)

  const detachSystem = attachMediaListener(deps.mediaQuery, (event) => {
    if (state.preference !== 'system') {
      return
    }
    const resolved = resolveTheme('system', event.matches)
    if (resolved !== state.resolved) {
      commit({ preference: 'system', resolved })
    }
  })

  return {
    subscribe(listener: () => void): () => void {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    getSnapshot(): ThemeState {
      return state
    },
    setPreference(next: ThemePreference): void {
      const preference = isThemePreference(next) ? next : 'system'
      const resolved = resolveTheme(preference, deps.mediaQuery?.matches === true)
      writeThemePreference(deps.storage, preference)
      deps.notifyMain?.(preference)
      if (preference === state.preference && resolved === state.resolved) {
        return
      }
      commit({ preference, resolved })
    },
    dispose(): void {
      detachSystem?.()
      listeners.clear()
    },
  }
}

export function createMotionStore(deps: MotionDeps): MotionStore {
  const listeners = new Set<() => void>()
  const initialPreference = readMotionPreference(deps.storage) ?? 'system'
  let state: MotionState = {
    preference: initialPreference,
    reduced: resolveMotionReduced(initialPreference, deps.mediaQuery?.matches === true),
  }

  function emit(): void {
    for (const listener of listeners) {
      listener()
    }
  }

  function commit(next: MotionState): void {
    state = next
    applyResolvedMotion(deps.root, next.reduced, next.preference)
    emit()
  }

  applyResolvedMotion(deps.root, state.reduced, state.preference)

  const detachSystem = attachMediaListener(deps.mediaQuery, (event) => {
    if (state.preference !== 'system') {
      return
    }
    const reduced = resolveMotionReduced('system', event.matches)
    if (reduced !== state.reduced) {
      commit({ preference: 'system', reduced })
    }
  })

  return {
    subscribe(listener: () => void): () => void {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    getSnapshot(): MotionState {
      return state
    },
    setPreference(next: MotionPreference): void {
      const preference = isMotionPreference(next) ? next : 'system'
      const reduced = resolveMotionReduced(preference, deps.mediaQuery?.matches === true)
      writeMotionPreference(deps.storage, preference)
      if (preference === state.preference && reduced === state.reduced) {
        return
      }
      commit({ preference, reduced })
    },
    dispose(): void {
      detachSystem?.()
      listeners.clear()
    },
  }
}

function browserStorage(): ThemeStorage | null {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

function browserThemeDeps(): ThemeDeps {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return { storage: null, root: null, mediaQuery: null }
  }
  const mediaQuery =
    typeof window.matchMedia === 'function'
      ? (window.matchMedia('(prefers-color-scheme: dark)') as unknown as ThemeMediaQuery)
      : null
  return {
    storage: browserStorage(),
    root: document.documentElement,
    mediaQuery,
    notifyMain: (preference: ThemePreference): void => {
      try {
        const bridge = window.ds
        if (bridge !== undefined && typeof bridge.setThemeSource === 'function') {
          void bridge.setThemeSource(preference).catch(() => undefined)
        }
      } catch {
        // Never crash renderer when IPC bridge is absent or torn down.
      }
    },
  }
}

function browserMotionDeps(): MotionDeps {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return { storage: null, root: null, mediaQuery: null }
  }
  const mediaQuery =
    typeof window.matchMedia === 'function'
      ? (window.matchMedia('(prefers-reduced-motion: reduce)') as unknown as ThemeMediaQuery)
      : null
  return {
    storage: browserStorage(),
    root: document.documentElement,
    mediaQuery,
  }
}

let themeSingleton: ThemeStore | null = null
let motionSingleton: MotionStore | null = null

function getThemeStore(): ThemeStore {
  if (themeSingleton === null) {
    themeSingleton = createThemeStore(browserThemeDeps())
  }
  return themeSingleton
}

function getMotionStore(): MotionStore {
  if (motionSingleton === null) {
    motionSingleton = createMotionStore(browserMotionDeps())
  }
  return motionSingleton
}

export function initTheme(): void {
  getThemeStore()
  getMotionStore()
}

export const themeStore = {
  subscribe(listener: () => void): () => void {
    return getThemeStore().subscribe(listener)
  },
  getSnapshot(): ThemeState {
    return getThemeStore().getSnapshot()
  },
  setPreference(next: ThemePreference): void {
    getThemeStore().setPreference(next)
  },
  dispose(): void {
    getThemeStore().dispose()
  },
}

export const motionPreferenceStore = {
  subscribe(listener: () => void): () => void {
    return getMotionStore().subscribe(listener)
  },
  getSnapshot(): MotionState {
    return getMotionStore().getSnapshot()
  },
  setPreference(next: MotionPreference): void {
    getMotionStore().setPreference(next)
  },
  dispose(): void {
    getMotionStore().dispose()
  },
}

export interface ThemeValue extends ThemeState {
  setPreference: (next: ThemePreference) => void
}

export interface MotionValue extends MotionState {
  setPreference: (next: MotionPreference) => void
}

export function useTheme(): ThemeValue {
  const state = useSyncExternalStore(
    themeStore.subscribe,
    themeStore.getSnapshot,
    themeStore.getSnapshot
  )
  return { ...state, setPreference: themeStore.setPreference }
}

export function useMotion(): MotionValue {
  const state = useSyncExternalStore(
    motionPreferenceStore.subscribe,
    motionPreferenceStore.getSnapshot,
    motionPreferenceStore.getSnapshot
  )
  return { ...state, setPreference: motionPreferenceStore.setPreference }
}
