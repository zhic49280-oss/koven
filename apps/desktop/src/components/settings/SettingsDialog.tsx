/**
 * 全屏配置中心（P4-06，od-04 / od-05）。
 *
 * 七页签：通用 / 模型 / 工具与密钥 / 账号与登录 / 角色 / 扩展 / 关于。入口仍由标题栏齿轮与
 * `settingsStore.open(tab)` 控制，不新开窗口；本组件只负责壳与页签路由。
 */

import { useEffect } from 'react'
import type { JSX } from 'react'
import { X } from 'lucide-react'
import { useI18n } from '@/i18n'
import { settingsStore, useSettings } from '@/stores/settingsStore'
import type { SettingsTab } from '@/stores/settingsStore'
import ExtensionsTab from './ExtensionsTab'
import { AboutTab, GeneralTab } from './GeneralTab'
import ModelsTab from './ModelsTab'
import { ToolsTab } from './ToolsTab'
import { AccountTab } from './AccountTab'
import RolesTab from './RolesTab'
import './settings.css'

const TABS: readonly SettingsTab[] = ['general', 'models', 'tools', 'account', 'roles', 'extensions', 'about']

const TAB_SUBTITLE: Record<SettingsTab, string> = {
  general: 'settings.subtitle.general',
  models: 'settings.subtitle.models',
  tools: 'settings.subtitle.tools',
  account: 'settings.subtitle.account',
  roles: 'settings.subtitle.roles',
  extensions: 'settings.subtitle.extensions',
  about: 'settings.subtitle.about',
}

const TAB_COUNT: Partial<Record<SettingsTab, string>> = {
  roles: '7',
  extensions: '4',
}

export default function SettingsDialog(): JSX.Element | null {
  const { open, tab } = useSettings()
  const { t } = useI18n()

  useEffect(() => {
    if (!open) {
      return
    }
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        settingsStore.close()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  if (!open) {
    return null
  }

  const renderPane = (): JSX.Element => {
    switch (tab) {
      case 'models':
        return <ModelsTab />
      case 'tools':
        return <ToolsTab />
      case 'account':
        return <AccountTab />
      case 'roles':
        return <RolesTab />
      case 'extensions':
        return <ExtensionsTab />
      case 'about':
        return <AboutTab />
      case 'general':
      default:
        return <GeneralTab />
    }
  }

  return (
    <div className="ds-settings-scrim">
      <section
        className="ds-settings"
        role="dialog"
        aria-modal="true"
        aria-label={t('settings.title')}
        data-settings-tab={tab}
      >
        <header className="ds-settings__head">
          <button
            type="button"
            className="ds-cfg-back"
            onClick={() => settingsStore.close()}
            data-testid="settings-close"
            aria-label={t('settings.back')}
            title={t('settings.back')}
          >
            <span aria-hidden="true">←</span>
          </button>
          <div className="ds-settings__titles">
            <h2>{t('settings.title')}</h2>
            <p>{t(TAB_SUBTITLE[tab] as never)}</p>
          </div>
          <span className="ds-settings__state">
            <span className="ds-cfg-dot is-live" aria-hidden="true" />
            {t('settings.localOnly')}
          </span>
          <button
            type="button"
            className="ds-settings__close"
            aria-label={t('common.close')}
            title={t('common.close')}
            onClick={() => settingsStore.close()}
          >
            <X aria-hidden="true" className="size-4" />
          </button>
        </header>

        <div className="ds-settings__body">
          <nav className="ds-settings__tabs" role="tablist" aria-label={t('settings.center')}>
            <span className="ds-settings__nav-label">{t('settings.center')}</span>
            {TABS.map((item) => (
              <button
                key={item}
                type="button"
                role="tab"
                id={`settings-tab-${item}`}
                aria-selected={tab === item}
                aria-controls="settings-pane"
                className={`ds-settings__tab${tab === item ? ' is-active' : ''}`}
                onClick={() => settingsStore.setTab(item)}
              >
                <span>{t(`settings.tab.${item}` as never)}</span>
                {TAB_COUNT[item] !== undefined ? (
                  <span className="ds-settings__tab-count">{TAB_COUNT[item]}</span>
                ) : null}
              </button>
            ))}
            <div className="ds-settings__nav-foot">
              <b>{t('settings.storage')}</b>
              <span className="ds-cfg-mono">{t('settings.storagePath')}</span>
              <span>{t('settings.localOnly')}</span>
            </div>
          </nav>

          <div
            className="ds-cfg-pane"
            id="settings-pane"
            role="tabpanel"
            aria-labelledby={`settings-tab-${tab}`}
          >
            {renderPane()}
          </div>
        </div>
      </section>
    </div>
  )
}
