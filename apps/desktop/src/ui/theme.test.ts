// @vitest-environment jsdom
/**
 * 三态主题引导的守卫（设计稿契约：`docs/ui-redesign/brand-spec.md` §7）。
 *
 * 三件事必须一直成立，任何一条退化都会在真实窗口里变成「浅色用户先看到黑屏」
 * 或「点了主题整页白掉」：
 * 1. 首帧前 `<html data-theme>` 已经写好（index.html 的 <head> 引导 + initUiTheme）；
 * 2. `system` 由 prefers-color-scheme 解析成 dark|light，CSS 只认两套；
 * 3. preload 壳不可用 / IPC 失败只影响原生标题栏，不能把界面一起带崩。
 */

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { initUiTheme, readThemePreference, resolveThemePreference } from './theme'

const KEY = 'koven-theme'
const root = document.documentElement
const here = import.meta.dirname
const desktopRoot = resolve(here, '..', '..')

/**
 * jsdom 没有 matchMedia：给一枚可手动翻转的桩，`setSystemLight` 用来模拟
 * OS 主题在应用运行期间变化（这条路径以前只有打开过设置页才会跟随）。
 */
let prefersLight = false
const mediaListeners: Array<() => void> = []
const mediaStub = {
  get matches(): boolean {
    return prefersLight
  },
  media: '(prefers-color-scheme: light)',
  onchange: null,
  addEventListener: (_type: string, listener: () => void): void => {
    mediaListeners.push(listener)
  },
  removeEventListener: (): void => undefined,
  addListener: (): void => undefined,
  removeListener: (): void => undefined,
  dispatchEvent: (): boolean => false,
}

function stubMatchMedia(): void {
  window.matchMedia = (() => mediaStub) as unknown as typeof window.matchMedia
}

function setSystemLight(next: boolean): void {
  prefersLight = next
  for (const listener of mediaListeners) {
    listener()
  }
}

beforeEach(() => {
  window.localStorage.clear()
  root.removeAttribute('data-theme')
  root.removeAttribute('data-theme-pref')
  Reflect.deleteProperty(window, 'ds')
  prefersLight = false
  stubMatchMedia()
})

describe('theme bootstrap', () => {
  it('paints the dark workshop by default (no stored preference)', () => {
    initUiTheme()
    expect(root.getAttribute('data-theme')).toBe('dark')
    expect(root.getAttribute('data-theme-pref')).toBe('dark')
    expect(readThemePreference()).toBe('dark')
  })

  it('paints light when the user chose light, before React renders', () => {
    window.localStorage.setItem(KEY, 'light')
    initUiTheme()
    expect(root.getAttribute('data-theme')).toBe('light')
    expect(root.getAttribute('data-theme-pref')).toBe('light')
  })

  it('resolves system through prefers-color-scheme', () => {
    setSystemLight(true)
    window.localStorage.setItem(KEY, 'system')
    initUiTheme()
    expect(root.getAttribute('data-theme')).toBe('light')
    expect(root.getAttribute('data-theme-pref')).toBe('system')

    setSystemLight(false)
    initUiTheme()
    expect(root.getAttribute('data-theme')).toBe('dark')
  })

  it('follows the OS while the app is open (no settings page mounted)', () => {
    window.localStorage.setItem(KEY, 'system')
    prefersLight = true
    initUiTheme()
    expect(root.getAttribute('data-theme')).toBe('light')

    // OS 翻转：全局监听必须直接重绘，不依赖 useUiTheme 挂载
    setSystemLight(false)
    expect(root.getAttribute('data-theme')).toBe('dark')
    setSystemLight(true)
    expect(root.getAttribute('data-theme')).toBe('light')
    expect(window.localStorage.getItem(KEY)).toBe('system')
  })

  it('keeps an explicit choice when the OS flips underneath it', () => {
    window.localStorage.setItem(KEY, 'dark')
    initUiTheme()
    expect(root.getAttribute('data-theme')).toBe('dark')
    setSystemLight(true)
    expect(root.getAttribute('data-theme')).toBe('dark')
    expect(window.localStorage.getItem(KEY)).toBe('dark')
  })

  it('ignores a corrupted stored value instead of throwing', () => {
    window.localStorage.setItem(KEY, 'purple')
    expect(readThemePreference()).toBe('dark')
    initUiTheme()
    expect(root.getAttribute('data-theme')).toBe('dark')
  })

  it('keeps the UI alive when the preload bridge is missing or fails', () => {
    window.localStorage.setItem(KEY, 'light')

    // 1) no bridge at all (browser preview / SSR-ish shell)
    initUiTheme()
    expect(root.getAttribute('data-theme')).toBe('light')

    // 2) bridge rejects
    const reject = vi.fn(() => Promise.reject(new Error('ipc gone')))
    Reflect.set(window, 'ds', { setThemeSource: reject })
    initUiTheme()
    expect(root.getAttribute('data-theme')).toBe('light')
    expect(reject).toHaveBeenCalledWith('light')

    // 3) bridge throws synchronously (window torn down mid-switch)
    Reflect.set(window, 'ds', {
      setThemeSource: () => {
        throw new Error('destroyed')
      },
    })
    expect(() => initUiTheme()).not.toThrow()
    expect(root.getAttribute('data-theme')).toBe('light')
  })
})

describe('resolveThemePreference', () => {
  it('lets an explicit choice win over the OS', () => {
    expect(resolveThemePreference('dark', true)).toBe('dark')
    expect(resolveThemePreference('light', false)).toBe('light')
    expect(resolveThemePreference('system', true)).toBe('light')
    expect(resolveThemePreference('system', false)).toBe('dark')
  })
})

describe('first-paint ordering', () => {
  it('index.html decides data-theme in <head>, before the app bundle', () => {
    const html = readFileSync(resolve(desktopRoot, 'index.html'), 'utf8')
    const keyAt = html.indexOf(`'${KEY}'`)
    const themeAt = html.indexOf('setAttribute(\'data-theme\'')
    const scriptAt = html.indexOf('src="/src/main.tsx"')
    expect(keyAt).toBeGreaterThan(-1)
    expect(themeAt).toBeGreaterThan(-1)
    expect(scriptAt).toBeGreaterThan(-1)
    expect(keyAt).toBeLessThan(scriptAt)
    expect(themeAt).toBeLessThan(scriptAt)
  })

  it('main.tsx applies the theme before the first createRoot render', () => {
    const main = readFileSync(resolve(desktopRoot, 'src', 'main.tsx'), 'utf8')
    const applyAt = main.indexOf('initUiTheme()')
    const renderAt = main.indexOf('createRoot(')
    expect(applyAt).toBeGreaterThan(-1)
    expect(renderAt).toBeGreaterThan(-1)
    expect(applyAt).toBeLessThan(renderAt)
  })
})
