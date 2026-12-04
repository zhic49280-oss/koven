/** 角色预设单选组的三态：加载中 / 真空列表 / 有数据，文案不能互相顶替。 */

import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { PresetList } from './RolesTab'
import type { TeamPresetRecord } from './settingsApi'

const PRESET: TeamPresetRecord = {
  id: 'balanced',
  name: '均衡',
  description: '主模型打底，子角色按需升级',
  builtin: true,
}

function render(presets: TeamPresetRecord[] | null, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(
    <I18nProvider initialLocale={locale}>
      <PresetList presets={presets} presetId="balanced" onSelect={() => undefined} />
    </I18nProvider>
  )
}

describe('role preset list states', () => {
  it('shows the loading text only while presets are still null', () => {
    const html = render(null)
    expect(html).toContain('加载中')
    expect(html).not.toContain('暂无可用预设')
  })

  it('shows the empty copy for a loaded but empty list, never "loading"', () => {
    const html = render([])
    expect(html).toContain('暂无可用预设。')
    expect(html).not.toContain('加载中')
  })

  it('renders presets with the selected one marked checked', () => {
    const html = render([PRESET])
    expect(html).toContain('均衡')
    expect(html).toContain('主模型打底，子角色按需升级')
    expect(html).toContain('aria-checked="true"')
    expect(html).toContain('is-active')
    expect(html).not.toContain('暂无可用预设')
    expect(html).not.toContain('加载中')
  })

  it('localizes the empty copy to English', () => {
    const html = render([], 'en-US')
    expect(html).toContain('No presets available.')
    expect(html).not.toContain('Loading')
  })
})
