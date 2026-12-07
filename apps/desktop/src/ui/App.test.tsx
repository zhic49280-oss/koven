import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { I18nProvider } from '@/i18n'
import App from './App'

describe('Koven v5 App Root', () => {
  it('renders unified AppShell, Workbench sidebar slots, and zero native controls on initial SSR pass', () => {
    const html = renderToStaticMarkup(
      <I18nProvider initialLocale="en-US">
        <App />
      </I18nProvider>
    )

    expect(html).toContain('data-ds-titlebar=""')
    expect(html).toContain('class="kv-rail"')
    expect(html).toContain('class="kv-statusbar"')
    expect(html).toContain('Add project')
    expect(html).not.toContain('Default workspace')
    expect(html).not.toMatch(/<select\b/i)
    expect(html).not.toMatch(/type=["']checkbox["']/i)
    expect(html).not.toMatch(/type=["']radio["']/i)
  })
})
