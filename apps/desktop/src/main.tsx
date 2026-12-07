import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from '@/ui/App'
import { I18nProvider } from '@/i18n'
import { installCrashLogging } from '@/crashLog'
import { initTheme } from '@/stores/themeStore'
import { settingsStore } from '@/stores/settingsStore'
import { CrashBoundary } from '@/ui/shell'
import '@/theme/fonts.css'
import '@/ui/styles/tokens.css'
import '@/ui/styles/shell.css'
import '@/ui/styles/workbench.css'
import '@/ui/styles/settings.css'

installCrashLogging()
initTheme()

const container = document.getElementById('root')
if (!container) {
  throw new Error('Missing #root mount point: check apps/desktop/index.html')
}

if (new URLSearchParams(window.location.search).has('settings')) {
  settingsStore.open('general')
}

createRoot(container).render(
  <StrictMode>
    <I18nProvider>
      <CrashBoundary>
        <App />
      </CrashBoundary>
    </I18nProvider>
  </StrictMode>
)
