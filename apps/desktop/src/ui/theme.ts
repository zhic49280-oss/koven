/**
 * 设计稿主题引导（三态）：dark / light / system。
 *
 * 唯一事实源是 `docs/ui-redesign/tokens.css`：
 * - `:root` 深色，`html[data-theme="light"]` 浅色；
 * - 本文件只负责把 preference 解析成 dark|light 并写到 `<html data-theme>`；
 * - 存储键与设计稿一致：`koven-theme`；system 用 `prefers-color-scheme` 解析。
 * - 原生窗口按钮随主题走：通过 preload 的 `setThemeSource` 同步 nativeTheme。
 */

import { useCallback, useEffect, useState } from 'react'

export type UiThemePref = 'dark' | 'light' | 'system'
export type UiThemeResolved = 'dark' | 'light'

const KEY = 'koven-theme'

/** 设计稿 `koven:theme` 事件：主题变了广播一次，内联色的页面靠它重算。 */
export const THEME_EVENT = 'koven:theme'

export interface UiThemeChange {
  pref: UiThemePref
  theme: UiThemeResolved
}

export function readThemePreference(): UiThemePref {
  try {
    const value = window.localStorage.getItem(KEY)
    if (value === 'light' || value === 'dark' || value === 'system') {
      return value
    }
  } catch {
    // 隐私模式 / file:// 限制：回落深色。
  }
  return 'dark'
}

function systemPrefersLight(): boolean {
  try {
    return window.matchMedia?.('(prefers-color-scheme: light)').matches === true
  } catch {
    return false
  }
}

/** 纯函数：偏好 + 系统是否浅色 → 实际要画的调色板（与 index.html 的引导脚本同解）。 */
export function resolveThemePreference(pref: UiThemePref, prefersLight: boolean): UiThemeResolved {
  if (pref === 'system') {
    return prefersLight ? 'light' : 'dark'
  }
  return pref === 'light' ? 'light' : 'dark'
}

function resolve(pref: UiThemePref): UiThemeResolved {
  if (pref === 'system') {
    return systemPrefersLight() ? 'light' : 'dark'
  }
  return pref === 'light' ? 'light' : 'dark'
}

function emit(pref: UiThemePref, resolved: UiThemeResolved): void {
  try {
    document.dispatchEvent(
      new CustomEvent<UiThemeChange>(THEME_EVENT, { detail: { pref, theme: resolved } })
    )
  } catch {
    // 没有 CustomEvent（极端 SSR 环境）时只是没人收到通知。
  }
}

function apply(pref: UiThemePref): UiThemeResolved {
  const resolved = resolve(pref)
  const root = document.documentElement
  root.setAttribute('data-theme-pref', pref)
  root.setAttribute('data-theme', resolved)
  root.style.colorScheme = resolved
  try {
    window.localStorage.setItem(KEY, pref)
  } catch {
    // 存不了只影响下次启动。
  }
  // 原生标题栏 / 窗口底色跟随（main 的 nativeTheme 监听会重画 overlay）。
  // 壳不可用（浏览器预览、单测、旧 preload）或 IPC 失败时只丢原生按钮配色，界面照常。
  try {
    const pending = window.ds?.setThemeSource?.(pref)
    void pending?.catch?.(() => undefined)
  } catch {
    // 同步抛错（IPC 已销毁）同样吞掉：主题已经写进 DOM，不因此中断渲染。
  }
  emit(pref, resolved)
  return resolved
}

/** `system` 跟随系统：只在「偏好=system」时重绘，显式选择永远压过 OS。 */
let watchingSystem = false

function watchSystemTheme(): void {
  if (watchingSystem || typeof window.matchMedia !== 'function') {
    return
  }
  watchingSystem = true
  try {
    window
      .matchMedia('(prefers-color-scheme: light)')
      .addEventListener?.('change', () => {
        if (readThemePreference() === 'system') {
          apply('system')
        }
      })
  } catch {
    watchingSystem = false
  }
}

/**
 * 在 React 首帧前执行，避免浅色下闪黑；并挂上全局的 system 监听
 * （放在 hook 里的话，只有打开过设置页才会跟随系统）。
 */
export function initUiTheme(): void {
  apply(readThemePreference())
  watchSystemTheme()
}

export interface UiThemeValue {
  preference: UiThemePref
  resolved: UiThemeResolved
  setPreference: (next: UiThemePref) => void
}

export function useUiTheme(): UiThemeValue {
  const [preference, setPreferenceState] = useState<UiThemePref>(() =>
    typeof window === 'undefined' ? 'dark' : readThemePreference()
  )
  const [resolved, setResolved] = useState<UiThemeResolved>(() => resolve(preference))

  const setPreference = useCallback((next: UiThemePref) => {
    setPreferenceState(next)
    setResolved(apply(next))
  }, [])

  // 任何来源（设置页、OS 变化、别的组件）改了主题都同步过来，不各自维护一份真相。
  useEffect(() => {
    const onChange = (event: Event): void => {
      const detail = (event as CustomEvent<UiThemeChange>).detail
      if (detail === undefined) {
        return
      }
      setPreferenceState(detail.pref)
      setResolved(detail.theme)
    }
    document.addEventListener(THEME_EVENT, onChange)
    return () => document.removeEventListener(THEME_EVENT, onChange)
  }, [])

  return { preference, resolved, setPreference }
}
