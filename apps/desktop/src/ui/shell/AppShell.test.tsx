import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { I18nProvider } from '@/i18n'
import { AppShell } from './AppShell'

describe('AppShell', () => {
  it('renders unified titlebar, rail, statusbar and unknown telemetry cleanly', () => {
    const html = renderToStaticMarkup(
      <I18nProvider initialLocale="zh-CN">
        <AppShell
          activeNav="workspace"
          onNavigate={() => undefined}
          projects={[
            {
              id: 'default',
              name: '默认工作区',
              root_path: 'E:/koven/default',
              created_at: 1,
              updated_at: 1,
            },
          ]}
          activeProjectId="default"
          onSelectProject={() => undefined}
          connectivity="connected"
          usage={null}
          leadModelLabel={null}
        >
          <div>Stage content</div>
        </AppShell>
      </I18nProvider>
    )

    expect(html).toContain('data-ds-titlebar=""')
    expect(html).toContain('data-ds-titlebar-reserved=""')
    expect(html).toContain('width:138px')
    expect(html).toContain('class="kv-rail"')
    expect(html).toContain('class="kv-statusbar"')
    expect(html).toContain('未知')
    expect(html).not.toMatch(/<select[\s>]/i)
    expect(html).not.toMatch(/type=["']checkbox["']/i)
    expect(html).not.toMatch(/type=["']radio["']/i)
  })
})
