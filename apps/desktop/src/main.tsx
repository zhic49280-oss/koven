import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from '@/ui/App'
import { I18nProvider } from '@/i18n'
import { installCrashLogging } from '@/crashLog'
import { initUiTheme } from '@/ui/theme'
import { CrashBoundary } from '@/ui/desktop'
import '@/ui/design/tokens.css'
import { settingsStore } from '@/stores/settingsStore'
// The design's @font-face set (local woff2 subsets, no network); the retired
// `index.css` used to be the only importer of it.
import '@/theme/fonts.css'

// B-B4: 渲染层未捕获异常写本机 logs/renderer-crash.log（不联网上报）。
installCrashLogging()
initUiTheme()

const container = document.getElementById('root')
if (!container) {
  throw new Error('Missing #root mount point: check apps/desktop/index.html')
}

// 冒烟/截图用：`?settings=1` 启动即打开设置面板（不影响正常使用）。
if (new URLSearchParams(window.location.search).has('settings')) {
  settingsStore.open('general')
}

/*
 * The new UI owns its own base styles (`ui/design/workspace.css` is the design's
 * `body` reset) and its own toast: `Workspace` keeps the shell's error toast and
 * `SettingsScreen` brings a `ToastProvider` for its pages, so main.tsx mounts no
 * toast provider of its own. `I18nProvider` stays: every new string goes through
 * `t('key')`.
 */
createRoot(container).render(
  <StrictMode>
    <I18nProvider>
      <CrashBoundary>
        <App />
      </CrashBoundary>
    </I18nProvider>
  </StrictMode>
)
