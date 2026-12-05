/**
 * Portrait 直测：形态映射、尺寸档、离线/变暗、可访问名。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import { zhCN } from '@/i18n/locales/zh-CN'
import Portrait from './Portrait'

describe('Portrait', () => {
  it('未知角色落到中性形态，all 也是中性形态', () => {
    expect(renderMarkup(<Portrait role="nobody" />)).toContain('data-variant="neutral"')
    expect(renderMarkup(<Portrait role="all" />)).toContain('data-role="all"')
  })

  it('24 / 40 / 64 三档尺寸都写进 inline 尺寸', () => {
    for (const size of [24, 40, 64]) {
      const html = renderMarkup(<Portrait role="backend" size={size} />)
      expect(html).toContain(`data-size="${size}"`)
      expect(html).toContain(`width:${size}px;height:${size}px`)
    }
  })

  it('dim 打开 is-dim，离线写 presence', () => {
    const html = renderMarkup(<Portrait role="security" dim offline />)
    expect(html).toContain('is-dim')
    expect(html).toContain('data-presence="offline"')
  })

  it('可访问名走 i18n；换英文 locale 同步变化', () => {
    const zh = renderMarkup(<Portrait role="verifier" activity="blocked" />)
    expect(zh).toContain(`${zhCN['roles.verifier']} · ${zhCN['activity.blocked']}`)
    const en = renderMarkup(<Portrait role="verifier" activity="blocked" />, 'en-US')
    expect(en).not.toContain(zhCN['roles.verifier'])
  })
})
