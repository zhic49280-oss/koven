/**
 * 能力降级文案的定向测试：后端 code → i18n 映射，未知 code 回退后端 reason。
 *
 * 背景：后端 `reason` 是中文人话，英文界面直接展示会露中文。界面改为优先按
 * `code` 查文案；只有查不到映射时才回退 reason。这里锁住三件事：
 * 1) 后端每个 code 都必须有 zh/en 文案（且英文文案不含中文）；
 * 2) 已知 code 优先于 reason（哪怕后端只给了单值 code）；
 * 3) 未知 code 必须回退 reason，reason 也空时退通用兜底，绝不渲染裸码。
 */

import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { enUS } from '@/i18n/locales/en-US'
import { zhCN } from '@/i18n/locales/zh-CN'
import type { MessageKey } from '@/i18n/types'
import type { BuiltinCapabilityRecord } from './settingsApi'
import { BuiltinCard, DEGRADED_CODE_KEYS, degradedMessageKeys, degradedText } from './ExtensionsTab'

const CN_CHAR = /[\u4e00-\u9fa5]/

/** 后端返回的中文原因，用来证明「英文界面下不再露出它」。 */
const BACKEND_REASON = 'playwright 模块不可导入；未检测到 chromium / chrome / msedge 可执行文件'

function capability(overrides: Partial<BuiltinCapabilityRecord> = {}): BuiltinCapabilityRecord {
  return {
    id: 'browser',
    name: 'Browser',
    tools: [],
    enabled: true,
    disableable: false,
    risk: '',
    available: true,
    degraded: false,
    reason: '',
    code: '',
    codes: [],
    degraded_reason: '',
    ...overrides,
  }
}

function enT(key: MessageKey): string {
  return enUS[key]
}

function zhT(key: MessageKey): string {
  return zhCN[key]
}

describe('DEGRADED_CODE_KEYS', () => {
  it('cover every backend code with both locales and no Chinese in English copy', () => {
    expect(Object.keys(DEGRADED_CODE_KEYS).sort()).toEqual(
      [
        'BROWSER_BINARY_MISSING',
        'COMPUTER_USE_BACKEND_MISSING',
        'PLATFORM_UNSUPPORTED',
        'PLAYWRIGHT_MISSING',
        'PROBE_FAILED',
      ].sort()
    )
    for (const [code, key] of Object.entries(DEGRADED_CODE_KEYS)) {
      expect(zhCN[key as MessageKey], `zh 缺 ${code}`).toBeTruthy()
      expect(enUS[key as MessageKey], `en 缺 ${code}`).toBeTruthy()
      expect(enUS[key as MessageKey], `en 文案含中文：${code}`).not.toMatch(CN_CHAR)
    }
  })
})

describe('degradedMessageKeys', () => {
  it('keeps backend order, drops unknown codes and de-duplicates', () => {
    expect(degradedMessageKeys(['PLAYWRIGHT_MISSING', 'SOMETHING_NEW', 'BROWSER_BINARY_MISSING', 'PLAYWRIGHT_MISSING'])).toEqual([
      DEGRADED_CODE_KEYS.PLAYWRIGHT_MISSING,
      DEGRADED_CODE_KEYS.BROWSER_BINARY_MISSING,
    ])
  })
})

describe('degradedText', () => {
  it('prefers the localized code over the backend Chinese reason', () => {
    const record = capability({
      degraded: true,
      available: false,
      code: 'PLAYWRIGHT_MISSING',
      codes: ['PLAYWRIGHT_MISSING'],
      reason: BACKEND_REASON,
    })

    const text = degradedText(record, enT)

    expect(text).toBe(enUS['settings.ext2.code.playwrightMissing'])
    expect(text).not.toMatch(CN_CHAR)
  })

  it('joins every known code so two missing pieces both show up', () => {
    const record = capability({
      degraded: true,
      available: false,
      code: 'PLAYWRIGHT_MISSING',
      codes: ['PLAYWRIGHT_MISSING', 'BROWSER_BINARY_MISSING'],
    })

    expect(degradedText(record, enT)).toBe(
      `${enUS['settings.ext2.code.playwrightMissing']} · ${enUS['settings.ext2.code.browserBinaryMissing']}`
    )
    expect(degradedText(record, zhT)).toBe(
      `${zhCN['settings.ext2.code.playwrightMissing']} · ${zhCN['settings.ext2.code.browserBinaryMissing']}`
    )
  })

  it('falls back to single code when an older backend omits codes[]', () => {
    const record = capability({ degraded: true, code: 'BROWSER_BINARY_MISSING', codes: [] })

    expect(degradedText(record, enT)).toBe(enUS['settings.ext2.code.browserBinaryMissing'])
  })

  it('falls back to the backend reason for an unknown code', () => {
    const record = capability({
      degraded: true,
      code: 'BRAND_NEW_FAILURE',
      codes: ['BRAND_NEW_FAILURE'],
      reason: '后端新增的降级分支',
    })

    const text = degradedText(record, enT)

    expect(text).toBe('后端新增的降级分支')
    // 裸码不能出现在界面上。
    expect(text).not.toContain('BRAND_NEW_FAILURE')
  })

  it('falls back to the generic copy when both code and reason are empty', () => {
    expect(degradedText(capability({ degraded: true }), enT)).toBe(enUS['settings.ext2.builtin.reasonUnknown'])
  })
})

describe('BuiltinCard degraded notice', () => {
  function render(record: BuiltinCapabilityRecord, locale: 'zh-CN' | 'en-US'): string {
    return renderToStaticMarkup(
      <I18nProvider initialLocale={locale}>
        <BuiltinCard capability={record} onToggle={() => undefined} />
      </I18nProvider>
    )
  }

  it('renders English copy (not the backend Chinese reason) for a known code', () => {
    const record = capability({
      degraded: true,
      available: false,
      code: 'PLAYWRIGHT_MISSING',
      codes: ['PLAYWRIGHT_MISSING'],
      reason: BACKEND_REASON,
    })

    const html = render(record, 'en-US')

    expect(html).toContain('Browser unavailable')
    expect(html).toContain(enUS['settings.ext2.code.playwrightMissing'])
    expect(html).not.toContain('playwright 模块不可导入')
    // 修复提示必须保留（用户需要知道下一步做什么）。
    expect(html).toContain(enUS['settings.ext2.builtin.browserFix'])
  })

  it('still shows the backend reason for an unknown code', () => {
    const record = capability({
      degraded: true,
      available: false,
      code: 'BRAND_NEW_FAILURE',
      codes: ['BRAND_NEW_FAILURE'],
      reason: '未知分支的中文原因',
    })

    const html = render(record, 'zh-CN')

    expect(html).toContain('未知分支的中文原因')
    expect(html).not.toContain('BRAND_NEW_FAILURE')
  })
})
