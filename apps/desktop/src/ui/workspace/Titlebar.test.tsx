/**
 * Titlebar `tb-conn` status mapping (workspace v2).
 *
 * The connection button is the design's `tb-conn`, not an account avatar. Its
 * dot mirrors the real `connectivity` prop (`connected` / `connecting` / `offline`)
 * and its label is the real configured-source count; `null` sources stay "unknown"
 * instead of being rendered as 0.
 */

import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import Titlebar from './Titlebar'
import type { EngineConnectivity, TitlebarSource } from './Titlebar'

const sources: TitlebarSource[] = [
  { id: 'anthropic', name: 'Anthropic', hasKey: true },
  { id: 'openai', name: 'OpenAI', hasKey: false },
]

function render(
  connectivity: EngineConnectivity,
  sourceList: readonly TitlebarSource[] | null
): string {
  return renderToStaticMarkup(
    <I18nProvider initialLocale="zh-CN">
      <Titlebar
        space="solo"
        onSpaceChange={() => undefined}
        projectName="koven-agent"
        branch="main"
        connectivity={connectivity}
        sources={sourceList}
        onOpenSettings={() => undefined}
      />
    </I18nProvider>
  )
}

describe('titlebar · tb-conn', () => {
  it('uses the design tb-conn button with a real source count', () => {
    const html = render('connected', sources)
    expect(html).toContain('class="tb-conn"')
    expect(html).toContain('aria-label="已连接 2 个模型来源"')
    expect(html).toContain('data-state="connected"')
    expect(html).not.toContain('class="tb-user"')
  })

  it('maps connectivity onto the conn-dot state', () => {
    expect(render('offline', sources)).toContain('data-state="offline"')
    expect(render('connecting', sources)).toContain('data-state="connecting"')
  })

  it('keeps unread sources unknown instead of showing zero', () => {
    const html = render('offline', null)
    expect(html).toContain('aria-label="未知"')
  })
})
