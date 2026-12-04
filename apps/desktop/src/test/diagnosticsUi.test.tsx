/** B-B4：设置页诊断入口与下载文件名的纯渲染/解析断言。 */

import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'

import { I18nProvider } from '@/i18n'
import { GeneralTab } from '@/components/settings/GeneralTab'
import { attachmentFilename } from '@/api/client'

describe('设置 → 通用 → 诊断日志', () => {
  it('中文界面渲染导出按钮，并说明不上传、不含密钥', () => {
    const html = renderToStaticMarkup(
      <I18nProvider initialLocale="zh-CN">
        <GeneralTab />
      </I18nProvider>
    )

    expect(html).toContain('data-settings-diagnostics')
    expect(html).toContain('data-diagnostics-export')
    expect(html).toContain('导出诊断日志')
    expect(html).toContain('只存本机，不上传')
    // 文案里不出现 .env / API_KEY 这类实现细节；隐私承诺用一句人话表达。
    expect(html).not.toContain('.env')
    expect(html).not.toContain('API_KEY')
  })

  it('英文界面同样有入口，不漏翻', () => {
    const html = renderToStaticMarkup(
      <I18nProvider initialLocale="en-US">
        <GeneralTab />
      </I18nProvider>
    )

    expect(html).toContain('Export diagnostics')
    expect(html).toContain('Saved locally, never uploaded')
  })
})

describe('attachmentFilename', () => {
  it('取 Content-Disposition 的 basename，拒绝路径', () => {
    expect(
      attachmentFilename('attachment; filename="koven-diagnostics-20261204-010203.zip"', 'x.zip')
    ).toBe('koven-diagnostics-20261204-010203.zip')
    expect(attachmentFilename('attachment; filename="../../evil.zip"', 'x.zip')).toBe('evil.zip')
  })

  it('缺失/损坏时回退，不抛错', () => {
    expect(attachmentFilename(null, 'fallback.zip')).toBe('fallback.zip')
    expect(attachmentFilename('attachment; filename="%E0%A4%A"', 'fallback.zip')).toBe('fallback.zip')
  })
})
