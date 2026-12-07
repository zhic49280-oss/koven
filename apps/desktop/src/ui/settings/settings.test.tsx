import { describe, expect, it, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { ToastProvider, TooltipProvider } from '@/ui/primitives'
import {
  ComputeProvidersPage,
  ExtensionsMemoryPage,
  GeneralSystemPage,
  SettingsSidebarSlot,
  SettingsStageSlot,
  TeamRolesPage,
  commitSetting,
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

  it('shows LM Studio local tier and keeps Roles free of cost/billing UI', () => {
    const computeHtml = wrap(<ComputeProvidersPage />)
    expect(computeHtml).toContain('LM Studio')
    expect(computeHtml).toContain('Ollama')

    const teamHtml = wrap(<TeamRolesPage />)
    expect(teamHtml).not.toMatch(/USD|\$/)
  })

  it('renders Reduced motion preference segmented control in GeneralSystemPage', () => {
    const generalHtml = wrap(<GeneralSystemPage />)
    expect(generalHtml).toContain('Reduced motion')
    expect(generalHtml).toContain('Reduce')
    expect(generalHtml).toContain('Standard')
  })
})
