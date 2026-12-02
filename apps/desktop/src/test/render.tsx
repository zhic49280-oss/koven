/** 测试渲染助手：所有使用 useT 的组件都必须在 I18nProvider 内渲染。 */

import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import type { Locale } from '@/i18n/types'

export function renderMarkup(node: ReactNode, locale: Locale = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}
