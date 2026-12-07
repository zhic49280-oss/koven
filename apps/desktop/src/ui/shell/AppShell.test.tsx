import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/i18n'
import { ToastProvider } from '@/ui/primitives'
import { AppShell } from './AppShell'
import { GatewayModal } from './GatewayModal'
import { UpdateModal } from './UpdateModal'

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
    expect(html).toContain('选择项目')
    expect(html).not.toContain('默认工作区')
    expect(html).toContain('kv-ctx-popover')
    expect(html).not.toMatch(/<select[\s>]/i)
    expect(html).not.toMatch(/type=["']checkbox["']/i)
    expect(html).not.toMatch(/type=["']radio["']/i)
  })

  it('renders UpdateModal cleanly with copyable upgrade command', () => {
    const html = renderToStaticMarkup(
      <I18nProvider initialLocale="en-US">
        <UpdateModal
          open
          info={{
            configured: true,
            current_version: '0.2.25',
            latest: '0.2.26',
            notes: 'Web UI bundled into wheel',
            url: 'https://github.com/zhic49280-oss/koven/releases/tag/v0.2.26',
            sha256: null,
            update_available: true,
            manifest_url: null,
            checked_at: '2026-12-07T00:00:00Z',
          }}
          onClose={() => undefined}
        />
      </I18nProvider>
    )

    expect(html).toContain('0.2.26')
    expect(html).toContain('Web UI bundled into wheel')
    expect(html).toContain('koven update')
  })

  it('renders GatewayModal with remote update control cleanly', () => {
    const html = renderToStaticMarkup(
      <I18nProvider initialLocale="en-US">
        <ToastProvider>
          <GatewayModal open onClose={() => undefined} />
        </ToastProvider>
      </I18nProvider>
    )
    expect(html).toContain('Gateway')
    expect(html).toContain('Update gateway')
  })

  it('renders local engine restart button in GatewayModal when local engine management is available', () => {
    vi.stubGlobal('window', {
      ds: {
        saveEngineConfig: vi.fn(),
        restartEngine: vi.fn(),
        getEngineConfig: vi.fn().mockResolvedValue({ mode: 'local', url: '', token: '' }),
      },
    })
    try {
      const html = renderToStaticMarkup(
        <I18nProvider initialLocale="en-US">
          <ToastProvider>
            <GatewayModal open onClose={() => undefined} />
          </ToastProvider>
        </I18nProvider>
      )
      expect(html).toContain('Restart local engine')
    } finally {
      vi.unstubAllGlobals()
    }
  })
})
