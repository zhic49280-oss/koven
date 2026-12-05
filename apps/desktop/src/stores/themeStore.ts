/**
 * Appearance store (BACKLOG B-A7).
 *
 * Single source of truth for "follow system / light / dark":
 * - reads the persisted preference from localStorage and paints `data-theme`
 *   before the first React paint (`initTheme()` from main.tsx);
 * - listens to `prefers-color-scheme` only while the preference is `system`;
 * - tells the Electron main process so the native titleBarOverlay and
 *   `prefers-color-scheme` itself follow the explicit choice.
 *
 * Uses `useSyncExternalStore` like the other stores (no state library), and the
 * factory accepts injected deps so the whole lifecycle is testable in Node.
 */

import { useSyncExternalStore } from 'react'
import {
  applyResolvedTheme,
  isThemePreference,
  readThemePreference,
  resolveTheme,
  writeThemePreference,
} from '@/theme/themeMode'
import type {
  ResolvedTheme,
  ThemePreference,
  ThemeRoot,
  ThemeStorage,
} from '@/theme/themeMode'

export interface ThemeState {
  preference: ThemePreference
  resolved: ResolvedTheme
}

/** Minimal `MediaQueryList` surface (supports modern and legacy listeners). */
export interface ThemeMediaQuery {
  matches: boolean
  addEventListener?: (type: 'change', listener: (event: { matches: boolean }) => void) => void
  removeEventListener?: (type: 'change', listener: (event: { matches: boolean }) => void) => void
  addListener?: (listener: (event: { matches: boolean }) => void) => void
  removeListener?: (listener: (event: { matches: boolean }) => void) => void
}

export interface ThemeDeps {
  storage: ThemeStorage | null
  root: ThemeRoot | null
  /** `matchMedia('(prefers-color-scheme: dark)')`; null during SSR/tests. */
  mediaQuery: ThemeMediaQuery | null
  /** Push the preference to Electron (nativeTheme.themeSource). */
  notifyMain?: (preference: ThemePreference) => void
}

export interface ThemeStore {
  subscribe(listener: () => void): () => void
  getSnapshot(): ThemeState
  setPreference(next: ThemePreference): void
  dispose(): void
}

export function createThemeStore(deps: ThemeDeps): ThemeStore {
  const listeners = new Set<() => void>()

  // UI 重写（2026-12）：设计稿的默认外观是「深色工坊」，所以首次启动不跟随
  // 系统浅色；用户仍可在设置 › 通用与外观里改成「跟随系统」或「浅色」。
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
    applyResolvedTheme(deps.root, next.resolved)
    emit()
  }

  // Paint once at construction so a persisted choice applies before first render.
  applyResolvedTheme(deps.root, state.resolved)
  // Keep the native window chrome in sync even on the very first load.
  deps.notifyMain?.(state.preference)

  function onSystemChange(event: { matches: boolean }): void {
    // An explicit choice must not be overridden by the OS.
    if (state.preference !== 'system') {
      return
    }
    const resolved = resolveTheme('system', event.matches)
    if (resolved !== state.resolved) {
      commit({ preference: 'system', resolved })
    }
  }

  let detachSystem: (() => void) | null = null
  const query = deps.mediaQuery
  if (query !== null) {
    if (typeof query.addEventListener === 'function') {
      query.addEventListener('change', onSystemChange)
      detachSystem = () => query.removeEventListener?.('change', onSystemChange)
    } else if (typeof query.addListener === 'function') {
      query.addListener(onSystemChange)
      detachSystem = () => query.removeListener?.(onSystemChange)
    }
  }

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
      detachSystem = null
      listeners.clear()
    },
  }
}

function browserStorage(): ThemeStorage | null {
  try {
    return window.localStorage
  } catch {
    // Storage can throw on access in hardened/private contexts.
    return null
  }
}

function browserDeps(): ThemeDeps {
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
      const bridge = window.ds
      if (bridge !== undefined && typeof bridge.setThemeSource === 'function') {
        void bridge.setThemeSource(preference).catch(() => undefined)
      }
    },
  }
}

let singleton: ThemeStore | null = null

/** Lazily build the browser store; safe to call during SSR (returns defaults). */
function getStore(): ThemeStore {
  if (singleton === null) {
    singleton = createThemeStore(browserDeps())
  }
  return singleton
}

/** Apply the persisted preference before the first React paint. */
export function initTheme(): void {
  getStore()
}

/** Narrow external-store facade (stable function identities). */
export const themeStore = {
  subscribe(listener: () => void): () => void {
    return getStore().subscribe(listener)
  },
  getSnapshot(): ThemeState {
    return getStore().getSnapshot()
  },
  setPreference(next: ThemePreference): void {
    getStore().setPreference(next)
  },
  dispose(): void {
    getStore().dispose()
  },
}

export interface ThemeValue extends ThemeState {
  setPreference: (next: ThemePreference) => void
}

export function useTheme(): ThemeValue {
  const state = useSyncExternalStore(
    themeStore.subscribe,
    themeStore.getSnapshot,
    themeStore.getSnapshot
  )
  return { ...state, setPreference: themeStore.setPreference }
}
