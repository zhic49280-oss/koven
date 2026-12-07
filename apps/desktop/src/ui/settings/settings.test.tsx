import { describe, expect, it, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { ToastProvider, TooltipProvider } from '@/ui/primitives'
import {
  ComputeProvidersPage,
  ExtensionsMemoryPage,
  GeneralSystemPage,
  OauthSessionBanner,
  SettingsSidebarSlot,
  SettingsStageSlot,
  TeamRolesPage,
  commitSetting,
  formatPresetHost,
  openOauthLoginWindow,
} from '@/ui/settings'

function wrap(ui: React.ReactElement): string {
  return renderToStaticMarkup(
    <I18nProvider initialLocale="en-US">
      <ToastProvider>
        <TooltipProvider>{ui}</TooltipProvider>
      </ToastProvider>
    </I18nProvider>
  )
}

describe('Precision Foundry v5 Settings', () => {
  it('writes single config keys via commitSetting', async () => {
    const put = vi.fn().mockResolvedValue({ ok: true })
    const res = await commitSetting('streaming.enabled', true, { put })
    expect(res.ok).toBe(true)
    expect(put).toHaveBeenCalledWith('streaming.enabled', true)
  })

  it('renders all 4 v5 settings sections cleanly without native select/checkbox/radio', () => {
    for (const element of [
      <SettingsSidebarSlot
        key="sb"
        section="team"
        onSelectSection={() => {}}
        onBackToWorkspace={() => {}}
      />,
      <SettingsStageSlot key="st" section="team" />,
      <TeamRolesPage key="team" />,
      <ComputeProvidersPage key="compute" />,
      <ExtensionsMemoryPage key="ext" />,
      <GeneralSystemPage key="gen" />,
    ]) {
      const html = wrap(element)
      expect(html).not.toMatch(/<select\b/i)
      expect(html).not.toMatch(/type=["']checkbox["']/i)
      expect(html).not.toMatch(/type=["']radio["']/i)
    }
  })

  it('shows unified Model Providers section with LM Studio/Ollama and keeps Roles free of cost/billing UI', () => {
    const computeHtml = wrap(<ComputeProvidersPage />)
    expect(computeHtml).toContain('API Keys')
    expect(computeHtml).toContain('Account Login')
    expect(computeHtml).toContain('Tools &amp; Services')
    expect(computeHtml).toContain('Model Providers')
    expect(computeHtml).toContain('Custom API')
    expect(computeHtml).not.toContain('Tier 1')
    expect(computeHtml).not.toContain('Tier 2')
    expect(computeHtml).toContain('LM Studio')
    expect(computeHtml).toContain('Ollama')

    const toolsHtml = wrap(<ComputeProvidersPage initialTab="tools" />)
    expect(toolsHtml).toContain('Search, Extract &amp; Image Channels')
    expect(toolsHtml).toContain('Tool Service Keys')

    const teamHtml = wrap(<TeamRolesPage />)
    expect(teamHtml).not.toMatch(/USD|\$/)
  })

  it('renders Reduced motion preference segmented control in GeneralSystemPage', () => {
    const generalHtml = wrap(<GeneralSystemPage />)
    expect(generalHtml).toContain('Reduced motion')
    expect(generalHtml).toContain('Reduce')
    expect(generalHtml).toContain('Standard')
  })

  it('opens OAuth login URL in external browser, renders clickable link + code, and shortens preset hosts', () => {
    expect(formatPresetHost('https://api.siliconflow.cn/v1', 'cloud')).toBe('api.siliconflow.cn')

    const opened: unknown[][] = []
    vi.stubGlobal('window', {
      open: (...args: unknown[]) => {
        opened.push(args)
        return null
      },
    })
    try {
      const url = openOauthLoginWindow({
        provider: 'nous',
        label: 'Nous Portal',
        flow: 'device_code',
        state: 'pending',
        supported: true,
        provider_ready: false,
        browser_opened: false,
        user_code: '5GYC-TFA8',
        verification_uri: 'https://portal.nousresearch.com/device',
        verification_uri_complete: 'https://portal.nousresearch.com/device?user_code=5GYC-TFA8',
      })
      expect(url).toBe('https://portal.nousresearch.com/device?user_code=5GYC-TFA8')
      expect(opened).toEqual([
        ['https://portal.nousresearch.com/device?user_code=5GYC-TFA8', '_blank', 'noopener,noreferrer'],
      ])
    } finally {
      vi.unstubAllGlobals()
    }

    const bannerHtml = wrap(
      <OauthSessionBanner
        session={{
          provider: 'nous',
          label: 'Nous Portal',
          flow: 'device_code',
          state: 'pending',
          supported: true,
          provider_ready: false,
          user_code: '5GYC-TFA8',
          verification_uri: 'https://portal.nousresearch.com/device',
          verification_uri_complete: 'https://portal.nousresearch.com/device?user_code=5GYC-TFA8',
        }}
        onCopyCode={() => {}}
        onOpenBrowser={() => {}}
        onDismiss={() => {}}
      />
    )
    expect(bannerHtml).toContain('5GYC-TFA8')
    expect(bannerHtml).toContain('href="https://portal.nousresearch.com/device?user_code=5GYC-TFA8"')
    expect(bannerHtml).toContain('Open login page')

    const apiHtml = wrap(<ComputeProvidersPage initialTab="apikey" />)
    expect(apiHtml).toContain('Scan Local')

    const loginHtml = wrap(<ComputeProvidersPage initialTab="login" />)
    expect(loginHtml).not.toContain('terms of service')
    expect(loginHtml).not.toContain('合规提示')
  })
})
