/**
 * Appearance three-state behaviour (BACKLOG B-A7).
 *
 * Runs in the Node SSR test environment (no jsdom): the store accepts injected
 * storage / document root / media query, so every side effect — persistence,
 * `data-theme`, system-change listening — is verified with fakes.
 */

import { describe, expect, it, vi } from 'vitest'
import {
  MOTION_STORAGE_KEY,
  THEME_STORAGE_KEY,
  applyResolvedTheme,
  createMotionStore,
  createThemeStore,
  isThemePreference,
  readThemePreference,
  resolveTheme,
  writeThemePreference,
} from '@/stores/themeStore'
import type {
  MotionPreference,
  ThemeMediaQuery,
  ThemePreference,
  ThemeRoot,
  ThemeStorage,
} from '@/stores/themeStore'

class FakeStorage implements ThemeStorage {
  readonly values = new Map<string, string>()
  getItem(key: string): string | null {
    return this.values.get(key) ?? null
  }
  setItem(key: string, value: string): void {
    this.values.set(key, value)
  }
}

class FakeMediaQuery implements ThemeMediaQuery {
  matches: boolean
  private readonly listeners = new Set<(event: { matches: boolean }) => void>()

  constructor(matches: boolean) {
    this.matches = matches
  }

  addEventListener(_type: 'change', listener: (event: { matches: boolean }) => void): void {
    this.listeners.add(listener)
  }

  removeEventListener(_type: 'change', listener: (event: { matches: boolean }) => void): void {
    this.listeners.delete(listener)
  }

  get listenerCount(): number {
    return this.listeners.size
  }

  set(matches: boolean): void {
    this.matches = matches
    for (const listener of this.listeners) {
      listener({ matches })
    }
  }
}

function fakeRoot(): ThemeRoot {
  return { dataset: {}, style: {} }
}

function storeWith(overrides: {
  preference?: ThemePreference
  systemDark?: boolean
  storage?: ThemeStorage | null
  root?: ThemeRoot | null
  media?: ThemeMediaQuery | null
  notifyMain?: (next: ThemePreference) => void
}): {
  store: ReturnType<typeof createThemeStore>
  storage: ThemeStorage
  root: ThemeRoot
  media: FakeMediaQuery
} {
  const storage = overrides.storage ?? new FakeStorage()
  const root = overrides.root ?? fakeRoot()
  const media = (overrides.media ?? new FakeMediaQuery(overrides.systemDark === true)) as FakeMediaQuery
  if (overrides.preference !== undefined) {
    storage.setItem(THEME_STORAGE_KEY, overrides.preference)
  }
  const store = createThemeStore({
    storage,
    root,
    mediaQuery: media,
    notifyMain: overrides.notifyMain,
  })
  return { store, storage, root, media }
}

describe('resolveTheme / preference guards', () => {
  it('explicit choices always win over the system', () => {
    expect(resolveTheme('light', true)).toBe('light')
    expect(resolveTheme('dark', false)).toBe('dark')
    expect(resolveTheme('light', false)).toBe('light')
  })

  it('system follows the OS flag both ways', () => {
    expect(resolveTheme('system', true)).toBe('dark')
    expect(resolveTheme('system', false)).toBe('light')
  })

  it('only the three known values are accepted', () => {
    expect(isThemePreference('system')).toBe(true)
    expect(isThemePreference('dark')).toBe(true)
    expect(isThemePreference('sepia')).toBe(false)
    expect(isThemePreference(null)).toBe(false)
  })
})

describe('persistence helpers', () => {
  it('reads back a stored preference; junk or missing values fall back to null', () => {
    const storage = new FakeStorage()
    expect(readThemePreference(storage)).toBeNull()
    storage.setItem(THEME_STORAGE_KEY, 'dark')
    expect(readThemePreference(storage)).toBe('dark')
    storage.setItem(THEME_STORAGE_KEY, 'neon')
    expect(readThemePreference(storage)).toBeNull()
    expect(readThemePreference(null)).toBeNull()
  })

  it('broken storage never throws (private mode) and reports failure', () => {
    const broken: ThemeStorage = {
      getItem: () => {
        throw new Error('blocked')
      },
      setItem: () => {
        throw new Error('blocked')
      },
    }
    expect(readThemePreference(broken)).toBeNull()
    expect(writeThemePreference(broken, 'dark')).toBe(false)
  })

  it('applyResolvedTheme writes an explicit data-theme and color-scheme', () => {
    const root = fakeRoot()
    applyResolvedTheme(root, 'dark')
    expect(root.dataset.theme).toBe('dark')
    expect(root.style.colorScheme).toBe('dark')
    applyResolvedTheme(root, 'light')
    expect(root.dataset.theme).toBe('light')
  })
})

