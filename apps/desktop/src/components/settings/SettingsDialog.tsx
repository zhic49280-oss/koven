/**
 * 全屏配置中心（P4-06，od-04 / od-05）。
 *
 * 十五个页签按六组呈现：基础（通用 / 网关）/ 模型与账号（模型 / 提供方 / 登录与订阅）/
 * 代理（对话 / 工具与权限 / 子代理 / 终端与浏览器 / 记忆）/
 * 能力（工具与密钥 / 搜索 / 扩展）/ 团队（角色）/ 关于（关于 Koven）。左导航本体见
 * SettingsNav（od-14 C 稿：图标块 + 搜索 + 分组折叠 + 页脚）。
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
import { settingsStore, useSettings } from '@/stores/settingsStore'
import type { SettingsTab } from '@/stores/settingsStore'
import ExtensionsTab from './ExtensionsTab'
import { AboutTab, GeneralTab } from './GeneralTab'
import GatewayTab from './GatewayTab'
import ModelTab from './ModelTab'
import ModelsTab from './ModelsTab'
import SearchTab from './SearchTab'
import { ToolsTab } from './ToolsTab'
import { AccountTab } from './AccountTab'
import RolesTab from './RolesTab'
import ChatTab from './AgentChatTab'
import AgentDelegateTab from './AgentDelegateTab'
import AgentPermissionsTab from './AgentPermissionsTab'
import AgentRuntimeTab from './AgentRuntimeTab'
import MemoryTab from './MemoryTab'
import { readWorkMode } from '../sidebar/workMode'
import SettingsNav from './SettingsNav'
import './settings.css'

const TAB_SUBTITLE: Record<SettingsTab, string> = {
  general: 'settings.subtitle.general',
  gateway: 'settings.subtitle.gateway',
  models: 'settings.subtitle.models',
  providers: 'settings.subtitle.providers',
  tools: 'settings.subtitle.tools',
  search: 'settings.subtitle.search',
  account: 'settings.subtitle.account',
  roles: 'settings.subtitle.roles',
  chat: 'settings.subtitle.chat',
  permissions: 'settings.subtitle.permissions',
  delegate: 'settings.subtitle.delegate',
  runtime: 'settings.subtitle.runtime',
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

  // 团队页（角色 / 团队预设 / 权限矩阵）只在开发模式存在；普通模式跟随主模型，
  // 选中的 tab 落在团队页时回落到通用页，避免出现一套“没用的人格配置”。
  const activeTab: SettingsTab = tab === 'roles' && readWorkMode() !== 'dev' ? 'general' : tab

  const renderPane = (): JSX.Element => {
    switch (activeTab) {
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
      case 'chat':
        return <ChatTab />
      case 'permissions':
        return <AgentPermissionsTab />
      case 'delegate':
        return <AgentDelegateTab />
      case 'runtime':
        return <AgentRuntimeTab />
      case 'memory':
        return <MemoryTab />
      case 'extensions':
        return <ExtensionsTab />
      case 'about':
        return <AboutTab />
      case 'general':
        return <GeneralTab />
      case 'gateway':
        return <GatewayTab />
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
        data-settings-tab={activeTab}
      >
        {/* Drag strip: the overlay covers the title bar, so without this the window cannot move while settings is open. */}
        <div className="ds-settings__drag" aria-hidden="true" />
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
            <p>{t(TAB_SUBTITLE[activeTab] as never)}</p>
          </div>
          <span className="ds-settings__state">
            <span className="ds-cfg-dot is-live" aria-hidden="true" />
            {t('settings.localOnly')}
          </span>
          {/* WCO caption area: a self-drawn close button would be captured by the window
              chrome, so closing goes through the top-left arrow or Esc. */}
        </header>

        <div className="ds-settings__body">
          <SettingsNav tab={activeTab} onSelect={(item) => settingsStore.setTab(item)} />

          <div
            className="ds-cfg-pane"
            id="settings-pane"
            role="tabpanel"
            aria-labelledby={`settings-tab-${activeTab}`}
          >
            {renderPane()}
          </div>
        </div>
      </section>
    </div>
  )
}
