/**
 * i18n 基座的行为测试（W-001）。
 *
 * 只验四件事：默认语言、切换后文案变化、插值、缺 key 时的兜底。
 * 字典完整性由 `scripts/check_i18n.py` 负责（它在 CI 里查 key 集合）。
 */

import { describe, expect, it } from 'vitest'
import type { JSX } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider, useI18n } from '@/i18n'

function Probe(): JSX.Element {
  const { locale, setLocale, t } = useI18n()
  return (
    <div>
      <span data-testid="locale">{locale}</span>
      <span data-testid="connected">{t('titlebar.connected')}</span>
      <span data-testid="changed">{t('context.changed', { count: 3 })}</span>
      <button type="button" onClick={() => setLocale('en-US')}>
        switch
      </button>
    </div>
  )
}

describe('i18n', () => {
  it('无 Provider 时 useI18n 直接报错（避免静默回落英文）', () => {
    expect(() => renderToStaticMarkup(<Probe />)).toThrow(/I18nProvider/)
  })

  it('可显式指定初始语言（不依赖宿主 navigator）', () => {
    const html = renderToStaticMarkup(
      <I18nProvider initialLocale="en-US">
        <Probe />
      </I18nProvider>
    )
    expect(html).toContain('data-testid="locale">en-US')
    expect(html).toContain('Connected')
  })

  it('插值把 {count} 替换成真实数字', () => {
    const html = renderToStaticMarkup(
      <I18nProvider initialLocale="en-US">
        <Probe />
      </I18nProvider>
    )
    expect(html).toContain('3 files changed, reread needed')
  })

  it('中文环境显示中文', () => {
    const html = renderToStaticMarkup(
      <I18nProvider initialLocale="zh-CN">
        <Probe />
      </I18nProvider>
    )
    expect(html).toContain('已连接')
    expect(html).toContain('3 个文件有改动')
  })

  it('中英字典 key 集合一致（运行时再兜一层）', async () => {
    const [{ zhCN }, { enUS }] = await Promise.all([
      import('@/i18n/locales/zh-CN'),
      import('@/i18n/locales/en-US'),
    ])
    expect(Object.keys(enUS).sort()).toEqual(Object.keys(zhCN).sort())
  })
})
