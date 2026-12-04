/**
 * Appearance preference model (BACKLOG B-A7): follow system / light / dark.
 *
 * Pure helpers only — no React, no module-level `window` access — so the
 * three-state logic can be unit-tested in Node (SSR-style tests) and reused by
 * the store and the settings page.
 */

export type ThemePreference = 'system' | 'light' | 'dark'
export type ResolvedTheme = 'light' | 'dark'

/** localStorage key for the UI-only preference (never sent to the backend). */
export const THEME_STORAGE_KEY = 'ds.theme'

/** Stable order used by the settings radiogroup. */
export const THEME_PREFERENCES: readonly ThemePreference[] = ['system', 'light', 'dark']

export function isThemePreference(value: unknown): value is ThemePreference {
  return value === 'system' || value === 'light' || value === 'dark'
}

/**
 * Turn a preference into the palette that must actually be painted.
 * `system` delegates to the OS; explicit choices always win.
 */
export function resolveTheme(
  preference: ThemePreference,
  systemPrefersDark: boolean
): ResolvedTheme {
  if (preference === 'system') {
    return systemPrefersDark ? 'dark' : 'light'
  }
  return preference
}

/** Minimal storage surface (window.localStorage compatible). */
export interface ThemeStorage {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
}

/** Minimal root surface (`document.documentElement` compatible). */
export interface ThemeRoot {
  dataset: Record<string, string | undefined>
  style: { colorScheme?: string }
}

/** Read the persisted preference; invalid/blocked storage returns null. */
export function readThemePreference(storage: ThemeStorage | null | undefined): ThemePreference | null {
  if (storage === null || storage === undefined) {
    return null
  }
  try {
    const raw = storage.getItem(THEME_STORAGE_KEY)
    return isThemePreference(raw) ? raw : null
  } catch {
    // Private mode / disabled storage: fall back to "follow system".
    return null
  }
}

/** Persist the preference; returns false when storage is unavailable. */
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

/**
 * Paint the resolved palette on the document root.
 *
 * We always write an explicit `data-theme` (never remove it) so that:
 * - tokens.css `:root` stays light and `[data-theme="dark"]` wins;
 * - the media-query fallback (`:root:not([data-theme="light"])`) never
 *   double-applies once the app takes control of the preference.
 */
export function applyResolvedTheme(
  root: ThemeRoot | null | undefined,
  resolved: ResolvedTheme
): void {
  if (root === null || root === undefined) {
    return
  }
  root.dataset.theme = resolved
  root.style.colorScheme = resolved
}
