import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import App from '@/App'
import { I18nProvider } from '@/i18n'
import SettingsDialog from '@/components/settings/SettingsDialog'
import { ToastProvider } from '@/components/common'
import { installCrashLogging } from '@/crashLog'
import { settingsStore } from '@/stores/settingsStore'
import { initTheme } from '@/stores/themeStore'
import '@/index.css'

// B-B4: 渲染层未捕获异常写本机 logs/renderer-crash.log（不联网上报）。
installCrashLogging()

// Apply the saved appearance (system / light / dark) before the first paint.
initTheme()

const container = document.getElementById('root')
if (!container) {
  throw new Error('Missing #root mount point: check apps/desktop/index.html')
}

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false
    }
  }
})

// 冒烟/截图用：`?settings=1` 启动即打开设置面板（不影响正常使用）。
if (new URLSearchParams(window.location.search).has('settings')) {
  settingsStore.open('general')
}

createRoot(container).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <I18nProvider>
        {/* One toast stack for the whole app: the shell, settings and spaces share it. */}
        <ToastProvider>
          <App />
          <SettingsDialog />
        </ToastProvider>
      </I18nProvider>
    </QueryClientProvider>
  </StrictMode>
)