describe('theme store', () => {
  it('defaults to the dark workshop regardless of the OS palette', () => {
    const { store, root, media } = storeWith({ systemDark: false })
    expect(store.getSnapshot()).toEqual({ preference: 'dark', resolved: 'dark' })
    expect(root.dataset.theme).toBe('dark')
    // 系统切到深/浅色都不应改变默认选择。
    media.set(true)
    expect(store.getSnapshot().resolved).toBe('dark')
    media.set(false)
    expect(store.getSnapshot().resolved).toBe('dark')
  })

  it('restores the persisted choice before first paint (restart)', () => {
    const storage = new FakeStorage()
    storage.setItem(THEME_STORAGE_KEY, 'light')
    const { store, root } = storeWith({ storage, systemDark: true })
    expect(store.getSnapshot()).toEqual({ preference: 'light', resolved: 'light' })
    expect(root.dataset.theme).toBe('light')
  })

  it('switching persists, repaints immediately and notifies Electron', () => {
    const notifyMain = vi.fn()
    const { store, storage, root } = storeWith({ systemDark: false, notifyMain })
    notifyMain.mockClear()

    store.setPreference('dark')

    expect(store.getSnapshot()).toEqual({ preference: 'dark', resolved: 'dark' })
    expect(root.dataset.theme).toBe('dark')
    expect(storage.getItem(THEME_STORAGE_KEY)).toBe('dark')
    expect(notifyMain).toHaveBeenLastCalledWith('dark')
  })

  it('follows the OS only while the preference is system', () => {
    const { store, root, media } = storeWith({ systemDark: false })
    store.setPreference('system')
    media.set(true)
    expect(store.getSnapshot()).toEqual({ preference: 'system', resolved: 'dark' })
    expect(root.dataset.theme).toBe('dark')

    store.setPreference('light')
    media.set(true)
    expect(store.getSnapshot()).toEqual({ preference: 'light', resolved: 'light' })
    expect(root.dataset.theme).toBe('light')

    store.setPreference('system')
    expect(store.getSnapshot().resolved).toBe('dark')
  })

  it('persisted preference survives a store rebuild (restart read-back)', () => {
    const storage = new FakeStorage()
    const first = createThemeStore({ storage, root: fakeRoot(), mediaQuery: new FakeMediaQuery(false) })
    first.setPreference('dark')

    const second = createThemeStore({ storage, root: fakeRoot(), mediaQuery: new FakeMediaQuery(false) })
    expect(second.getSnapshot()).toEqual({ preference: 'dark', resolved: 'dark' })
  })

  it('subscribers are notified on change and stop after dispose', () => {
    const { store } = storeWith({ systemDark: false })
    const listener = vi.fn()
    store.subscribe(listener)
    store.setPreference('light')
    expect(listener).toHaveBeenCalledTimes(1)
    store.dispose()
    store.setPreference('dark')
    expect(listener).toHaveBeenCalledTimes(1)
  })
})

describe('motion store', () => {
  it('follows system reduced-motion by default and flips data-motion="reduced"', () => {
    const storage = new FakeStorage()
    const root = fakeRoot()
    const media = new FakeMediaQuery(false)
    const store = createMotionStore({ storage, root, mediaQuery: media })
    expect(store.getSnapshot()).toEqual({ preference: 'system', reduced: false })
    expect(root.dataset.motion).toBeUndefined()

    media.set(true)
    expect(store.getSnapshot()).toEqual({ preference: 'system', reduced: true })
    expect(root.dataset.motion).toBe('reduced')

    store.setPreference('full')
    expect(storage.getItem(MOTION_STORAGE_KEY)).toBe('full')
    expect(root.dataset.motion).toBeUndefined()

    store.setPreference('reduce' as MotionPreference)
    expect(storage.getItem(MOTION_STORAGE_KEY)).toBe('reduce')
    expect(root.dataset.motion).toBe('reduced')
  })
})
