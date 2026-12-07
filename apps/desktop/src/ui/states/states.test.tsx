import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { ToastProvider, TooltipProvider } from '@/ui/primitives'
import {
  OfflineStatusView,
  OnboardingModal,
  readFirstRunDone,
  writeFirstRunDone,
} from '@/ui/states'

function wrap(ui: React.ReactElement): string {
  return renderToStaticMarkup(
    <I18nProvider initialLocale="en-US">
      <ToastProvider>
        <TooltipProvider>{ui}</TooltipProvider>
      </ToastProvider>
    </I18nProvider>
  )
}

describe('Precision Foundry v5 States', () => {
  it('reads and writes first-run completion cleanly', () => {
    const bag = new Map<string, string>()
    const store = {
      getItem: (k: string) => bag.get(k) ?? null,
      setItem: (k: string, v: string) => {
        bag.set(k, v)
      },
    }
    expect(readFirstRunDone(store)).toBe(false)
    writeFirstRunDone(store)
    expect(readFirstRunDone(store)).toBe(true)
  })

  it('renders OnboardingModal and OfflineStatusView without native controls', () => {
    const onboarding = wrap(
      <OnboardingModal
        open
        providerCount={1}
        onOpenCompute={() => {}}
        onClose={() => {}}
      />
    )
    expect(onboarding).toContain('Welcome to Koven Workbench')
    expect(onboarding).not.toMatch(/<select\b/i)

    const offline = wrap(
      <OfflineStatusView
        errorMessage="ECONNREFUSED"
        onRetry={() => {}}
        onOpenGateway={() => {}}
      />
    )
    expect(offline).toContain('Service offline')
    expect(offline).toContain('ECONNREFUSED')
    expect(offline).toContain('Configure gateway')

    const retryingOffline = wrap(
      <OfflineStatusView
        errorMessage="ECONNREFUSED"
        retrying
        onRetry={() => {}}
        onOpenGateway={() => {}}
      />
    )
    expect(retryingOffline).toContain('Restarting local engine…')
    expect(retryingOffline).toContain('disabled=""')
  })
})
