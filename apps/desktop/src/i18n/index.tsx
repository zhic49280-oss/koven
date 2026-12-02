/**
 * 轻量 i18n（零第三方依赖，W-001）。
 *
 * 为什么自己写而不用 i18next：
 * - 需求只有"中/英切换 + 简单插值 + 语言持久化"，i18next 会带来 40KB + 一堆生命周期；
 * - 我们要的是**编译期防漏翻**，`Record<MessageKey, string>` 已经做到，框架反而会把 key 变成运行时字符串；
 * - 与项目既有风格一致（store 用 `useSyncExternalStore`，不引 zustand）。
 *
 * 语言偏好持久化在 localStorage：这是**纯 UI 偏好**，不该写进后端的项目数据库；
 * 同时同步 `<html lang>`，让系统字体/断行/读屏器按语言工作。
 */

import {
  createContext,
  createElement,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react'
import type { JSX, ReactNode } from 'react'
import { enUS } from './locales/en-US'
import { zhCN } from './locales/zh-CN'
import type { Locale, MessageKey, MessageVars } from './types'

const STORAGE_KEY = 'ds.locale'

const DICTIONARIES: Record<Locale, Record<MessageKey, string>> = {
  'zh-CN': zhCN,
  'en-US': enUS,
}

export const SUPPORTED_LOCALES: readonly Locale[] = ['zh-CN', 'en-US']

/** 语言在界面上的自称（切换器里永远用自己的语言显示自己）。 */
export const LOCALE_LABELS: Record<Locale, string> = {
  'zh-CN': '中文',
  'en-US': 'English',
}

function isLocale(value: unknown): value is Locale {
  return value === 'zh-CN' || value === 'en-US'
}

/** 首次启动跟随系统语言；没有匹配就落到英文。 */
export function detectLocale(): Locale {
  if (typeof navigator !== 'undefined') {
    const preferred = navigator.languages?.[0] ?? navigator.language ?? ''
    if (preferred.toLowerCase().startsWith('zh')) {
      return 'zh-CN'
    }
  }
  return 'en-US'
}

function readStoredLocale(): Locale | null {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    return isLocale(raw) ? raw : null
  } catch {
    // 隐私模式/禁用存储时静默回退，不影响界面。
    return null
  }
}

function format(template: string, vars?: MessageVars): string {
  if (!vars) {
    return template
  }
  return template.replace(/\{(\w+)\}/g, (whole, name: string) =>
    name in vars ? String(vars[name]) : whole
  )
}

export interface I18nValue {
  locale: Locale
  setLocale: (next: Locale) => void
  t: (key: MessageKey, vars?: MessageVars) => string
}

const I18nContext = createContext<I18nValue | null>(null)

export function I18nProvider({
  children,
  initialLocale,
}: {
  children: ReactNode
  /** 显式指定初始语言（测试/强制语言用）；不传则 localStorage → 系统语言。 */
  initialLocale?: Locale
}): JSX.Element {
  const [locale, setLocaleState] = useState<Locale>(
    () => initialLocale ?? readStoredLocale() ?? detectLocale()
  )

  useEffect(() => {
    document.documentElement.lang = locale
    try {
      window.localStorage.setItem(STORAGE_KEY, locale)
    } catch {
      // 存不了就只影响"下次启动记住"，不影响当前会话。
    }
  }, [locale])

  const setLocale = useCallback((next: Locale) => {
    setLocaleState(isLocale(next) ? next : detectLocale())
  }, [])

  const t = useCallback(
    (key: MessageKey, vars?: MessageVars) => format(DICTIONARIES[locale][key] ?? key, vars),
    [locale]
  )

  const value = useMemo<I18nValue>(() => ({ locale, setLocale, t }), [locale, setLocale, t])

  return createElement(I18nContext.Provider, { value }, children)
}

/** 取当前语言与翻译函数；在 Provider 外调用是编程错误，直接抛。 */
export function useI18n(): I18nValue {
  const value = useContext(I18nContext)
  if (value === null) {
    throw new Error('useI18n 必须在 <I18nProvider> 内使用')
  }
  return value
}

/** 只要翻译函数时的简写。 */
export function useT(): I18nValue['t'] {
  return useI18n().t
}
