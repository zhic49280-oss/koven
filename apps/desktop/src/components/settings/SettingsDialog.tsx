/**
 * 全屏配置中心（P4-06，od-04 / od-05）。
 *
 * 九个页签按五组呈现：通用（通用）/ 模型与账号（模型 / 提供方 / 登录与订阅）/
 * 能力（工具与密钥 / 搜索 / 扩展）/ 团队（角色）/ 关于（关于 Koven）。
 * 入口仍由标题栏齿轮与 `settingsStore.open(tab)` 控制，不新开窗口；本组件只负责
 * 壳与页签路由。
 *
 * 页签顺序即用户看到的顺序，改顺序等于改信息架构，需同步文案与截图证据。
 * 页签上不再挂数字角标：各页的内部结构会变（扩展页已拆成内置能力 / MCP / 技能 / 插件四个
 * 二级页签），写死的 4、7 只会过期误导，宁可只显示名称。
 */

import { useEffect } from 'react'
import type { JSX } from 'react'

import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { settingsStore, useSettings } from '@/stores/settingsStore'
import type { SettingsTab } from '@/stores/settingsStore'
import ExtensionsTab from './ExtensionsTab'
import { AboutTab, GeneralTab } from './GeneralTab'
import ModelTab from './ModelTab'
import ModelsTab from './ModelsTab'
import SearchTab from './SearchTab'
import { ToolsTab } from './ToolsTab'
import { AccountTab } from './AccountTab'
import RolesTab from './RolesTab'
import MemoryTab from './MemoryTab'
import './settings.css'

interface NavGroup {
  id: string
  labelKey: MessageKey
  tabs: readonly SettingsTab[]
}

/**
 * 设置左导航的分组即信息架构（UI 语言 v1 §1.3）：
 * 通用 / 模型与账号 / 能力 / 团队 / 关于。组内顺序同时也是键盘 Tab 顺序，
 * 调整顺序等于改导航，不要把它当成纯样式改动。页签 id 不变，分组只决定归属。
 */
const NAV_GROUPS: readonly NavGroup[] = [
  {
    id: 'general',
    labelKey: 'settings.nav.group.general',
    tabs: ['general'],
  },
  {
    id: 'modelAccount',
    labelKey: 'settings.nav.group.modelAccount',
    tabs: ['models', 'providers', 'account'],
  },
  {
    id: 'agent',
    labelKey: 'settings.nav.group.agent',
    tabs: ['memory'],
  },
  {
    id: 'capability',
    labelKey: 'settings.nav.group.capability',
    tabs: ['tools', 'search', 'extensions'],
  },
  {
    id: 'team',
    labelKey: 'settings.nav.group.team',
    tabs: ['roles'],
  },
  {
    id: 'about',
    labelKey: 'settings.nav.group.about',
    tabs: ['about'],
  },
]

const TAB_SUBTITLE: Record<SettingsTab, string> = {
  general: 'settings.subtitle.general',
  models: 'settings.subtitle.models',
  providers: 'settings.subtitle.providers',
  tools: 'settings.subtitle.tools',
  search: 'settings.subtitle.search',
  account: 'settings.subtitle.account',
  roles: 'settings.subtitle.roles',
  memory: 'settings.subtitle.memory',
  // 扩展页已拆成四个二级页签，副标题用独立 key 描述这四类，不再复用旧的“按需安装”。
  extensions: 'settings.subtitle.extensions.groups',
  about: 'settings.subtitle.about',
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
        return <ModelTab />
      case 'providers':
        return <ModelsTab />
      case 'tools':
        return <ToolsTab />
      case 'search':
        return <SearchTab />
      case 'account':
        return <AccountTab />
      case 'roles':
        return <RolesTab />
      case 'memory':
        return <MemoryTab />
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
          {/* WCO caption area: a self-drawn close button would be captured by the window
              chrome, so closing goes through the top-left arrow or Esc. */}
        </header>

        <div className="ds-settings__body">
          <nav className="ds-settings__tabs" role="tablist" aria-label={t('settings.center')}>
            {NAV_GROUPS.map((group) => (
              <div className="ds-settings__nav-group" key={group.id} data-nav-group={group.id}>
                <span className="ds-settings__nav-label">{t(group.labelKey)}</span>
                {group.tabs.map((item) => {
                  const active = tab === item
                  return (
                    <button
                      key={item}
                      type="button"
                      role="tab"
                      id={`settings-tab-${item}`}
                      aria-selected={active}
                      aria-controls="settings-pane"
                      aria-current={active ? 'page' : undefined}
                      data-active={active ? 'true' : undefined}
                      className={`ds-settings__tab${active ? ' is-active' : ''}`}
                      onClick={() => settingsStore.setTab(item)}
                    >
                      <span>{t(`settings.tab.${item}` as never)}</span>
                    </button>
                  )
                })}
              </div>
            ))}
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
