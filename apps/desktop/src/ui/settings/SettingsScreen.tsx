/**
 * Settings screen shell (UI rewrite, settings-v2).
 *
 * Structure, class names and pixel sizes are copied from
 * `docs/ui-redesign/koven-settings.html`: a 52px title bar (back / title / search /
 * save state / 138px window-controls gap), a 264px left nav with 7 groups and 14
 * entries plus a real footer (config file + daemon state), and the scrolling
 * content column with a 900px inner width.
 *
 * Routing still comes from `settingsStore` (`open` / `close` / `setTab` unchanged),
 * so the gear in the app shell and every deep link keep working. `providers` is not
 * a nav entry: it renders the models screen's second view.
 */

import { useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { settingsStore, useSettings } from '@/stores/settingsStore'
import type { SettingsTab } from '@/stores/settingsStore'
import { WINDOW_CONTROLS_RESERVED_PX } from '../../../shared/titlebar'
import { fetchProviders, fetchSystemConfig, fetchSystemPaths } from '@/api/settings'
import { useResource } from './useConfig'
import { filterNav, pageIdOf } from './navModel'
import SettingsIcon from './icons'
import { ToastProvider, SettingsNavContext, useToastState } from './context'
import { usePendingSaves } from './saveStatus'
import AboutPage from './pages/about'
import AccountPage from './pages/account'
import ChatPage from './pages/chat'
import DelegatePage from './pages/delegate'
import ExtensionsPage from './pages/extensions'
import GatewayPage from './pages/gateway'
import GeneralPage from './pages/general'
import MemoryPage from './pages/memory'
import ModelsPage from './pages/models'
import PermissionsPage from './pages/permissions'
import RolesPage from './pages/roles'
import RuntimePage from './pages/runtime'
import SearchPage from './pages/search'
import ToolsPage from './pages/tools'
import '@/ui/design/settings.scoped.css'
import './settings.css'

/** Chrome data shown outside the pages: config file path + daemon reachability. */
interface ChromeData {
  configFile: string
  connected: boolean
  connectError: string | null
  /** Configured model sources (`/providers` with `has_key`); `null` = not read. */
  sources: number | null
}

function PageFor({ tab, view }: { tab: SettingsTab; view: 'assign' | 'providers' }): JSX.Element {
  switch (tab) {
    case 'general':
      return <GeneralPage />
    case 'gateway':
      return <GatewayPage />
    case 'models':
    case 'providers':
      return <ModelsPage initialView={view} />
    case 'account':
      return <AccountPage />
    case 'chat':
      return <ChatPage />
    case 'permissions':
      return <PermissionsPage />
    case 'memory':
      return <MemoryPage />
    case 'roles':
      return <RolesPage />
    case 'runtime':
      return <RuntimePage />
    case 'delegate':
      return <DelegatePage />
    case 'search':
      return <SearchPage />
    case 'tools':
      return <ToolsPage />
    case 'extensions':
      return <ExtensionsPage />
    case 'about':
      return <AboutPage />
    default:
      return <GeneralPage />
  }
}

export default function SettingsScreen(): JSX.Element | null {
  const { open, tab } = useSettings()
  const { t } = useI18n()
  const [query, setQuery] = useState('')
  const searchRef = useRef<HTMLInputElement | null>(null)
  const contentRef = useRef<HTMLElement | null>(null)
  const toast = useToastState()
  const pendingSaves = usePendingSaves()
  const pageId = pageIdOf(tab)
  const modelView: 'assign' | 'providers' = tab === 'providers' ? 'providers' : 'assign'

  const chrome = useResource<ChromeData>('settings-chrome', async (signal) => {
    const config = await fetchSystemConfig(signal)
    let home = ''
    try {
      home = (await fetchSystemPaths(signal)).home
    } catch {
      home = ''
    }
    let sources: number | null = null
    try {
      sources = (await fetchProviders(signal)).filter((provider) => provider.has_key).length
    } catch {
      sources = null
    }
    return { configFile: config.config_file || home, connected: true, connectError: null, sources }
  })

  const chromeError = chrome.error
  const configFile = chrome.data?.configFile ?? ''
  const connected = chrome.data?.connected === true && chromeError === null
  const sourceCount = chrome.data?.sources ?? null
  const connLabel =
    sourceCount === null
      ? t('settings.v2.titlebar.sourcesUnknown')
      : t('settings.v2.titlebar.sources', { count: sourceCount })
  const connAria =
    sourceCount === null
      ? t('settings.v2.titlebar.sourcesUnknown')
      : t('settings.v2.titlebar.connAria', { count: sourceCount })

  // Esc closes (the gear restores focus itself); Cmd/Ctrl+F focuses search.
  useEffect(() => {
    if (!open) {
      return
    }
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        settingsStore.close()
        return
      }
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'f') {
        event.preventDefault()
        searchRef.current?.focus()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
    }
  }, [open])

  // New page → scroll the content column back to the top.
  useEffect(() => {
    if (contentRef.current !== null) {
      contentRef.current.scrollTop = 0
    }
    setQuery('')
  }, [tab])

  if (!open) {
    return null
  }

  const filtered = filterNav(query, (key) => t(key))
  const go = (next: SettingsTab): void => {
    settingsStore.setTab(next)
  }

  return (
    <div className="kv-settings-root" data-settings-screen="v2">
      <ToastProvider api={toast.api}>
        <SettingsNavContext.Provider value={go}>
          <div className="app">
            <header className="titlebar" style={{ paddingRight: WINDOW_CONTROLS_RESERVED_PX }}>
              <button
                type="button"
                className="back"
                data-testid="settings-close"
                onClick={() => settingsStore.close()}
              >
                <svg
                  viewBox="0 0 16 16"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.6"
                  aria-hidden="true"
                >
                  <path d="m10 3-5 5 5 5" />
                </svg>
                {t('settings.v2.titlebar.back')}
              </button>
              <div className="tb-title">
                {t('settings.v2.titlebar.title')}
                <span className="sep" />
                <span className="dim">koven-agent</span>
              </div>
              <label className="tb-search">
                <svg
                  viewBox="0 0 16 16"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.5"
                  aria-hidden="true"
                >
                  <circle cx="7" cy="7" r="4.2" />
                  <path d="m10.2 10.2 3 3" />
                </svg>
                <input
                  ref={searchRef}
                  id="settings-nav-search"
                  value={query}
                  placeholder={t('settings.v2.titlebar.search')}
                  aria-label={t('settings.v2.titlebar.search')}
                  onChange={(event) => setQuery(event.target.value)}
                />
                <kbd>⌘F</kbd>
              </label>
              <div className="save-state" data-save-state={pendingSaves > 0 ? 'saving' : 'saved'}>
                <i className="dot" />
                {pendingSaves > 0
                  ? t('settings.v2.titlebar.saving')
                  : t('settings.v2.titlebar.saved')}
              </div>
              <button
                type="button"
                className="conn-btn"
                data-testid="settings-conn"
                aria-label={connAria}
                title={connAria}
                onClick={() => go('account')}
              >
                <i className="dot" data-state={connected ? 'ok' : 'bad'} />
                <span>{connLabel}</span>
              </button>
            </header>

            <div className="body">
              <nav className="nav" aria-label={t('settings.v2.titlebar.nav')}>
                <div className="nav-scroll" id="settings-nav-scroll">
                  {filtered.groups.map((group) => (
                    <div className="nav-group" key={group.id}>
                      <h2>{t(group.labelKey)}</h2>
                      {group.items.map((item) => (
                        <button
                          key={item.id}
                          type="button"
                          className="nav-item"
                          id={`settings-tab-${item.id}`}
                          data-tab={item.id}
                          aria-current={pageId === item.id ? 'page' : undefined}
                          onClick={() => go(item.id)}
                        >
                          <SettingsIcon name={item.icon} />
                          <span>{t(item.labelKey)}</span>
                          {badgeFor(item.id, t) !== null ? (
                            <span className={`badge${item.id === 'gateway' ? ' warn' : ''}`.trim()}>
                              {badgeFor(item.id, t)}
                            </span>
                          ) : null}
                        </button>
                      ))}
                    </div>
                  ))}
                </div>
                <div className="nav-empty" hidden={filtered.shown > 0}>
                  {t('settings.v2.nav.empty')}
                  <button type="button" onClick={() => setQuery('')}>
                    {t('settings.v2.nav.clear')}
                  </button>
                </div>
                <div className="nav-foot">
                  <div className="path" title={configFile}>
                    {configFile === '' ? t('settings.v2.footer.unknown') : configFile}
                  </div>
                  <div className="path">
                    {`Koven ${__APP_VERSION__} · `}
                    {connected
                      ? t('settings.v2.footer.connected')
                      : t('settings.v2.footer.disconnected')}
                  </div>
                </div>
              </nav>
              <main className="content" id="settings-content" ref={contentRef}>
                <div className="content-inner" data-current-page={pageId}>
                  <PageFor tab={tab} view={modelView} />
                </div>
              </main>
            </div>
          </div>
          <div className={toast.state.visible ? 'toast on' : 'toast'} data-testid="settings-toast">
            <i className="dot" />
            <span>{toast.state.message}</span>
          </div>
        </SettingsNavContext.Provider>
      </ToastProvider>
    </div>
  )
}

/**
 * Nav badge copy. Only facts: the team entry is studio-only. Per-page counts need
 * their own read, so the shell never invents a number here.
 */
function badgeFor(id: SettingsTab, t: (key: MessageKey) => string): string | null {
  return id === 'roles' ? t('settings.v2.badge.studio') : null
}
